"""Встроенный одноразовый Wi-Fi / LAN HTTP-сервер для беспроводной доставки книг из очереди конвертера.

Работает полностью средствами стандартной библиотеки Python (`http.server.ThreadingHTTPServer`),
без сторонних веб-фреймворков и без доступа к живым структурам UI из фоновых потоков.
"""

from __future__ import annotations

import base64
import collections
import hashlib
import hmac
import os
import secrets
import threading
import time
from http.server import ThreadingHTTPServer

from core.app_identity import APP_NAME
from core.clipper_jobs import ClipperJobManager
from core.fb2_processor import (
    DEFAULT_LIBRARY_METADATA_POLICY,
    convert_book_file,
    copy_meta_dict,
    load_book_xml,
    merge_library_metadata,
    normalize_library_metadata_policy,
    parse_metadata,
)
from core.inpx_library import build_inpx_library_meta, resolve_book_source
from core.lan_http_utils import (
    _EPUB_FORMATS,
    _OPDS_CONVERT_FORMATS,
    _SAFE_ASCII_RE,
    _VALID_AUTH_MODES,
    DEFAULT_LAN_PORT,
    MAX_ARCHIVE_BOOK_BYTES,
    MAX_CACHE_BYTES,
    MAX_CACHE_FILES,
    MAX_CONCURRENT_CONVERSIONS,
    MAX_OPDS_COVER_CACHE,
    SOCKET_TIMEOUT_SEC,
    STREAM_CHUNK_BYTES,
    LanQueueBook,
    _extract_display_ext,
    _LanConversionCache,
    _OpdsCoverCache,
    build_content_disposition,
    detect_client_label,
    get_lan_ipv4_addresses,
    guess_ebook_mime,
    is_allowed_lan_client,
    is_valid_epub_archive,
    parse_byte_range,
)
from core.lan_http_utils import render_digests_html as _render_digests_html
from core.lan_http_utils import render_libraries_html as _render_libraries_html
from core.lan_http_utils import render_queue_html as _render_queue_html
from core.lan_web_handler import _LanRequestHandler
from core.logger import get_logger
from core.opds_feed import OPDS_PAGE_SIZE

logger = get_logger("lan_server")

MAX_CONCURRENT_ON_DEMAND_DOWNLOADS = 2

__all__ = [
    "DEFAULT_LAN_PORT",
    "MAX_CONCURRENT_CONVERSIONS",
    "MAX_CONCURRENT_ON_DEMAND_DOWNLOADS",
    "MAX_CACHE_FILES",
    "MAX_CACHE_BYTES",
    "MAX_ARCHIVE_BOOK_BYTES",
    "MAX_OPDS_COVER_CACHE",
    "STREAM_CHUNK_BYTES",
    "SOCKET_TIMEOUT_SEC",
    "_VALID_AUTH_MODES",
    "_OPDS_CONVERT_FORMATS",
    "_SAFE_ASCII_RE",
    "LanQueueBook",
    "get_lan_ipv4_addresses",
    "is_allowed_lan_client",
    "guess_ebook_mime",
    "build_content_disposition",
    "parse_byte_range",
    "detect_client_label",
    "_extract_display_ext",
    "_LanConversionCache",
    "_OpdsCoverCache",
    "_QuietThreadingHTTPServer",
    "LanDeliveryServer",
    "_LanRequestHandler",
]


MAX_CONCURRENT_CONNECTIONS = 16
AUTH_RATE_LIMIT_MAX_FAILS = 10
AUTH_RATE_LIMIT_WINDOW_SEC = 60.0
AUTH_RATE_LIMIT_BLOCK_SEC = 60.0
_VALID_BIND_MODES = ("lan_full", "loopback_only")


class _QuietThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address,
        handler_cls,
        owner: LanDeliveryServer,
        *,
        max_connections: int = MAX_CONCURRENT_CONNECTIONS,
    ):
        self.owner = owner
        self._conn_sem = threading.BoundedSemaphore(max(1, int(max_connections)))
        super().__init__(server_address, handler_cls)

    def process_request(self, request, client_address) -> None:
        if not self._conn_sem.acquire(blocking=False):
            logger.warning("LAN-сервер: превышен лимит одновременных подключений от %s", client_address)
            try:
                self.shutdown_request(request)
            except (OSError, ValueError):
                pass
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._conn_sem.release()
            raise

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._conn_sem.release()

    def handle_error(self, request, client_address) -> None:
        # Подавляем шумные BrokenPipeError / ConnectionResetError от мобильных браузеров
        import sys

        exc = sys.exc_info()[1]
        if isinstance(exc, (BrokenPipeError, ConnectionResetError, TimeoutError)):
            logger.debug("Клиент %s закрыл соединение: %s", client_address, exc)
            return
        logger.debug("Ошибка обработки HTTP-запроса от %s: %s", client_address, exc)


