"""Контроллер встроенного Wi-Fi / LAN-сервера («Отдать по QR-коду» + мини-OPDS 1.2 + веб-клиппер) для MainWindow."""

from __future__ import annotations

import collections
import os
import secrets
import threading

from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtGui import QGuiApplication

from core.app_identity import APP_NAME
from core.config import DEFAULT_OUTPUT_FORMAT, resolve_book_output_dir
from core.error_messages import format_user_error
from core.fb2.converter import find_existing_conversion_output
from core.fb2_processor import copy_meta_dict
from core.i18n import tr
from core.lan_server import DEFAULT_LAN_PORT, LanDeliveryServer, LanQueueBook, get_lan_ipv4_addresses
from core.logger import get_logger
from core.notifier import send_system_notification
from core.online_libraries.local_folder_provider import build_remote_book_from_local_file
from core.online_libraries.services import is_inpx_source
from core.web_article import WEB_ARTICLES_SOURCE_ID, ensure_web_articles_library_source
from ui.app_runtime import AppContext, ContextAwareController
from ui.dialogs import LanServerDialog, show_themed_message

logger = get_logger("lan_server")

_MAX_TRANSFER_HISTORY = 50
_LOOPBACK_HOST = "127.0.0.1"


class _ClipperSignalBridge(QObject):
    """Потокобезопасный Qt-мост для доставки событий веб-клиппера и OPDS-скачивания в UI-поток."""

    article_saved = pyqtSignal(dict)
    cloud_book_downloaded = pyqtSignal(str, str, str)