class LanDeliveryServer:
    """Встроенный HTTP + мини-OPDS 1.2 сервер для беспроводной доставки очереди и INPX-библиотеки."""

    def __init__(
        self,
        *,
        app_name: str = APP_NAME,
        app_version: str = "",
        auth_mode: str = "token",
        token: str = "",
        username: str = "fbc",
        password: str = "",
        lan_only: bool = True,
        convert_context_provider=None,
        inpx_index=None,
        owns_inpx_index: bool = False,
        inpx_path: str = "",
        inpx_books_dir: str = "",
        user_state_store=None,
        online_catalog_index=None,
        local_folder_sources: list | None = None,
        app_data_dir: str = "",
        opds_enabled: bool = True,
        kosync_enabled: bool = True,
        opds_page_size: int = OPDS_PAGE_SIZE,
        on_transfer=None,
        bind_mode: str = "lan_full",
        clipper_enabled: bool = False,
        clipper_token: str = "",
        clipper_allow_lan: bool = False,
        clipper_default_action: str = "library_and_queue",
        clipper_include_images: bool = True,
        clipper_library_dir: str = "",
        on_clipper_saved=None,
        on_demand_download: bool = False,
        on_demand_downloader=None,
        online_credentials=None,
        on_cloud_book_downloaded=None,
        filename_tokens=None,
        app_filename_mode: str = "",
        live_reader_keys_provider=None,
    ) -> None:
        self.app_name = app_name
        self.app_version = app_version
        norm_bind_mode = str(bind_mode or "lan_full").strip().lower()
        self.bind_mode = norm_bind_mode if norm_bind_mode in _VALID_BIND_MODES else "lan_full"
        norm_mode = str(auth_mode or "token").strip().lower()
        self.auth_mode = norm_mode if norm_mode in _VALID_AUTH_MODES else "token"
        self.token = str(token or "").strip() or secrets.token_urlsafe(16)
        self.username = str(username or "fbc").strip()
        self.password = str(password or "")
        if self.auth_mode == "basic" and not self.password:
            logger.warning(
                "LAN-сервер: выбран режим basic с пустым паролем — автопереключение на режим token."
            )
            self.auth_mode = "token"
        self.lan_only = bool(lan_only)
        self._convert_context_provider = convert_context_provider
        self.inpx_index = inpx_index
        self._owns_inpx_index = bool(owns_inpx_index)
        self.inpx_path = str(inpx_path or "").strip()
        self.inpx_books_dir = str(inpx_books_dir or "").strip()
        self.user_state_store = user_state_store
        self.online_catalog_index = online_catalog_index
        self._live_reader_keys_provider = live_reader_keys_provider
        self._local_folder_sources: list = list(local_folder_sources or [])
        self._local_sources_by_id: dict[str, object] = {
            str(getattr(src, "source_id", "")): src
            for src in self._local_folder_sources
            if str(getattr(src, "source_id", "")).strip()
        }
        self.app_data_dir = str(app_data_dir or "").strip()
        self.opds_enabled = bool(opds_enabled)
        self.kosync_enabled = bool(kosync_enabled)
        self.opds_page_size = max(5, min(200, int(opds_page_size or OPDS_PAGE_SIZE)))
        self._on_transfer = on_transfer
        self.clipper_enabled = bool(clipper_enabled)
        self.clipper_token = str(clipper_token or "").strip()
        self.clipper_allow_lan = bool(clipper_allow_lan)
        self.clipper_default_action = (
            str(clipper_default_action or "library_and_queue").strip().lower()
            if str(clipper_default_action or "").strip().lower() in ("library", "library_and_queue")
            else "library_and_queue"
        )
        self.clipper_include_images = bool(clipper_include_images)
        self.clipper_library_dir = str(clipper_library_dir or "").strip()
        self._on_clipper_saved = on_clipper_saved
        self.on_demand_download = bool(on_demand_download)
        self._on_demand_downloader = on_demand_downloader
        self._online_credentials = online_credentials
        self._on_cloud_book_downloaded = on_cloud_book_downloaded
        self._filename_tokens = filename_tokens
        self._app_filename_mode = str(app_filename_mode or "")

        self._lock = threading.RLock()
        self._books: list[LanQueueBook] = []
        self._books_by_id: dict[str, LanQueueBook] = {}
        self._server: _QuietThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._cache: _LanConversionCache | None = None
        self._clipper_jobs: ClipperJobManager | None = None
        self._cover_cache = _OpdsCoverCache()
        self._local_cover_cache: dict[int, tuple[bytes | None, str | None]] = {}
        self._on_demand_sem = threading.Semaphore(MAX_CONCURRENT_ON_DEMAND_DOWNLOADS)
        self._on_demand_locks: dict[str, tuple[threading.Lock, int]] = {}
        self._on_demand_cancel_event = threading.Event()
        self._auth_failures: dict[str, collections.deque[float]] = {}
        self._auth_blocked_until: dict[str, float] = {}
        self._port: int = 0
        self._bind_host: str = "127.0.0.1" if self.bind_mode == "loopback_only" else "0.0.0.0"

    @property
    def is_running(self) -> bool:
        return self._server is not None and self._thread is not None and self._thread.is_alive()

    @property
    def port(self) -> int:
        return self._port

    @property
    def bind_host(self) -> str:
        return self._bind_host

    @property
    def clipper_job_manager(self) -> ClipperJobManager | None:
        return self._clipper_jobs

    @property
    def has_inpx(self) -> bool:
        return bool(
            self.opds_enabled
            and self.inpx_index is not None
            and self.inpx_path
            and os.path.isfile(self.inpx_index.db_path)
        )

    @property
    def has_downloaded_libraries(self) -> bool:
        return bool(
            self.online_catalog_index is not None
            and self._local_sources_by_id
            and os.path.isfile(self.online_catalog_index.db_path)
        )

    @property
    def has_local_folders(self) -> bool:
        return bool(self.opds_enabled and self.has_downloaded_libraries)

    def get_local_folder_sources(self) -> list:
        return list(self._local_folder_sources)

    def get_local_folder_source(self, source_id: str):
        return self._local_sources_by_id.get(str(source_id or ""))

    def _is_local_path_within_source(self, source_id: str, local_path: str) -> bool:
        src = self.get_local_folder_source(source_id)
        if src is None or not local_path:
            return False
        storage_mode = str(getattr(src, "storage_mode", "") or "").strip().lower()
        if storage_mode and (storage_mode == "custom" or self.app_data_dir):
            from core.online_libraries.path_templates import resolve_source_storage_dir

            root_dir = resolve_source_storage_dir(src, self.app_data_dir)
        else:
            root_dir = os.path.expanduser(str(getattr(src, "custom_dir", "") or "").strip())
        if not root_dir:
            return False
        try:
            real_root = os.path.realpath(root_dir)
            real_target = os.path.realpath(local_path)
            return os.path.commonpath([real_root, real_target]) == real_root
        except (OSError, ValueError):
            return False

    def get_downloaded_libraries_counts(self) -> tuple[list[tuple[str, str, int]], int]:
        if not self.has_downloaded_libraries:
            return [], 0
        from core.online_libraries.models import MEDIA_TYPE_COMIC, MEDIA_TYPE_TEXT

        entries: list[tuple[str, str, int]] = []
        total = 0
        for src in self._local_folder_sources:
            sid = str(getattr(src, "source_id", "") or "")
            if not sid:
                continue
            sname = str(getattr(src, "name", "") or sid)
            cnt = 0
            try:
                mtypes = tuple(getattr(src, "include_media_types", ()) or (MEDIA_TYPE_TEXT, MEDIA_TYPE_COMIC))
                counts = self.online_catalog_index.get_counts(sid, media_types=mtypes)
                if self.on_demand_download:
                    cnt = int(counts.get("downloaded", 0)) + int(counts.get("cloud", 0))
                else:
                    cnt = int(counts.get("downloaded", 0))
            except Exception as exc:
                logger.debug("LAN-сервер: не удалось получить число книг источника %s: %s", sid, exc)
                cnt = 0
            entries.append((sid, sname, cnt))
            total += cnt
        return entries, total

    def get_local_folders_summary(self) -> tuple[int, int]:
        if not self.has_local_folders:
            return 0, 0
        entries, total = self.get_downloaded_libraries_counts()
        return len(entries), total

    def get_inpx_summary(self) -> tuple[str, int]:
        if not self.has_inpx:
            return "", 0
        meta = self.inpx_index.get_meta() or {}
        name = str(meta.get("collection_name") or os.path.splitext(os.path.basename(self.inpx_path))[0])
        try:
            total = int(meta.get("total_books") or 0)
        except (TypeError, ValueError):
            total = 0
        return name, total

    def url_prefix(self) -> str:
        if self.auth_mode == "token":
            return f"/s/{self.token}"
        return ""

    def build_base_url(self, host_ip: str) -> str:
        prefix = self.url_prefix()
        return f"http://{host_ip}:{self._port}{prefix}/"

    def build_opds_url(self, host_ip: str) -> str:
        prefix = self.url_prefix()
        return f"http://{host_ip}:{self._port}{prefix}/opds"

    def build_kosync_url(self, host_ip: str) -> str:
        prefix = self.url_prefix()
        return f"http://{host_ip}:{self._port}{prefix}/kosync"

    def update_queue_snapshot(self, books: list[LanQueueBook]) -> None:
        clean = list(books or [])
        with self._lock:
            self._books = clean
            self._books_by_id = {b.item_id: b for b in clean}

    def get_queue_snapshot(self) -> list[LanQueueBook]:
        with self._lock:
            return list(self._books)

    def get_book(self, item_id: str) -> LanQueueBook | None:
        with self._lock:
            return self._books_by_id.get(str(item_id or ""))

    def _handle_clipper_saved(self, event: dict) -> None:
        self._emit_transfer(
            client_ip="127.0.0.1",
            user_agent="Send to Versto",
            filename=str(event.get("filename") or event.get("title") or "article.fb2"),
            mode="clipper",
            size_bytes=0,
        )
        cb = self._on_clipper_saved
        if cb is not None:
            try:
                cb(dict(event))
            except Exception as exc:
                logger.debug("Ошибка callback on_clipper_saved: %s", exc)

    def _init_clipper_jobs(self) -> ClipperJobManager | None:
        if not self.clipper_enabled:
            return None
        if self._clipper_jobs is None:
            self._clipper_jobs = ClipperJobManager(
                library_dir_provider=lambda: self.clipper_library_dir,
                on_saved=self._handle_clipper_saved,
                default_action=self.clipper_default_action,
                default_include_images=self.clipper_include_images,
            )
        return self._clipper_jobs

    def start(
        self,
        *,
        bind_host: str | None = None,
        port: int = DEFAULT_LAN_PORT,
        fallback_random_port: bool = True,
    ) -> int:
        if self.is_running:
            return self._port
        default_host = "127.0.0.1" if self.bind_mode == "loopback_only" else "0.0.0.0"
        self._bind_host = str(bind_host if bind_host is not None else default_host) or default_host
        if self.bind_mode != "loopback_only":
            if self._bind_host in ("0.0.0.0", "::", ""):
                logger.warning(
                    "LAN-сервер привязывается ко всем сетевым интерфейсам (%s); используйте lan_only=True или авторизацию.",
                    self._bind_host or "0.0.0.0",
                )
            if self.auth_mode == "none":
                logger.warning(
                    "LAN-сервер запущен без авторизации (auth_mode='none') на %s — любой клиент в сети получит доступ.",
                    self._bind_host or "0.0.0.0",
                )
        req_port = int(port or 0)
        if not (0 <= req_port <= 65535):
            req_port = DEFAULT_LAN_PORT

        self._on_demand_cancel_event.clear()
        self._cache = _LanConversionCache()
        self._init_clipper_jobs()
        try:
            try:
                srv = _QuietThreadingHTTPServer((self._bind_host, req_port), _LanRequestHandler, self)
            except OSError:
                if not fallback_random_port or req_port == 0:
                    raise
                srv = _QuietThreadingHTTPServer((self._bind_host, 0), _LanRequestHandler, self)
        except Exception:
            if self._clipper_jobs is not None:
                self._clipper_jobs.shutdown(wait=False)
                self._clipper_jobs = None
            self._cache.cleanup()
            self._cache = None
            raise

        self._server = srv
        self._port = int(srv.server_address[1])
        self._thread = threading.Thread(
            target=srv.serve_forever,
            kwargs={"poll_interval": 0.25},
            name="FbcLanServer",
            daemon=True,
        )
        self._thread.start()
        logger.info(
            "LAN-сервер запущен на %s:%d (mode=%s, auth=%s, lan_only=%s, clipper=%s)",
            self._bind_host,
            self._port,
            self.bind_mode,
            self.auth_mode,
            self.lan_only,
            self.clipper_enabled,
        )
        return self._port

    def stop(self, timeout: float = 3.0) -> None:
        self._on_demand_cancel_event.set()
        clipper_jobs = self._clipper_jobs
        self._clipper_jobs = None
        if clipper_jobs is not None:
            clipper_jobs.shutdown(wait=False)

        cache = self._cache
        self._cache = None
        if cache is not None:
            cache.cancel_event.set()

        srv = self._server
        th = self._thread
        self._server = None
        self._thread = None
        self._port = 0

        if srv is not None:
            try:
                srv.shutdown()
            except (OSError, RuntimeError) as exc:
                logger.debug("Ошибка остановки LAN-сервера (shutdown): %s", exc)
            try:
                srv.server_close()
            except (OSError, RuntimeError) as exc:
                logger.debug("Ошибка закрытия сокета LAN-сервера: %s", exc)
        if th is not None and th.is_alive():
            th.join(timeout=timeout)
        if cache is not None:
            cache.cleanup()
        self._cover_cache.clear()
        with self._lock:
            self._local_cover_cache.clear()
        if self._owns_inpx_index and self.inpx_index is not None:
            idx = self.inpx_index
            self.inpx_index = None
            self._owns_inpx_index = False
            try:
                idx.close()
            except Exception as e:
                logger.debug("Ошибка закрытия собственного INPX-индекса LAN-сервера: %s", e)
        logger.info("LAN-сервер остановлен")

    def _prune_auth_blocked_locked(self, now: float) -> None:
        """Удаляет истёкшие блокировки и ограничивает размер _auth_blocked_until (вызывать под self._lock)."""
        expired_blocks = [
            ip for ip, until in self._auth_blocked_until.items()
            if until <= now
        ]
        for ip in expired_blocks:
            self._auth_blocked_until.pop(ip, None)
        while len(self._auth_blocked_until) >= 512:
            oldest_ip = min(self._auth_blocked_until, key=self._auth_blocked_until.get)
            self._auth_blocked_until.pop(oldest_ip, None)

    def _is_auth_rate_limited(self, client_ip: str) -> int:
        """Возвращает оставшиеся секунды блокировки IP при превышении лимита ошибок авторизации (0 если нет)."""
        if not client_ip:
            return 0
        now = time.monotonic()
        with self._lock:
            until = self._auth_blocked_until.get(client_ip, 0.0)
            if until > now:
                return max(1, int(until - now) + 1)
            if until:
                self._auth_blocked_until.pop(client_ip, None)
            if len(self._auth_blocked_until) > 64:
                self._prune_auth_blocked_locked(now)
        return 0

    def _record_auth_failure(self, client_ip: str) -> int:
        """Фиксирует неудачную попытку авторизации и при превышении лимита блокирует IP."""
        if not client_ip:
            return 0
        now = time.monotonic()
        cutoff = now - AUTH_RATE_LIMIT_WINDOW_SEC
        with self._lock:
            dq = self._auth_failures.get(client_ip)
            if dq is None:
                if len(self._auth_failures) >= 256:
                    # Сначала удаляем только просроченные записи, затем старейшие по FIFO
                    expired_ips = [
                        ip for ip, q in self._auth_failures.items()
                        if not q or q[-1] < cutoff
                    ]
                    for ip in expired_ips:
                        self._auth_failures.pop(ip, None)
                    while len(self._auth_failures) >= 256:
                        oldest_ip = next(iter(self._auth_failures))
                        self._auth_failures.pop(oldest_ip, None)
                    self._prune_auth_blocked_locked(now)
                dq = collections.deque()
                self._auth_failures[client_ip] = dq
            while dq and dq[0] < cutoff:
                dq.popleft()
            dq.append(now)
            if len(dq) >= AUTH_RATE_LIMIT_MAX_FAILS:
                self._prune_auth_blocked_locked(now)
                self._auth_blocked_until[client_ip] = now + AUTH_RATE_LIMIT_BLOCK_SEC
                dq.clear()
                logger.warning("LAN-сервер: превышен лимит ошибок авторизации с %s (блокировка на %ds)", client_ip, int(AUTH_RATE_LIMIT_BLOCK_SEC))
                return int(AUTH_RATE_LIMIT_BLOCK_SEC)
        return 0

    def _clear_auth_failures(self, client_ip: str) -> None:
        if not client_ip:
            return
        with self._lock:
            self._auth_failures.pop(client_ip, None)
            self._auth_blocked_until.pop(client_ip, None)

    def _check_basic_auth(self, auth_header: str) -> bool:
        if not self.password:
            return False
        if not auth_header or not auth_header.startswith("Basic "):
            return False
        try:
            decoded = base64.b64decode(auth_header[6:].strip()).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return False
        if ":" not in decoded:
            return False
        user, pwd = decoded.split(":", 1)
        return hmac.compare_digest(user, self.username) and hmac.compare_digest(pwd, self.password)

    def _emit_transfer(self, *, client_ip: str, user_agent: str, filename: str, mode: str, size_bytes: int) -> None:
        cb = self._on_transfer
        if cb is None:
            return
        try:
            cb({
                "timestamp": time.strftime("%H:%M:%S"),
                "client_ip": client_ip,
                "client_label": detect_client_label(user_agent),
                "filename": filename,
                "mode": mode,
                "size_bytes": int(size_bytes),
            })
        except Exception as e:
            logger.debug("Ошибка callback on_transfer: %s", e)

    def _can_convert_on_the_fly(self) -> bool:
        if self._convert_context_provider is None:
            return False
        try:
            ctx = self._convert_context_provider()
        except Exception as exc:
            logger.debug("LAN-сервер: не удалось получить контекст конвертации: %s", exc)
            return False
        fbc_cmd = str((ctx or {}).get("fbc_cmd") or "")
        return bool(fbc_cmd and os.path.isfile(fbc_cmd))

    def _convert_snapshot_on_the_fly(
        self,
        book_snapshot: dict,
        cache_key: str,
        fmt: str,
        *,
        ctx: dict | None = None,
    ) -> str:
        """Общий путь конвертации снимка книги на лету через кэш ``_LanConversionCache``."""
        if self._cache is None or self._convert_context_provider is None:
            raise RuntimeError("Конвертация на лету недоступна.")
        eff_ctx = ctx if ctx is not None else (self._convert_context_provider() or {})
        fbc_cmd = str(eff_ctx.get("fbc_cmd") or "")
        fbc_config = str(eff_ctx.get("fbc_config") or "")
        base_dir = str(eff_ctx.get("base_dir") or "")
        title_style_params = dict(eff_ctx.get("title_style_params") or {})
        compression = eff_ctx.get("compression")
        no_cover = bool(eff_ctx.get("no_cover", False))
        image_color_profile = str(eff_ctx.get("image_color_profile") or "none")
        jpeg_quality = int(eff_ctx.get("jpeg_quality", 95) or 95)
        image_color_profile_custom = eff_ctx.get("image_color_profile_custom")
        if not fbc_cmd or not os.path.isfile(fbc_cmd):
            raise RuntimeError("Бинарник fb2cng не найден.")

        def _do_convert(dest_dir: str, cancel_event: threading.Event) -> str:
            created = convert_book_file(
                fbc_cmd,
                fbc_config,
                base_dir,
                book_snapshot,
                dest_dir,
                fmt,
                title_style_params,
                compression=compression,
                cancel_event=cancel_event,
                debug=False,
                no_cover=no_cover,
                image_color_profile=image_color_profile,
                jpeg_quality=jpeg_quality,
                image_color_profile_custom=image_color_profile_custom,
            )
            if not created:
                raise RuntimeError("Конвертер не вернул выходной файл.")
            norm_target = str(fmt or "").strip().lower()
            selected = created[0]
            if norm_target in _EPUB_FORMATS:
                for cand_out in created:
                    if cand_out.lower().endswith(".epub"):
                        selected = cand_out
                        break
                if not is_valid_epub_archive(selected):
                    raise RuntimeError(
                        "Конвертер создал некорректный EPUB-архив (отсутствует META-INF/container.xml)."
                    )
            return selected

        return self._cache.get_or_convert(cache_key, _do_convert)

    def _convert_book_on_the_fly(self, book: LanQueueBook) -> str:
        if self._cache is None or self._convert_context_provider is None:
            raise RuntimeError("Конвертация на лету недоступна.")
        ctx = self._convert_context_provider() or {}
        selected_format = str(book.target_format or ctx.get("selected_format") or "epub3")
        no_cover = bool(ctx.get("no_cover", False))
        image_color_profile = str(ctx.get("image_color_profile") or "none")

        snap = book.book_snapshot or {}
        cleaned_path = str(snap.get("cleaned_xml_path") or "")
        active_src = cleaned_path if (cleaned_path and os.path.isfile(cleaned_path)) else str(book.source_path or "")
        src_sig = ""
        if active_src and os.path.isfile(active_src):
            try:
                st = os.stat(active_src)
                src_sig = f"{active_src}:{st.st_mtime_ns}:{st.st_size}"
            except OSError:
                src_sig = active_src
        content_sig = hashlib.sha256(
            repr((
                snap.get("meta") or {},
                bool(snap.get("cover_modified", False)),
                len(snap.get("cover_bytes") or b""),
                bool(snap.get("content_modified", False)),
                src_sig,
            )).encode("utf-8")
        ).hexdigest()[:12]
        cache_key = (
            f"{book.item_id}:{selected_format}:{book.target_filename}:"
            f"{int(bool(no_cover))}:{image_color_profile}:{content_sig}"
        )
        return self._convert_snapshot_on_the_fly(book.book_snapshot, cache_key, selected_format, ctx=ctx)

    def _get_selected_convert_format(self) -> str:
        if self._convert_context_provider is None:
            return ""
        try:
            ctx = self._convert_context_provider() or {}
            return str(ctx.get("selected_format") or "").strip().lower()
        except Exception as exc:
            logger.debug("LAN-сервер: не удалось получить выбранный формат конвертации: %s", exc)
            return ""

    def _convert_inpx_book_on_the_fly(self, book_row: dict, fmt: str) -> str:
        if self._cache is None or self._convert_context_provider is None:
            raise RuntimeError("Конвертация на лету недоступна.")
        src = resolve_book_source(self.inpx_path, book_row, books_dir=self.inpx_books_dir)
        if not src or not os.path.isfile(src["path"]):
            raise FileNotFoundError("Исходный файл книги не найден.")

        ctx = self._convert_context_provider() or {}
        no_cover = bool(ctx.get("no_cover", False))
        image_color_profile = str(ctx.get("image_color_profile") or "none")
        meta_policy = normalize_library_metadata_policy(
            ctx.get("library_metadata_policy", DEFAULT_LIBRARY_METADATA_POLICY)
        )
        xml_bytes = load_book_xml(src["path"], src["archive_entry"])
        file_meta = parse_metadata(xml_bytes) if xml_bytes else {}
        library_meta = src.get("library_meta") or build_inpx_library_meta(book_row)
        merged_meta = merge_library_metadata(file_meta, library_meta, policy=meta_policy)
        book_snapshot = {
            "path": src["path"],
            "archive_entry": src["archive_entry"],
            "display_name": str(merged_meta.get("title") or book_row.get("title") or book_row.get("file") or ""),
            "source_format": str(book_row.get("ext") or "fb2").lower(),
            "meta": merged_meta,
            "orig_meta": copy_meta_dict(file_meta) if file_meta else None,
            "cover_bytes": None,
            "cover_mime": None,
            "cover_modified": False,
        }
        bid = int(book_row.get("id") or 0)
        cache_key = f"inpx:{bid}:{fmt}:{meta_policy}:{int(bool(no_cover))}:{image_color_profile}"
        return self._convert_snapshot_on_the_fly(book_snapshot, cache_key, fmt, ctx=ctx)

    def _get_local_book_cover(self, rowid: int, book) -> tuple[bytes | None, str | None]:
        from core.online_libraries.models import get_book_local_files, resolve_book_local_file

        source_id = getattr(book, "source_id", "")
        candidates: list[tuple[str, str]] = []
        seen_paths: set[str] = set()
        primary_path, primary_fmt = resolve_book_local_file(book, verify_exists=True)
        if not primary_path:
            primary_path = str(getattr(book, "local_path", "") or "")
            primary_fmt = str(getattr(book, "local_format", "") or "")
        if primary_path and os.path.isfile(primary_path) and self._is_local_path_within_source(source_id, primary_path):
            candidates.append((primary_path, primary_fmt))
            seen_paths.add(primary_path)
        for fk, info in get_book_local_files(book, verify_exists=True).items():
            cand_p = str(info.get("path") or "")
            if cand_p and cand_p not in seen_paths and os.path.isfile(cand_p) and self._is_local_path_within_source(source_id, cand_p):
                candidates.append((cand_p, fk))
                seen_paths.add(cand_p)
        if not candidates:
            return None, None

        sig_parts: list[tuple[str, int, int]] = []
        for cand_p, _cand_fmt in candidates:
            try:
                st = os.stat(cand_p)
                sig_parts.append((cand_p, st.st_mtime_ns, st.st_size))
            except OSError:
                sig_parts.append((cand_p, 0, 0))
        cache_sig = tuple(sig_parts)
        with self._lock:
            cached = self._local_cover_cache.get(rowid)
            if cached is not None and cached[0] == cache_sig and cached[1]:
                return cached[1], cached[2]

        cov_bytes: bytes | None = None
        cov_mime: str | None = None
        try:
            from core.online_libraries import extract_local_file_preview

            for cand_p, cand_fmt in candidates:
                preview = extract_local_file_preview(cand_p, cand_fmt)
                if preview.get("cover_bytes"):
                    cov_bytes = preview.get("cover_bytes")
                    cov_mime = preview.get("cover_mime") or "image/jpeg"
                    break
        except Exception as e:
            logger.debug("Ошибка извлечения обложки локальной книги %s: %s", rowid, e)

        if not cov_bytes and getattr(book, "cover_url", ""):
            src = self.get_local_folder_source(source_id)
            if src is not None:
                try:
                    from core.online_libraries import OnlineLibraryCredentials, create_provider

                    creds = self._online_credentials if self._online_credentials is not None else OnlineLibraryCredentials()
                    provider = create_provider(src, creds)
                    remote_cov = provider.fetch_cover_bytes(str(book.cover_url))
                    if remote_cov:
                        cov_bytes = remote_cov
                        cov_mime = "image/jpeg"
                except Exception as e:
                    logger.debug("Ошибка загрузки удалённой обложки для локальной книги %s: %s", rowid, e)

        if cov_bytes:
            with self._lock:
                if len(self._local_cover_cache) >= MAX_OPDS_COVER_CACHE:
                    oldest = next(iter(self._local_cover_cache))
                    self._local_cover_cache.pop(oldest, None)
                self._local_cover_cache[rowid] = (cache_sig, cov_bytes, cov_mime)
        return cov_bytes, cov_mime

    def _convert_local_book_on_the_fly(self, rowid: int, book, fmt: str) -> str:
        if self._cache is None or self._convert_context_provider is None:
            raise RuntimeError("Конвертация на лету недоступна.")
        from core.online_libraries.models import get_book_local_files, resolve_book_local_file

        target_fmt = "epub3" if str(fmt or "").strip().lower() == "epub" else str(fmt or "").strip().lower()
        local_path = ""
        local_fmt = ""
        local_files = get_book_local_files(book, verify_exists=True)
        _preferred_src_order = ("fb2", "fb2.zip", "fb3", "docx", "rtf", "txt", "md", "epub")
        ordered_keys = [k for k in _preferred_src_order if k in local_files] + [
            k for k in local_files if k not in _preferred_src_order
        ]
        for fk in ordered_keys:
            info = local_files.get(fk) or {}
            if fk not in ("cbz", "cbr", "pdf") and info.get("path"):
                cand_p = str(info["path"])
                if fk == "epub" and not is_valid_epub_archive(cand_p) and len(ordered_keys) > 1:
                    continue
                local_path = cand_p
                local_fmt = fk
                break
        if not local_path:
            local_path, local_fmt = resolve_book_local_file(book, verify_exists=True)
        if not local_path:
            local_path = str(getattr(book, "local_path", "") or "")
            local_fmt = str(getattr(book, "local_format", "") or "")
        if not self._is_local_path_within_source(getattr(book, "source_id", ""), local_path):
            raise PermissionError("Путь локальной книги выходит за пределы каталога библиотеки.")
        if not local_path or not os.path.isfile(local_path):
            raise FileNotFoundError("Исходный файл книги не найден.")

        ctx = self._convert_context_provider() or {}
        no_cover = bool(ctx.get("no_cover", False))
        image_color_profile = str(ctx.get("image_color_profile") or "none")

        xml_bytes = load_book_xml(local_path, None)
        file_meta = parse_metadata(xml_bytes) if xml_bytes else {}
        book_snapshot = {
            "path": local_path,
            "archive_entry": None,
            "display_name": str(file_meta.get("title") or getattr(book, "title", "") or os.path.basename(local_path)),
            "source_format": str(local_fmt or "fb2").lower(),
            "meta": file_meta,
            "orig_meta": copy_meta_dict(file_meta) if file_meta else None,
            "cover_bytes": None,
            "cover_mime": None,
            "cover_modified": False,
        }
        try:
            st = os.stat(local_path)
            sig = f"{st.st_mtime_ns}:{st.st_size}"
        except OSError:
            sig = ""
        cache_key = f"local:{rowid}:{target_fmt}:{int(bool(no_cover))}:{image_color_profile}:{sig}"
        return self._convert_snapshot_on_the_fly(book_snapshot, cache_key, target_fmt, ctx=ctx)

    def _acquire_on_demand_lock(self, key: str) -> threading.Lock:
        with self._lock:
            entry = self._on_demand_locks.get(key)
            if entry is None:
                lk = threading.Lock()
                self._on_demand_locks[key] = (lk, 1)
            else:
                lk, refcount = entry
                self._on_demand_locks[key] = (lk, refcount + 1)
            return lk

    def _release_on_demand_lock(self, key: str) -> None:
        with self._lock:
            entry = self._on_demand_locks.get(key)
            if entry is None:
                return
            lk, refcount = entry
            new_ref = refcount - 1
            if new_ref <= 0:
                self._on_demand_locks.pop(key, None)
            else:
                self._on_demand_locks[key] = (lk, new_ref)

    def _download_cloud_book_default(self, src, book, req_fmt: str, cancel_event: threading.Event) -> str:
        from core.fb2_processor import ConversionCancelledError
        from core.online_libraries import (
            OnlineLibraryCredentials,
            OnlineLibraryDownloadManager,
            OnlineLibraryError,
            clean_downloaded_fb2,
            create_provider,
        )
        from core.online_libraries.base import AuthRequiredError, DrmRestrictedError
        from core.online_libraries.models import (
            DEFAULT_FORMAT_PRIORITY,
            PROVIDER_AUTHOR_TODAY,
            expand_equivalent_formats,
        )
        from core.online_libraries.path_templates import resolve_source_storage_dir

        storage_root = resolve_source_storage_dir(src, self.app_data_dir)
        if not storage_root:
            raise OnlineLibraryError("Library storage directory is not configured")
        os.makedirs(storage_root, exist_ok=True)
        creds = self._online_credentials if self._online_credentials is not None else OnlineLibraryCredentials()
        provider = create_provider(src, creds)

        norm_req = str(req_fmt or "").strip().lstrip(".").lower()
        want_convertible = norm_req in (_OPDS_CONVERT_FORMATS | {"epub"})

        def _current_remote_formats() -> list[str]:
            out: list[str] = []
            for f in (getattr(book, "available_formats", ()) or ()):
                nf = str(f).strip().lstrip(".").lower()
                if nf and nf not in out:
                    out.append(nf)
            for k in (getattr(book, "download_urls", None) or {}):
                nk = str(k).strip().lstrip(".").lower()
                if nk and nk not in out:
                    out.append(nk)
            return out

        remote_fmts = set(_current_remote_formats())
        req_equiv = expand_equivalent_formats(norm_req) if (norm_req and norm_req != "source") else ()
        attempts_queue: list[tuple[str, ...]] = []
        if req_equiv and (any(eq in remote_fmts for eq in req_equiv) or not want_convertible):
            attempts_queue.append(req_equiv)
        attempts_queue.append(DEFAULT_FORMAT_PRIORITY)

        tried_single_fmts: set[str] = set()
        max_attempts = 4
        attempt_num = 0
        last_error = "Cloud download failed"
        while attempts_queue and attempt_num < max_attempts:
            pref_fmts = attempts_queue.pop(0)
            attempt_num += 1
            manager = OnlineLibraryDownloadManager(
                provider,
                self.online_catalog_index,
                storage_root,
                max_workers=1,
                path_template=getattr(src, "path_template", None) or None,
                filename_mode=getattr(src, "filename_mode", None) or None,
                filename_tokens=self._filename_tokens,
                app_filename_mode=self._app_filename_mode,
                preferred_formats=pref_fmts,
                skip_existing=True,
            )
            summary = manager.download_books([book], cancel_event=cancel_event)
            if not summary.tasks:
                last_error = "Download manager returned no tasks"
                continue
            task = summary.tasks[0]
            if task.target_format:
                tried_single_fmts.add(str(task.target_format).strip().lstrip(".").lower())
            if len(pref_fmts) == 1:
                tried_single_fmts.add(str(pref_fmts[0]).strip().lstrip(".").lower())
            if task.status == "cancelled":
                raise ConversionCancelledError("LAN server is stopping")
            if task.status == "done" or (task.status == "skipped" and task.local_path and os.path.isfile(task.local_path)):
                local_path = str(task.local_path)
                if (
                    getattr(src, "auto_clean_fb2", False)
                    and getattr(src, "provider_type", "") != PROVIDER_AUTHOR_TODAY
                    and local_path.lower().endswith((".fb2", ".fb2.zip"))
                ):
                    try:
                        clean_downloaded_fb2(local_path)
                    except Exception as exc:
                        logger.debug("Ошибка автоочистки FB2 после on-demand скачивания %s: %s", local_path, exc)
                cb = self._on_cloud_book_downloaded
                if cb is not None:
                    try:
                        cb(str(getattr(src, "source_id", "") or ""), str(getattr(book, "remote_id", "") or ""), local_path)
                    except Exception as exc:
                        logger.debug("Ошибка callback on_cloud_book_downloaded: %s", exc)
                return local_path
            if task.status == "skipped":
                raise DrmRestrictedError(task.error or "DRM restricted")
            last_error = task.error or "Cloud download failed"
            low_err = last_error.lower()
            if "повторной авториз" in low_err or "требуется авториз" in low_err or "401" in low_err or "сессия истекла" in low_err:
                raise AuthRequiredError(last_error)

            # Если провайдер отклонил первый выбранный формат (например, HTTP 403/404 для fb2.zip),
            # добавляем в очередь оставшиеся доступные форматы книги в порядке DEFAULT_FORMAT_PRIORITY.
            if not attempts_queue:
                avail_now = _current_remote_formats()
                ordered_fallbacks = [f for f in DEFAULT_FORMAT_PRIORITY if f in avail_now] + [
                    f for f in avail_now if f not in DEFAULT_FORMAT_PRIORITY
                ]
                for fb_fmt in ordered_fallbacks:
                    if fb_fmt in tried_single_fmts:
                        continue
                    if want_convertible and fb_fmt in ("cbz", "cbr", "pdf"):
                        continue
                    attempts_queue.append((fb_fmt,))
            if attempts_queue:
                logger.debug(
                    "On-demand download fallback for %s (fmt=%s failed: %s) -> next=%s",
                    getattr(book, "remote_id", ""),
                    task.target_format or norm_req,
                    last_error,
                    attempts_queue[0],
                )
        raise OnlineLibraryError(last_error)

    def _ensure_cloud_book_downloaded(self, rowid: int, book, req_fmt: str) -> str:
        from core.fb2_processor import ConversionCancelledError
        from core.online_libraries.base import DrmRestrictedError
        from core.online_libraries.models import (
            expand_equivalent_formats,
            get_book_local_files,
            resolve_book_local_file,
        )

        if self._on_demand_cancel_event.is_set():
            raise ConversionCancelledError("LAN server is stopping")
        if getattr(book, "is_drm_only", False):
            raise DrmRestrictedError("DRM restricted")
        src = self.get_local_folder_source(getattr(book, "source_id", ""))
        if src is None:
            raise FileNotFoundError("Library source not found")

        norm_fmt = str(req_fmt or "source").strip().lstrip(".").lower() or "source"
        lock_key = f"{book.source_id}:{book.remote_id}:{norm_fmt}"
        key_lock = self._acquire_on_demand_lock(lock_key)
        try:
            with key_lock:
                if self._on_demand_cancel_event.is_set():
                    raise ConversionCancelledError("LAN server is stopping")
                refreshed = self.online_catalog_index.get_book_by_rowid(rowid) or book
                if getattr(refreshed, "is_drm_only", False):
                    raise DrmRestrictedError("DRM restricted")
                local_files = get_book_local_files(refreshed, verify_exists=True)
                if norm_fmt == "source":
                    existing_path, _ = resolve_book_local_file(refreshed, verify_exists=True)
                    if existing_path and self._is_local_path_within_source(refreshed.source_id, existing_path):
                        return existing_path
                else:
                    for eq in expand_equivalent_formats(norm_fmt):
                        entry = local_files.get(eq)
                        if entry and entry.get("path") and os.path.isfile(str(entry["path"])):
                            cand = str(entry["path"])
                            if self._is_local_path_within_source(refreshed.source_id, cand):
                                return cand
                    if norm_fmt in _OPDS_CONVERT_FORMATS and local_files:
                        existing_path, _ = resolve_book_local_file(refreshed, verify_exists=True)
                        if existing_path and self._is_local_path_within_source(refreshed.source_id, existing_path):
                            return existing_path

                with self._on_demand_sem:
                    if self._on_demand_cancel_event.is_set():
                        raise ConversionCancelledError("LAN server is stopping")
                    if self._on_demand_downloader is not None:
                        downloaded_path = str(
                            self._on_demand_downloader(src, refreshed, norm_fmt, self._on_demand_cancel_event) or ""
                        )
                    else:
                        downloaded_path = self._download_cloud_book_default(
                            src, refreshed, norm_fmt, self._on_demand_cancel_event
                        )
                if not downloaded_path or not os.path.isfile(downloaded_path):
                    raise FileNotFoundError("Downloaded book file not found")
                if not self._is_local_path_within_source(refreshed.source_id, downloaded_path):
                    raise PermissionError("Path outside library root")
                return downloaded_path
        finally:
            self._release_on_demand_lock(lock_key)

    def _get_user_state_books_by_libid_keys(self, book_keys) -> list[dict]:
        rows: list[dict] = []
        if self.has_inpx:
            libids = [k[5:] for k in book_keys if isinstance(k, str) and k.startswith("inpx:") and len(k) > 5]
            if libids:
                by_lid = self.inpx_index.get_books_by_libids(libids)
                rows.extend(by_lid.values())
        if self.has_local_folders:
            from core.online_libraries.models import get_book_local_files

            lib_keys = [k for k in book_keys if isinstance(k, str) and k.startswith("lib:")]
            if lib_keys:
                pairs = self.online_catalog_index.get_books_by_tracker_keys(
                    lib_keys,
                    allowed_source_ids=list(self._local_sources_by_id.keys()),
                )
                for rowid, book in pairs:
                    has_local = bool(
                        str(getattr(book, "local_path", "") or "").strip()
                        or get_book_local_files(book, verify_exists=False)
                    )
                    if not has_local and not (self.on_demand_download and not getattr(book, "is_drm_only", False)):
                        continue
                    rows.append({
                        "_local_rowid": rowid,
                        "_remote_book": book,
                        "author": book.author_display,
                        "title": book.title,
                    })
        rows.sort(key=lambda r: (str(r.get("author") or "").lower(), str(r.get("title") or "").lower()))
        return rows

    def _get_live_reader_keys(self) -> frozenset[str] | None:
        provider = self._live_reader_keys_provider
        if not callable(provider):
            return None
        try:
            keys = provider()
        except Exception as exc:
            logger.debug("LAN-сервер: не удалось получить live-ключи ридера: %s", exc)
            return None
        if keys is None:
            return None
        return frozenset(str(k) for k in keys if k)

    def evaluate_smart_shelf_for_server(self, shelf):
        """Вычисляет умную полку в контексте доступных LAN-серверу каталогов и инвентаря ридера."""
        from core.smart_shelves import evaluate_smart_shelf

        return evaluate_smart_shelf(
            shelf,
            self.user_state_store,
            inpx_index=self.inpx_index if self.has_inpx else None,
            online_catalog_index=self.online_catalog_index if self.has_downloaded_libraries else None,
            source_configs=self._local_folder_sources,
            live_reader_keys=self._get_live_reader_keys(),
            include_cloud_online=self.on_demand_download,
        )

    def smart_shelf_items_to_opds_books(self, result) -> list[dict]:
        """Преобразует элементы вычисленной умной полки в список записей для OPDS-фида."""
        from core.online_libraries.models import get_book_local_files

        rows: list[dict] = []
        for item in getattr(result, "items", ()) or ():
            if item.source_kind == "inpx" and isinstance(item.inpx_row, dict):
                if self.has_inpx:
                    rows.append(item.inpx_row)
                continue
            if item.remote_book is not None and item.local_rowid is not None:
                if item.source_id not in self._local_sources_by_id:
                    continue
                book = item.remote_book
                has_local = bool(
                    str(getattr(book, "local_path", "") or "").strip()
                    or get_book_local_files(book, verify_exists=False)
                )
                if not has_local and not (self.on_demand_download and not getattr(book, "is_drm_only", False)):
                    continue
                rows.append({
                    "_local_rowid": int(item.local_rowid),
                    "_remote_book": book,
                    "author": book.author_display,
                    "title": book.title,
                })
        return rows

    def get_digest_runs_for_server(self, *, limit: int = 200) -> list:
        """Возвращает выпуски дайджестов из user_state_store с существующим файлом на диске."""
        if self.user_state_store is None:
            return []
        try:
            runs = self.user_state_store.list_digest_runs(limit=limit)
        except Exception as exc:
            logger.debug("LAN-сервер: не удалось получить выпуски дайджестов: %s", exc)
            return []
        valid = []
        for r in runs:
            conv_p = str(getattr(r, "converted_path", "") or "")
            fb2_p = str(getattr(r, "fb2_path", "") or "")
            if (conv_p and os.path.isfile(conv_p)) or (fb2_p and os.path.isfile(fb2_p)):
                valid.append(r)
        return valid

    def get_digest_run_by_id(self, run_id: int):
        """Находит выпуск дайджеста по ID среди доступных выпусков."""
        for r in self.get_digest_runs_for_server(limit=500):
            if int(getattr(r, "id", 0) or 0) == int(run_id):
                return r
        return None

    def _convert_digest_run_on_the_fly(self, run, fmt: str) -> str:
        """Конвертирует выпуск дайджеста (FB2) в целевой формат на лету через кэш LAN-сервера."""
        if self._cache is None or self._convert_context_provider is None:
            raise RuntimeError("Конвертация на лету недоступна.")
        target_fmt = "epub3" if str(fmt or "").strip().lower() == "epub" else str(fmt or "").strip().lower()
        fb2_p = str(getattr(run, "fb2_path", "") or "")
        conv_p = str(getattr(run, "converted_path", "") or "")
        src_p = fb2_p if (fb2_p and os.path.isfile(fb2_p)) else conv_p
        if not src_p or not os.path.isfile(src_p):
            raise FileNotFoundError("Исходный файл дайджеста не найден.")
        ctx = self._convert_context_provider() or {}
        no_cover = bool(ctx.get("no_cover", False))
        image_color_profile = str(ctx.get("image_color_profile") or "none")
        xml_bytes = load_book_xml(src_p, None)
        file_meta = parse_metadata(xml_bytes) if xml_bytes else {}
        book_snapshot = {
            "path": src_p,
            "archive_entry": None,
            "display_name": str(file_meta.get("title") or getattr(run, "title", "") or os.path.basename(src_p)),
            "source_format": "fb2",
            "meta": file_meta,
            "orig_meta": copy_meta_dict(file_meta) if file_meta else None,
            "cover_bytes": None,
            "cover_mime": None,
            "cover_modified": False,
        }
        try:
            st = os.stat(src_p)
            sig = f"{st.st_mtime_ns}:{st.st_size}"
        except OSError:
            sig = ""
        cache_key = f"digest:{int(getattr(run, 'id', 0) or 0)}:{target_fmt}:{int(bool(no_cover))}:{image_color_profile}:{sig}"
        return self._convert_snapshot_on_the_fly(book_snapshot, cache_key, target_fmt, ctx=ctx)

    def render_queue_html(self) -> bytes:
        """Формирует лёгкую HTML-страницу с очередью конвертера (оптимизирована для браузеров e-ink)."""
        has_libs = self.has_downloaded_libraries
        _entries, total_libs = self.get_downloaded_libraries_counts() if has_libs else ([], 0)
        digests_cnt = len(self.get_digest_runs_for_server())
        return _render_queue_html(
            self.get_queue_snapshot(),
            app_name=self.app_name,
            prefix=self.url_prefix(),
            can_convert=self._can_convert_on_the_fly(),
            opds_enabled=self.opds_enabled,
            has_libraries=has_libs,
            libraries_books_count=total_libs,
            digests_count=digests_cnt,
        )

    def render_digests_html(self, *, page: int = 1) -> bytes:
        """Формирует HTML-страницу выпусков «Периодики» для веб-полки."""
        all_runs = self.get_digest_runs_for_server(limit=500)
        page_size = self.opds_page_size
        eff_page = max(1, int(page or 1))
        offset = (eff_page - 1) * page_size
        slice_runs = all_runs[offset : offset + page_size]
        has_libs = self.has_downloaded_libraries
        _entries, total_libs = self.get_downloaded_libraries_counts() if has_libs else ([], 0)
        return _render_digests_html(
            slice_runs,
            total_count=len(all_runs),
            page=eff_page,
            page_size=page_size,
            queue_count=len(self.get_queue_snapshot()),
            has_libraries=has_libs,
            libraries_books_count=total_libs,
            app_name=self.app_name,
            prefix=self.url_prefix(),
            can_convert=self._can_convert_on_the_fly(),
            convert_format=self._get_selected_convert_format(),
            opds_enabled=self.opds_enabled,
        )

    def render_libraries_html(
        self,
        *,
        source_id: str = "",
        smart_shelf_id: int | None = None,
        query: str = "",
        page: int = 1,
    ) -> bytes:
        """Формирует HTML-страницу скачанных книг всех подключённых библиотек для веб-полки."""
        from core.online_libraries.models import MEDIA_TYPE_COMIC, MEDIA_TYPE_TEXT, get_book_local_files

        entries, total_all = self.get_downloaded_libraries_counts()
        page_size = self.opds_page_size
        eff_page = max(1, int(page or 1))
        offset = (eff_page - 1) * page_size
        clean_q = str(query or "").strip()
        clean_sid = str(source_id or "").strip() if smart_shelf_id is None else ""
        st_filter = "available" if self.on_demand_download else "downloaded"

        smart_shelves_list: list[tuple[int, str]] = []
        selected_smart_obj = None
        if self.user_state_store is not None:
            try:
                for sh in self.user_state_store.list_smart_shelves():
                    smart_shelves_list.append((int(sh.id), str(sh.name)))
                    if smart_shelf_id is not None and int(sh.id) == int(smart_shelf_id):
                        selected_smart_obj = sh
            except Exception as exc:
                logger.debug("LAN-сервер: не удалось получить список умных полок: %s", exc)

        items: list[tuple[int, object]] = []
        total_filtered = 0
        if self.has_downloaded_libraries:
            if selected_smart_obj is not None:
                res = self.evaluate_smart_shelf_for_server(selected_smart_obj)
                q_low = clean_q.lower()
                matched: list[tuple[int, object]] = []
                for it in res.items:
                    if it.remote_book is None or it.local_rowid is None:
                        continue
                    if it.source_id not in self._local_sources_by_id:
                        continue
                    book = it.remote_book
                    has_local = bool(
                        str(getattr(book, "local_path", "") or "").strip()
                        or get_book_local_files(book, verify_exists=False)
                    )
                    if not has_local and not (self.on_demand_download and not getattr(book, "is_drm_only", False)):
                        continue
                    if q_low:
                        hay = f"{it.title} {it.author} {it.series}".lower()
                        if q_low not in hay:
                            continue
                    matched.append((int(it.local_rowid), book))
                total_filtered = len(matched)
                items = matched[offset : offset + page_size]
            elif clean_sid:
                src = self.get_local_folder_source(clean_sid)
                if src is not None:
                    mtypes = tuple(getattr(src, "include_media_types", ()) or (MEDIA_TYPE_TEXT, MEDIA_TYPE_COMIC))
                    res = self.online_catalog_index.search_with_rowids(
                        clean_sid,
                        query=clean_q,
                        media_types=mtypes,
                        status_filter=st_filter,
                        limit=page_size,
                        offset=offset,
                    )
                    items = list(res.get("items") or [])
                    total_filtered = int(res.get("total") or 0)
            else:
                all_sids = [sid for sid, _sname, _cnt in entries]
                res = self.online_catalog_index.search_across_sources_with_rowids(
                    all_sids,
                    clean_q,
                    status_filter=st_filter,
                    limit=page_size,
                    offset=offset,
                )
                items = list(res.get("items") or [])
                total_filtered = int(res.get("total") or 0)

        return _render_libraries_html(
            items,
            sources=entries,
            smart_shelves=smart_shelves_list,
            selected_smart_shelf_id=int(selected_smart_obj.id) if selected_smart_obj is not None else None,
            total_all=total_all,
            total_filtered=total_filtered,
            selected_source_id=clean_sid,
            query=clean_q,
            page=eff_page,
            page_size=page_size,
            queue_count=len(self.get_queue_snapshot()),
            app_name=self.app_name,
            prefix=self.url_prefix(),
            can_convert=self._can_convert_on_the_fly(),
            convert_format=self._get_selected_convert_format(),
            opds_enabled=self.opds_enabled,
            on_demand_download=self.on_demand_download,
            digests_count=len(self.get_digest_runs_for_server()),
        )