class LanServerController(ContextAwareController):
    """Контроллер одноразового и фонового Wi-Fi / LAN + OPDS-сервера и веб-клиппера (композиция через AppContext)."""

    _HOST_SYNC_ATTRS = frozenset({"_lan_server", "_lan_server_dialog"})

    def __init__(self, ctx: AppContext | None = None, *args, **kwargs):
        super().__init__(ctx, *args, **kwargs)
        if ctx is not None:
            self._ensure_lan_state()
            if ctx.host is None:
                self._lan_server = None

    def _notify_message(self, parent, title: str, text: str, kind: str = "info"):
        ctx = self.__dict__.get("_ctx")
        if ctx is not None and ctx.dialog_service is not None and hasattr(ctx.dialog_service, "show_message"):
            return ctx.dialog_service.show_message(parent, title, text, kind)
        return show_themed_message(parent, title, text, kind)

    def _ensure_lan_state(self) -> None:
        if not hasattr(self, "_lan_transfers_lock"):
            self._lan_transfers_lock = threading.Lock()
        if not hasattr(self, "_lan_transfers"):
            self._lan_transfers = collections.deque(maxlen=_MAX_TRANSFER_HISTORY)
        if not hasattr(self, "_lan_server_dialog"):
            self._lan_server_dialog = None
        if not hasattr(self, "_clipper_bridge") or self._clipper_bridge is None:
            parent = self._qt_parent()
            bridge_parent = parent if isinstance(parent, QObject) else None
            bridge = _ClipperSignalBridge(bridge_parent)
            bridge.article_saved.connect(self._on_clipper_saved_ui, Qt.ConnectionType.QueuedConnection)
            bridge.cloud_book_downloaded.connect(
                self._on_cloud_book_downloaded_ui, Qt.ConnectionType.QueuedConnection
            )
            self._clipper_bridge = bridge

    def is_lan_server_running(self) -> bool:
        """Возвращает True, если запущен полный Wi-Fi / LAN + OPDS-сервер (не loopback_only клиппер)."""
        srv = getattr(self, "_lan_server", None)
        return bool(srv is not None and srv.is_running and getattr(srv, "bind_mode", "lan_full") != "loopback_only")

    def is_clipper_enabled(self) -> bool:
        settings = getattr(self, "app_settings", None) or {}
        raw = settings.get("clipper_enabled", "false")
        if isinstance(raw, bool):
            return raw
        return str(raw).strip().lower() in ("true", "1", "yes")

    def is_clipper_server_running(self) -> bool:
        """Возвращает True, если HTTP-приёмник /clipper/v1/* сейчас активен (в loopback_only или lan_full)."""
        srv = getattr(self, "_lan_server", None)
        return bool(srv is not None and srv.is_running and getattr(srv, "clipper_enabled", False))

    def get_clipper_status(self) -> dict:
        srv = getattr(self, "_lan_server", None)
        running = self.is_clipper_server_running()
        port = int(getattr(srv, "port", 0) or 0) if running else 0
        bind_mode = str(getattr(srv, "bind_mode", "") or "") if running else ""
        endpoint_url = f"http://{_LOOPBACK_HOST}:{port}/clipper/v1" if (running and port > 0) else ""
        return {
            "enabled": self.is_clipper_enabled(),
            "running": running,
            "port": port,
            "bind_mode": bind_mode,
            "url": endpoint_url,
        }

    def ensure_clipper_token(self) -> str:
        """Возвращает текущий токен клиппера или генерирует новый криптостойкий токен и сохраняет в keyring."""
        tok = str(self.app_settings.get("clipper_token", "") or "").strip()
        if not tok:
            tok = secrets.token_urlsafe(24)
            self.app_settings["clipper_token"] = tok
            if hasattr(self, "save_app_settings"):
                self.save_app_settings()
        return tok

    def regenerate_clipper_token(self) -> str:
        """Генерирует новый токен веб-клиппера, сохраняет его в keyring и применяет к активному серверу."""
        tok = secrets.token_urlsafe(24)
        self.app_settings["clipper_token"] = tok
        if hasattr(self, "save_app_settings"):
            self.save_app_settings()
        srv = getattr(self, "_lan_server", None)
        if srv is not None and srv.is_running and getattr(srv, "clipper_enabled", False):
            srv.clipper_token = tok
        return tok

    def _ensure_clipper_library_dir(self) -> str:
        """Гарантирует наличие папки и источника «Веб-статьи» в UI-потоке до старта фонового клиппера."""
        library_name = tr("web_article.library_name")
        library_dir, created = ensure_web_articles_library_source(
            self.app_settings,
            str(getattr(self, "base_dir", ".") or "."),
            library_name=library_name,
        )
        if created:
            self.app_settings["library_enabled"] = "true"
            if hasattr(self, "save_app_settings"):
                self.save_app_settings()
            if hasattr(self, "_update_library_nav_visibility"):
                self._update_library_nav_visibility()
            if hasattr(self, "_rebuild_library_source_rail"):
                self._rebuild_library_source_rail()
        return library_dir

    def get_lan_server_urls(self) -> tuple[str, str]:
        """Возвращает пару (web_url, opds_url) для активного LAN-сервера или ('', ''), если LAN остановлен."""
        if not self.is_lan_server_running():
            return "", ""
        srv = self._lan_server
        ips = get_lan_ipv4_addresses()
        host_ip = ips[0] if ips else _LOOPBACK_HOST
        web_url = srv.build_base_url(host_ip)
        opds_url = srv.build_opds_url(host_ip) if srv.opds_enabled else ""
        return web_url, opds_url

    def _on_lan_transfer_event(self, event: dict) -> None:
        self._ensure_lan_state()
        with self._lan_transfers_lock:
            self._lan_transfers.append(dict(event))
        dlg = getattr(self, "_lan_server_dialog", None)
        if dlg is not None:
            try:
                dlg.transfer_received.emit(event)
            except RuntimeError:
                pass

    def _on_clipper_saved_from_worker(self, event: dict) -> None:
        """Callback из фонового потока ClipperJobManager: пересылает событие в UI-поток через Qt-сигнал."""
        if getattr(self, "_closing", False):
            return
        bridge = getattr(self, "_clipper_bridge", None)
        if bridge is None:
            return
        try:
            bridge.article_saved.emit(dict(event))
        except RuntimeError:
            pass

    def _on_cloud_book_downloaded_from_worker(self, source_id: str, remote_id: str, local_path: str) -> None:
        """Callback из HTTP-потока LAN-сервера после on-demand скачивания облачной книги."""
        if getattr(self, "_closing", False):
            return
        bridge = getattr(self, "_clipper_bridge", None)
        if bridge is None:
            return
        try:
            bridge.cloud_book_downloaded.emit(str(source_id or ""), str(remote_id or ""), str(local_path or ""))
        except RuntimeError:
            pass

    def _on_cloud_book_downloaded_ui(self, source_id: str, _remote_id: str, _local_path: str) -> None:
        """Обновляет таблицу онлайн-библиотеки в UI после on-demand скачивания книги по OPDS/Wi-Fi."""
        if getattr(self, "_closing", False):
            return
        if (
            source_id
            and getattr(self, "_active_library_source_id", "") == source_id
            and hasattr(self, "_refresh_online_books_view")
        ):
            try:
                self._refresh_online_books_view()
            except Exception as exc:
                logger.debug("Ошибка обновления списка онлайн-библиотеки после OPDS-скачивания: %s", exc)

    def _index_clipped_file_in_library(self, saved_path: str) -> None:
        """Инкрементально регистрирует сохранённый FB2-файл клиппера в индексе Библиотеки URL."""
        if not saved_path or not os.path.isfile(saved_path):
            return
        if not hasattr(self, "_get_online_catalog_index"):
            return
        try:
            library_dir = self._ensure_clipper_library_dir()
            remote_book = build_remote_book_from_local_file(
                WEB_ARTICLES_SOURCE_ID,
                saved_path,
                root_dir=library_dir,
            )
            idx = self._get_online_catalog_index()
            idx.upsert_books(WEB_ARTICLES_SOURCE_ID, [remote_book], prune_missing=False)
            if (
                getattr(self, "_active_library_source_id", "") == WEB_ARTICLES_SOURCE_ID
                and hasattr(self, "_refresh_online_books_view")
            ):
                self._refresh_online_books_view()
        except Exception as exc:
            logger.debug("Не удалось индексировать файл веб-клиппера в каталоге библиотек: %s", exc)

    def _on_clipper_saved_ui(self, event: dict) -> None:
        """Обработчик сохранённой статьи/дайджеста из веб-клиппера в UI-потоке MainWindow."""
        if getattr(self, "_closing", False):
            return
        saved_path = str(event.get("saved_path") or "").strip()
        action = str(event.get("action") or "library_and_queue").strip().lower()
        title = str(event.get("title") or os.path.basename(saved_path) or "Web Article").strip()
        kind = str(event.get("kind") or "article").strip().lower()
        articles_count = int(event.get("articles_count") or 1)

        if saved_path and os.path.isfile(saved_path):
            self._index_clipped_file_in_library(saved_path)

        if action == "library_and_queue" and saved_path and os.path.isfile(saved_path):
            if hasattr(self, "enqueue_import_paths"):
                self.enqueue_import_paths([saved_path])
            elif hasattr(self, "process_files"):
                self.process_files([saved_path])

        if kind == "digest":
            toast_msg = tr("web_article.toast_digest_saved", title=title, count=articles_count)
        else:
            toast_msg = tr("web_article.toast_saved", title=title)

        if hasattr(self, "show_toast"):
            try:
                self.show_toast(toast_msg, kind="success")
            except RuntimeError:
                pass

        tray_icon = getattr(self, "_tray_icon", None)
        parent = self._qt_parent()
        window_hidden = False
        if parent is not None and hasattr(parent, "isVisible"):
            try:
                window_hidden = (not parent.isVisible()) or bool(getattr(parent, "isMinimized", lambda: False)())
            except RuntimeError:
                window_hidden = False
        if tray_icon is not None or window_hidden:
            try:
                send_system_notification(
                    str(getattr(self, "app_name", APP_NAME)),
                    toast_msg,
                    tray_icon=tray_icon,
                    level="info",
                )
            except Exception as exc:
                logger.debug("Ошибка системного уведомления веб-клиппера: %s", exc)

    def _get_lan_transfer_history(self) -> list[dict]:
        self._ensure_lan_state()
        with self._lan_transfers_lock:
            return list(self._lan_transfers)

    def _build_lan_queue_snapshot(self) -> tuple[list[LanQueueBook], int]:
        """Создаёт потокобезопасный иммутабельный снимок текущей очереди конвертера (вызывается в UI-потоке)."""
        books: list[LanQueueBook] = []
        ready_books = 0
        selected_format = str(self.app_settings.get("output_format", DEFAULT_OUTPUT_FORMAT) or DEFAULT_OUTPUT_FORMAT)
        save_mode = str(self.app_settings.get("save_mode", "source") or "source")
        custom_dir = str(self.app_settings.get("custom_output_dir", "") or "")
        fn_translit = str(self.app_settings.get("file_name_transliterate", "false")).strip().lower() == "true"

        dest_dir_cache: dict = {}

        for item_id, data in list(getattr(self, "files_data", {}).items()):
            if not isinstance(data, dict):
                continue
            meta = copy_meta_dict(data.get("meta") or {})
            author_parts = [str(meta.get(k) or "").strip() for k in ("first", "mid", "last")]
            author_str = " ".join(p for p in author_parts if p)
            if hasattr(self, "simulate_fbc_target"):
                try:
                    target_filename = self.simulate_fbc_target(meta, data)
                except TypeError:
                    target_filename = self.simulate_fbc_target(meta)
            else:
                target_filename = f"{meta.get('title') or item_id}.{selected_format}"

            cleaned_xml_path = str(data.get("cleaned_xml_path") or "")
            content_modified = bool(data.get("content_modified", False))
            has_cleaned_overlay = bool(cleaned_xml_path and os.path.isfile(cleaned_xml_path))

            ready_list: list[str] = []
            for fp in (data.get("converted_outputs") or ()):
                if fp and os.path.isfile(fp) and fp not in ready_list:
                    ready_list.append(fp)

            if not ready_list and data.get("path") and not content_modified and not has_cleaned_overlay:
                try:
                    dest_dir = resolve_book_output_dir(data, save_mode, custom_dir, self.app_settings)
                    existing = find_existing_conversion_output(
                        dest_dir,
                        target_filename,
                        transliterate=fn_translit,
                        dir_entries_cache=dest_dir_cache,
                    )
                    if existing:
                        ready_list.append(existing)
                except Exception as e:
                    logger.debug("Не удалось проверить готовый файл для %s: %s", item_id, e)

            if ready_list:
                ready_books += 1

            snap_dict = {
                "path": str(data.get("path") or ""),
                "archive_entry": data.get("archive_entry"),
                "display_name": str(data.get("display_name") or ""),
                "source_format": str(data.get("source_format") or ""),
                "meta": meta,
                "orig_meta": copy_meta_dict(data.get("orig_meta") or {}),
                "cover_bytes": data.get("cover_bytes"),
                "cover_mime": data.get("cover_mime"),
                "cover_modified": bool(data.get("cover_modified", False)),
                "cleaned_xml_path": cleaned_xml_path,
                "content_modified": content_modified,
            }

            books.append(
                LanQueueBook(
                    item_id=str(item_id),
                    title=str(meta.get("title") or data.get("display_name") or os.path.basename(snap_dict["path"])),
                    author=author_str,
                    series=str(meta.get("series") or ""),
                    num=str(meta.get("num") or ""),
                    source_format=snap_dict["source_format"],
                    target_format=selected_format,
                    target_filename=target_filename,
                    ready_paths=tuple(ready_list),
                    source_path=snap_dict["path"],
                    archive_entry=snap_dict["archive_entry"],
                    cover_bytes=data.get("cover_bytes"),
                    cover_mime=data.get("cover_mime"),
                    book_snapshot=snap_dict,
                )
            )
        return books, ready_books

    def sync_lan_server_queue_snapshot(self) -> tuple[int, int]:
        """Обновляет снимок очереди у работающего в фоне LAN-сервера (вызывается в UI-потоке)."""
        if not self.is_lan_server_running():
            return 0, 0
        srv = self._lan_server
        books, ready_count = self._build_lan_queue_snapshot()
        srv.update_queue_snapshot(books)
        return len(books), ready_count

    def _build_lan_convert_context(self) -> dict:
        """Снимает копию параметров конвертации для on-the-fly отдачи (вызывается в UI-потоке)."""
        selected_format = str(self.app_settings.get("output_format", DEFAULT_OUTPUT_FORMAT) or DEFAULT_OUTPUT_FORMAT)
        compression = None
        if selected_format == "azw3":
            compression = self.app_settings.get("azw3_compression", "standard")
        elif selected_format in ("kfx", "azw8"):
            compression = self.app_settings.get("kfx_compression", "none")
        try:
            jpeg_q = int(self.app_settings.get("jpeg_quality_level", "95"))
        except (TypeError, ValueError):
            jpeg_q = 95
        return {
            "fbc_cmd": str(getattr(self, "fbc_cmd", "") or ""),
            "fbc_config": str(getattr(self, "fbc_config_path", "") or ""),
            "base_dir": str(getattr(self, "base_dir", "") or ""),
            "title_style_params": self._get_title_style_params() if hasattr(self, "_get_title_style_params") else {},
            "selected_format": selected_format,
            "compression": compression,
            "no_cover": str(self.app_settings.get("no_cover", "false")).strip().lower() == "true",
            "image_color_profile": str(self.app_settings.get("image_color_profile", "none") or "none"),
            "jpeg_quality": jpeg_q,
            "image_color_profile_custom": self.app_settings.get("image_color_profile_custom"),
            "library_metadata_policy": str(self.app_settings.get("library_metadata_policy", "library_priority") or "library_priority"),
        }

    def _build_clipper_server_kwargs(self) -> dict:
        clipper_enabled = self.is_clipper_enabled()
        if not clipper_enabled:
            return {
                "clipper_enabled": False,
                "clipper_token": "",
                "clipper_allow_lan": False,
                "clipper_default_action": "library_and_queue",
                "clipper_include_images": True,
                "clipper_library_dir": "",
                "on_clipper_saved": None,
            }
        clipper_token = self.ensure_clipper_token()
        clipper_allow_lan = str(self.app_settings.get("clipper_allow_lan", "false")).strip().lower() == "true"
        clipper_default_action = (
            str(self.app_settings.get("clipper_default_action", "library_and_queue") or "library_and_queue")
            .strip()
            .lower()
        )
        clipper_include_images = str(self.app_settings.get("clipper_include_images", "true")).strip().lower() != "false"
        clipper_library_dir = self._ensure_clipper_library_dir()
        return {
            "clipper_enabled": True,
            "clipper_token": clipper_token,
            "clipper_allow_lan": clipper_allow_lan,
            "clipper_default_action": clipper_default_action,
            "clipper_include_images": clipper_include_images,
            "clipper_library_dir": clipper_library_dir,
            "on_clipper_saved": self._on_clipper_saved_from_worker,
        }

    def _start_lan_server_instance(self, *, bind_mode: str = "lan_full") -> tuple[LanDeliveryServer, int, int]:
        self._ensure_lan_state()
        self.stop_lan_server(refresh_ui=False, force_shutdown=True)

        norm_bind_mode = "loopback_only" if str(bind_mode or "").strip().lower() == "loopback_only" else "lan_full"
        try:
            port_pref = int(self.app_settings.get("lan_server_port", DEFAULT_LAN_PORT) or DEFAULT_LAN_PORT)
        except (TypeError, ValueError):
            port_pref = DEFAULT_LAN_PORT

        clipper_kwargs = self._build_clipper_server_kwargs()

        if norm_bind_mode == "loopback_only":
            srv = LanDeliveryServer(
                app_name=str(getattr(self, "app_name", APP_NAME)),
                app_version=str(getattr(self, "app_version", "")),
                bind_mode="loopback_only",
                auth_mode="token",
                lan_only=True,
                opds_enabled=False,
                kosync_enabled=False,
                on_transfer=self._on_lan_transfer_event,
                **clipper_kwargs,
            )
            try:
                srv.start(bind_host=_LOOPBACK_HOST, port=port_pref, fallback_random_port=True)
            except Exception:
                srv.stop()
                raise
            self._lan_server = srv
            self.refresh_lan_server_ui_state()
            return srv, 0, 0

        if hasattr(self, "save_visual_css") and hasattr(self, "update_fbc_config_file"):
            try:
                self.save_visual_css(show_alert=False)
                self.update_fbc_config_file()
            except Exception as e:
                logger.debug("Не удалось обновить CSS/config перед запуском LAN-сервера: %s", e)

        books, ready_count = self._build_lan_queue_snapshot()
        conv_ctx = self._build_lan_convert_context()

        auth_mode = str(self.app_settings.get("lan_server_auth_mode", "none") or "none").strip().lower()
        lan_only = str(self.app_settings.get("lan_server_lan_only", "true")).strip().lower() != "false"
        opds_enabled = str(self.app_settings.get("lan_server_opds_enabled", "true")).strip().lower() != "false"
        opds_on_demand = str(self.app_settings.get("lan_server_opds_on_demand", "true")).strip().lower() != "false"
        username = str(self.app_settings.get("lan_server_username", "fbc") or "fbc").strip()
        password = str(self.app_settings.get("lan_server_password", "") or "")

        inpx_index = None
        owns_inpx_index = False
        inpx_path = ""
        inpx_books_dir = ""
        if opds_enabled:
            active_inpx = self._get_active_inpx_source() if hasattr(self, "_get_active_inpx_source") else None
            target_inpx_src = active_inpx
            if target_inpx_src is None and hasattr(self, "_get_online_library_sources"):
                for cand in (self._get_online_library_sources() or []):
                    if is_inpx_source(cand) and getattr(cand, "enabled", True):
                        target_inpx_src = cand
                        break
            if target_inpx_src is not None:
                inpx_path = os.path.expanduser(str(target_inpx_src.custom_dir or "").strip())
                raw_bdir = str(getattr(target_inpx_src, "books_dir", "") or "").strip()
                inpx_books_dir = os.path.expanduser(raw_bdir) if raw_bdir else ""
                db_path = (
                    self._get_library_db_path(target_inpx_src.source_id)
                    if hasattr(self, "_get_library_db_path")
                    else ""
                )
            else:
                inpx_path = str(self.app_settings.get("library_inpx_path", "") or "").strip()
                db_path = self._get_library_db_path() if hasattr(self, "_get_library_db_path") else ""

            if inpx_path and os.path.isfile(inpx_path) and db_path and os.path.isfile(db_path):
                try:
                    from core.inpx_library import InpxLibraryIndex

                    if (
                        active_inpx is not None
                        and target_inpx_src is active_inpx
                        and hasattr(self, "_get_library_index")
                    ):
                        inpx_index = self._get_library_index()
                    else:
                        inpx_index = InpxLibraryIndex(db_path)
                        owns_inpx_index = True
                except Exception as e:
                    logger.debug("Не удалось подключить INPX-индекс к OPDS: %s", e)

        local_folder_sources: list = []
        online_catalog_index = None
        if hasattr(self, "_get_online_library_sources") and hasattr(self, "_get_online_catalog_index"):
            try:
                local_folder_sources = [
                    src
                    for src in (self._get_online_library_sources() or [])
                    if (not is_inpx_source(src)) and getattr(src, "enabled", True)
                ]
                if local_folder_sources:
                    online_catalog_index = self._get_online_catalog_index()
            except Exception as e:
                logger.debug("Не удалось подключить библиотеки каталога к LAN-серверу: %s", e)

        user_state_store = None
        if hasattr(self, "_get_user_state_store"):
            try:
                user_state_store = self._get_user_state_store()
            except Exception as e:
                logger.debug("Не удалось подключить user_state_store к LAN-серверу: %s", e)

        srv = LanDeliveryServer(
            app_name=str(getattr(self, "app_name", APP_NAME)),
            app_version=str(getattr(self, "app_version", "")),
            bind_mode="lan_full",
            auth_mode=auth_mode,
            username=username,
            password=password,
            lan_only=lan_only,
            convert_context_provider=lambda ctx=conv_ctx: ctx,
            inpx_index=inpx_index,
            owns_inpx_index=owns_inpx_index,
            inpx_path=inpx_path,
            inpx_books_dir=inpx_books_dir,
            user_state_store=user_state_store,
            online_catalog_index=online_catalog_index,
            local_folder_sources=local_folder_sources,
            app_data_dir=str(getattr(self, "base_dir", ".") or "."),
            opds_enabled=opds_enabled,
            on_demand_download=opds_on_demand,
            online_credentials=getattr(self, "_online_credentials", None),
            on_cloud_book_downloaded=self._on_cloud_book_downloaded_from_worker,
            filename_tokens=self.app_settings.get("filename_tokens"),
            app_filename_mode=str(self.app_settings.get("filename_mode", "default") or "default"),
            on_transfer=self._on_lan_transfer_event,
            live_reader_keys_provider=(
                self.build_smart_shelf_live_reader_keys
                if hasattr(self, "build_smart_shelf_live_reader_keys")
                else None
            ),
            **clipper_kwargs,
        )
        srv.update_queue_snapshot(books)
        try:
            srv.start(bind_host="0.0.0.0", port=port_pref, fallback_random_port=True)
        except Exception:
            srv.stop()
            raise
        self._lan_server = srv
        self.refresh_lan_server_ui_state()
        return srv, len(books), ready_count

    @staticmethod
    def _format_opds_badge(srv: LanDeliveryServer, queue_count: int) -> str:
        parts: list[str] = []
        if srv.has_inpx:
            col_name, total_books = srv.get_inpx_summary()
            parts.append(tr("lan_server.opds_badge_inpx", name=col_name, count=total_books))
        if srv.has_local_folders:
            f_cnt, b_cnt = srv.get_local_folders_summary()
            parts.append(tr("lan_server.opds_badge_local_folders", folders=f_cnt, count=b_cnt))
        if parts:
            return " • ".join(parts)
        return tr("lan_server.opds_badge_queue_only", count=queue_count)

    def refresh_lan_server_ui_state(self) -> None:
        """Синхронизирует статус LAN/OPDS-сервера и веб-клиппера в Настройках, на панелях и в системном трее."""
        running = self.is_lan_server_running()
        web_url, opds_url = self.get_lan_server_urls()

        views = getattr(self, "views", None)
        conv_view = getattr(views, "converter", None) if views is not None else None
        btn_conv = getattr(conv_view, "btn_lan_server", None) if conv_view is not None else None
        if btn_conv is not None:
            try:
                is_icon_only = callable(getattr(btn_conv, "property", None)) and bool(btn_conv.property("icon_only"))
                if is_icon_only:
                    btn_conv.setProperty("active", bool(running))
                    btn_conv.setToolTip(
                        f"{tr('converter.btn_lan_server_active')} — {tr('converter.btn_lan_server_tip')}"
                        if running
                        else tr("converter.btn_lan_server_tip")
                    )
                    st = btn_conv.style()
                    if st is not None:
                        st.unpolish(btn_conv)
                        st.polish(btn_conv)
                    btn_conv.update()
                elif callable(getattr(btn_conv, "setText", None)):
                    btn_conv.setText(
                        tr("converter.btn_lan_server_active") if running else tr("converter.btn_lan_server")
                    )
            except RuntimeError:
                pass

        lib_view = getattr(views, "library", None) if views is not None else None
        for opds_attr in ("online_lib_lan_opds_btn", "btn_lib_lan_opds"):
            btn_opds = getattr(lib_view, opds_attr, None) if lib_view is not None else None
            if (
                btn_opds is not None
                and callable(getattr(btn_opds, "property", None))
                and bool(btn_opds.property("icon_only"))
            ):
                try:
                    btn_opds.setProperty("active", bool(running))
                    st = btn_opds.style()
                    if st is not None:
                        st.unpolish(btn_opds)
                        st.polish(btn_opds)
                    btn_opds.update()
                except RuntimeError:
                    pass

        settings_view = getattr(views, "settings", None) if views is not None else None
        lbl_st = getattr(settings_view, "lbl_lan_settings_status", None) if settings_view is not None else None
        if lbl_st is not None:
            try:
                if running:
                    lbl_st.setText(
                        tr("settings.lan_status_running_opds", url=opds_url)
                        if opds_url
                        else tr("settings.lan_status_running", url=web_url)
                    )
                else:
                    lbl_st.setText(tr("settings.lan_status_stopped"))
            except RuntimeError:
                pass

        btn_tgl = getattr(settings_view, "btn_lan_settings_toggle", None) if settings_view is not None else None
        if btn_tgl is not None:
            try:
                btn_tgl.setText(tr("settings.btn_lan_stop") if running else tr("settings.btn_lan_start"))
            except RuntimeError:
                pass

        if hasattr(self, "refresh_clipper_ui_state"):
            try:
                self.refresh_clipper_ui_state()
            except Exception as e:
                logger.debug("Ошибка обновления UI-статуса веб-клиппера: %s", e)

        if hasattr(self, "refresh_tray_menu"):
            try:
                self.refresh_tray_menu()
            except Exception as e:
                logger.debug("Ошибка обновления меню трея после смены состояния LAN-сервера: %s", e)

    def refresh_clipper_ui_state(self) -> None:
        """Обновляет индикатор статуса и поле токена в карточке веб-клиппера во вкладке «Настройки»."""
        st = self.get_clipper_status()
        settings_view = getattr(getattr(self, "views", None), "settings", None)
        lbl = getattr(settings_view, "lbl_clipper_settings_status", None) if settings_view is not None else None
        if lbl is not None:
            try:
                if st["running"]:
                    lbl.setText(tr("settings.clipper_status_running", port=st["port"]))
                else:
                    lbl.setText(tr("settings.clipper_status_stopped"))
            except RuntimeError:
                pass

        tok_edit = getattr(settings_view, "clipper_token_edit", None) if settings_view is not None else None
        if tok_edit is not None:
            try:
                tok = self.ensure_clipper_token() if st["enabled"] else str(self.app_settings.get("clipper_token", "") or "")
                if tok_edit.text() != tok:
                    tok_edit.setText(tok)
            except RuntimeError:
                pass

    def copy_clipper_token_to_clipboard(self) -> None:
        """Копирует секретный токен веб-клиппера в буфер обмена."""
        tok = self.ensure_clipper_token()
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(tok)
        self.refresh_clipper_ui_state()
        if hasattr(self, "show_toast"):
            try:
                self.show_toast(tr("settings.msg_clipper_token_copied"), kind="success")
            except RuntimeError:
                pass

    def regenerate_clipper_token_clicked(self) -> None:
        """Перегенерирует токен веб-клиппера, обновляет UI и показывает уведомление."""
        self.regenerate_clipper_token()
        self.refresh_clipper_ui_state()
        if hasattr(self, "show_toast"):
            try:
                self.show_toast(tr("settings.msg_clipper_token_regenerated"), kind="info")
            except RuntimeError:
                pass

    def ensure_clipper_loopback_server(self, *, quiet: bool = True) -> bool:
        """Запускает локальный loopback-only сервер (127.0.0.1) для веб-клиппера, если он включён."""
        if not self.is_clipper_enabled():
            return False
        if self.is_lan_server_running() or self.is_clipper_server_running():
            return True
        try:
            self._start_lan_server_instance(bind_mode="loopback_only")
            return True
        except Exception as e:
            logger.exception("Не удалось запустить локальный сервер веб-клиппера: %s", e)
            if not quiet:
                self._notify_message(
                    self._qt_parent(),
                    tr("common.error"),
                    tr("lan_server.err_start", e=format_user_error(e)),
                    "error",
                )
            self.refresh_lan_server_ui_state()
            return False

    def sync_clipper_server_state(self, *, quiet: bool = True) -> None:
        """Синхронизирует режим работы сервера (lan_full / loopback_only / stopped) с настройками клиппера."""
        if getattr(self, "_closing", False):
            return
        if self.is_lan_server_running():
            try:
                self._start_lan_server_instance(bind_mode="lan_full")
            except Exception as e:
                logger.exception("Не удалось перезапустить LAN-сервер после смены настроек клиппера: %s", e)
                if not quiet:
                    self._notify_message(
                        self._qt_parent(),
                        tr("common.error"),
                        tr("lan_server.err_start", e=format_user_error(e)),
                        "error",
                    )
                self.refresh_lan_server_ui_state()
            return

        if self.is_clipper_enabled():
            try:
                self._start_lan_server_instance(bind_mode="loopback_only")
            except Exception as e:
                logger.exception("Не удалось запустить/перезапустить loopback-клиппер: %s", e)
                if not quiet:
                    self._notify_message(
                        self._qt_parent(),
                        tr("common.error"),
                        tr("lan_server.err_start", e=format_user_error(e)),
                        "error",
                    )
                self.refresh_lan_server_ui_state()
        else:
            self.stop_lan_server(refresh_ui=True, force_shutdown=True)

    def start_lan_server_background(self, *, quiet: bool = False) -> bool:
        """Запускает Wi-Fi / LAN + OPDS-сервер в фоне без открытия диалога (с hot-switch из loopback_only)."""
        if self.is_lan_server_running():
            self.sync_lan_server_queue_snapshot()
            self.refresh_lan_server_ui_state()
            return True
        try:
            self._start_lan_server_instance(bind_mode="lan_full")
            return True
        except Exception as e:
            logger.exception("Не удалось запустить Wi-Fi / LAN-сервер в фоне: %s", e)
            if not quiet:
                self._notify_message(
                    self._qt_parent(),
                    tr("common.error"),
                    tr("lan_server.err_start", e=format_user_error(e)),
                    "error",
                )
            self.refresh_lan_server_ui_state()
            return False

    def stop_lan_server(self, *, refresh_ui: bool = True, force_shutdown: bool = False) -> None:
        """Останавливает LAN-сервер; при включённом клиппере и force_shutdown=False переключается в loopback_only."""
        self._ensure_lan_state()
        srv = getattr(self, "_lan_server", None)
        self._lan_server = None
        with self._lan_transfers_lock:
            self._lan_transfers.clear()
        if srv is not None:
            try:
                srv.stop()
            except Exception as e:
                logger.debug("Ошибка остановки LAN-сервера: %s", e)

        if not force_shutdown and not getattr(self, "_closing", False) and self.is_clipper_enabled():
            try:
                self._start_lan_server_instance(bind_mode="loopback_only")
                return
            except Exception as e:
                logger.warning("Не удалось переключить сервер в режим loopback_only после остановки LAN: %s", e)

        if refresh_ui:
            self.refresh_lan_server_ui_state()

    def toggle_lan_server_background(self) -> None:
        """Переключает состояние фонового Wi-Fi / LAN-сервера (из Настроек или трея)."""
        if self.is_lan_server_running():
            self.stop_lan_server()
        else:
            self.start_lan_server_background(quiet=False)

    def copy_lan_opds_url_to_clipboard(self) -> None:
        """Копирует актуальный URL OPDS-каталога (или Web-полки) в буфер обмена."""
        web_url, opds_url = self.get_lan_server_urls()
        target = opds_url or web_url
        if not target:
            return
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(target)

    def init_lan_server_autostart(self) -> None:
        """Автоматически запускает LAN-сервер или локальный loopback-клиппер при старте Versto."""
        want_lan = str(self.app_settings.get("lan_server_autostart", "false")).strip().lower() == "true"
        if want_lan:
            self.start_lan_server_background(quiet=True)
        elif self.is_clipper_enabled():
            self.ensure_clipper_loopback_server(quiet=True)
        else:
            self.refresh_lan_server_ui_state()

    def on_lan_server_setting_changed(self, key: str, value) -> None:
        """Обработчик изменения настроек Wi-Fi / LAN-сервера и веб-клиппера во вкладке «Настройки»."""
        self.app_settings[key] = str(value)
        if hasattr(self, "save_app_settings"):
            self.save_app_settings()
        if key.startswith("clipper_") or (key == "lan_server_port" and self.is_clipper_server_running()):
            self.sync_clipper_server_state(quiet=True)
        if hasattr(self, "refresh_settings_visibility"):
            self.refresh_settings_visibility()

    def open_lan_server_dialog(self, initial_mode: str = "web") -> None:
        """Открывает диалог Wi-Fi / LAN-сервера (подключаясь к фоновому серверу или выполняя hot-switch)."""
        self._ensure_lan_state()
        ips = get_lan_ipv4_addresses()

        if self.is_lan_server_running():
            srv = self._lan_server
            total_cnt, ready_cnt = self.sync_lan_server_queue_snapshot()
        else:
            try:
                srv, total_cnt, ready_cnt = self._start_lan_server_instance(bind_mode="lan_full")
            except Exception as e:
                logger.exception("Не удалось запустить Wi-Fi / LAN-сервер: %s", e)
                self._notify_message(
                    self._qt_parent(),
                    tr("common.error"),
                    tr("lan_server.err_start", e=format_user_error(e)),
                    "error",
                )
                return

        bg_mode = str(self.app_settings.get("lan_server_background_mode", "false")).strip().lower() == "true"
        opds_builder = srv.build_opds_url if srv.opds_enabled else None
        kosync_builder = srv.build_kosync_url if (srv.kosync_enabled and srv.user_state_store is not None) else None

        dlg = LanServerDialog(
            self._qt_parent(),
            ips=ips,
            port=srv.port,
            url_builder=srv.build_base_url,
            opds_url_builder=opds_builder,
            kosync_url_builder=kosync_builder,
            opds_badge_text=self._format_opds_badge(srv, total_cnt) if srv.opds_enabled else "",
            initial_mode=initial_mode,
            books_count=total_cnt,
            ready_count=ready_cnt,
            auth_mode=srv.auth_mode,
            lan_only=srv.lan_only,
            username=srv.username,
            password=srv.password,
            background_mode=bg_mode,
            initial_transfers=self._get_lan_transfer_history(),
        )
        self._lan_server_dialog = dlg

        def _on_apply_settings(cfg: dict) -> None:
            self.app_settings["lan_server_auth_mode"] = str(cfg.get("auth_mode") or "none")
            self.app_settings["lan_server_lan_only"] = "true" if cfg.get("lan_only", True) else "false"
            self.app_settings["lan_server_username"] = str(cfg.get("username") or "fbc")
            self.app_settings["lan_server_password"] = str(cfg.get("password") or "")
            if hasattr(self, "save_app_settings"):
                self.save_app_settings()
            if hasattr(self, "refresh_settings_visibility"):
                self.refresh_settings_visibility()
            try:
                new_srv, new_total, new_ready = self._start_lan_server_instance(bind_mode="lan_full")
                if new_srv.auth_mode != self.app_settings.get("lan_server_auth_mode"):
                    self.app_settings["lan_server_auth_mode"] = new_srv.auth_mode
                    if hasattr(self, "save_app_settings"):
                        self.save_app_settings()
                dlg.update_server_endpoint(
                    port=new_srv.port,
                    url_builder=new_srv.build_base_url,
                    opds_url_builder=new_srv.build_opds_url if new_srv.opds_enabled else None,
                    kosync_url_builder=new_srv.build_kosync_url if (new_srv.kosync_enabled and new_srv.user_state_store is not None) else None,
                    opds_badge_text=self._format_opds_badge(new_srv, new_total) if new_srv.opds_enabled else "",
                    books_count=new_total,
                    ready_count=new_ready,
                )
            except Exception as err:
                logger.exception("Ошибка перезапуска LAN-сервера: %s", err)
                self._notify_message(dlg, tr("common.error"), tr("lan_server.err_start", e=format_user_error(err)), "error")

        def _on_bg_changed(keep_bg: bool) -> None:
            val = "true" if keep_bg else "false"
            self.app_settings["lan_server_background_mode"] = val
            srefs = getattr(getattr(self, "views", None), "settings", None)
            bg_sel = getattr(srefs, "lan_bg_mode_selector", None) if srefs is not None else None
            if bg_sel is not None:
                try:
                    bg_sel.set(val)
                except RuntimeError:
                    pass
            if hasattr(self, "save_app_settings"):
                self.save_app_settings()

        dlg.settings_apply_requested.connect(_on_apply_settings)
        dlg.background_mode_changed.connect(_on_bg_changed)
        try:
            dlg.exec()
        finally:
            keep_running = bool(getattr(dlg, "keep_running_on_close", False))
            if getattr(self, "_lan_server_dialog", None) is dlg:
                self._lan_server_dialog = None
            try:
                dlg.deleteLater()
            except RuntimeError:
                pass
            if not keep_running:
                self.stop_lan_server()
            else:
                self.refresh_lan_server_ui_state()
