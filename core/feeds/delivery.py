"""Автономная конвертация и доставка автодайджестов по каналам рецептов (headless, без Qt)."""

from __future__ import annotations

import copy
import os
import tempfile
from typing import Any

from core.config import DEFAULT_OUTPUT_FORMAT
from core.device_sync import EBOOK_SYNC_EXTENSIONS
from core.email_sender import send_converted_files_via_email
from core.fb2_processor import (
    FORMAT_EXT_MAP,
    ConversionCancelledError,
    convert_book_file,
    copy_meta_dict,
    extract_cover_from_fb2,
    parse_metadata,
)
from core.logger import get_logger
from core.network_delivery import (
    sync_books_to_koreader,
    sync_books_to_sftp,
    sync_books_to_webdav,
)
from core.remarkable_driver import REMARKABLE_BOOK_EXTENSIONS, sync_books_to_remarkable
from core.watch_rules import PRESET_CURRENT_TOKEN, build_isolated_conversion_env

logger = get_logger("feeds.delivery")

_FORMAT_ALIASES: dict[str, str] = {
    "epub": "epub3",
}

_DIRECT_TRANSPORTS: frozenset[str] = frozenset({"email", "webdav", "koreader", "sftp", "remarkable"})
_NO_TRANSPORT_CHANNELS: frozenset[str] = frozenset({"", "none", "opds_only", "usb_pending"})


def resolve_digest_output_format(
    recipe_output_format: str | None,
    app_settings: dict[str, Any] | None = None,
) -> str:
    """Нормализует целевой формат дайджеста в токен движка Versto (или ``'fb2'`` без конвертации)."""
    raw = str(recipe_output_format or "").strip().lower()
    if raw == "fb2":
        return "fb2"
    if not raw:
        cfg_fmt = str((app_settings or {}).get("output_format") or DEFAULT_OUTPUT_FORMAT).strip().lower()
        raw = cfg_fmt or DEFAULT_OUTPUT_FORMAT
    mapped = _FORMAT_ALIASES.get(raw, raw)
    if mapped == "fb2":
        return "fb2"
    if mapped not in FORMAT_EXT_MAP:
        raise ValueError(f"Неподдерживаемый формат вывода рецепта: {recipe_output_format!r}")
    return mapped


def convert_digest_fb2(
    fb2_path: str,
    output_format: str,
    *,
    fbc_cmd: str,
    base_config_path: str,
    base_css_path: str,
    fonts_dir: str,
    presets_dir: str,
    base_dir: str,
    app_settings: dict[str, Any] | None = None,
    cancel_event=None,
) -> str:
    """Выполняет изолированную конвертацию FB2-дайджеста через движок Versto без очереди Конвертера."""
    if not fb2_path or not os.path.isfile(fb2_path):
        raise FileNotFoundError(f"Файл дайджеста не найден: {fb2_path}")

    target_format = resolve_digest_output_format(output_format, app_settings)
    if target_format == "fb2":
        return fb2_path

    if not fbc_cmd or not os.path.isfile(fbc_cmd):
        raise RuntimeError("Движок конвертации fb2cng не найден. Установите или укажите fb2cng в Настройках.")

    if cancel_event is not None and cancel_event.is_set():
        raise ConversionCancelledError("Конвертация дайджеста отменена.")

    dest_dir = os.path.dirname(os.path.abspath(fb2_path)) or "."
    with open(fb2_path, "rb") as fh:
        xml_bytes = fh.read()

    meta = parse_metadata(xml_bytes)
    cover_bytes, cover_mime = extract_cover_from_fb2(xml_bytes)
    item_data = {
        "path": fb2_path,
        "archive_entry": None,
        "source_key": os.path.abspath(fb2_path),
        "display_name": os.path.basename(fb2_path),
        "meta": meta,
        "orig_meta": copy_meta_dict(meta),
        "cover_bytes": cover_bytes,
        "cover_mime": cover_mime,
        "cover_modified": False,
    }

    with tempfile.TemporaryDirectory(prefix="versto_digest_env_") as env_dir:
        merged_settings, tmp_cfg, _tmp_css, title_style = build_isolated_conversion_env(
            env_dir,
            base_config_path,
            base_css_path,
            fonts_dir,
            copy.deepcopy(app_settings or {}),
            presets_dir,
            PRESET_CURRENT_TOKEN,
        )
        compression = None
        if target_format == "azw3":
            compression = merged_settings.get("azw3_compression", "standard")
        elif target_format in ("kfx", "azw8"):
            compression = merged_settings.get("kfx_compression", "none")
        no_cover = str(merged_settings.get("no_cover", "false")).strip().lower() == "true"
        try:
            jpeg_q = int(merged_settings.get("jpeg_quality_level", "95"))
        except (TypeError, ValueError):
            jpeg_q = 95

        created = convert_book_file(
            fbc_cmd,
            tmp_cfg,
            base_dir,
            item_data,
            dest_dir,
            target_format,
            title_style,
            compression=compression,
            cancel_event=cancel_event,
            debug=False,
            no_cover=no_cover,
            image_color_profile=merged_settings.get("image_color_profile", "none"),
            jpeg_quality=jpeg_q,
            image_color_profile_custom=merged_settings.get("image_color_profile_custom"),
        )

    if not created:
        raise RuntimeError(f"Конвертация дайджеста в формат {target_format} не создала выходной файл.")
    return created[0]


def _validate_file_for_channel(filepath: str, channel: str) -> None:
    low = os.path.basename(filepath).lower()
    if channel == "remarkable":
        if not low.endswith(REMARKABLE_BOOK_EXTENSIONS):
            raise ValueError(
                f"Канал доставки reMarkable поддерживает только PDF и EPUB (получен файл {os.path.basename(filepath)})."
            )
    elif channel in ("webdav", "sftp", "koreader"):
        if not low.endswith(EBOOK_SYNC_EXTENSIONS):
            raise ValueError(
                f"Канал доставки {channel} не поддерживает формат файла {os.path.basename(filepath)}. "
                "Выберите в рецепте EPUB, KEPUB, AZW3, KFX или PDF."
            )


def _extract_book_meta_map(fb2_path: str, target_path: str) -> dict[str, dict[str, Any]]:
    try:
        with open(fb2_path, "rb") as fh:
            meta = parse_metadata(fh.read())
    except Exception:
        return {}
    if not isinstance(meta, dict):
        return {}
    abs_target = os.path.abspath(target_path)
    return {
        abs_target: copy_meta_dict(meta),
        os.path.basename(target_path): copy_meta_dict(meta),
    }


def deliver_digest_file(
    fb2_path: str,
    recipe: Any = None,
    *,
    fbc_cmd: str = "",
    base_config_path: str = "",
    base_css_path: str = "",
    fonts_dir: str = "",
    presets_dir: str = "",
    base_dir: str = "",
    app_settings: dict[str, Any] | None = None,
    app_name: str = "Versto",
    app_version: str = "",
    cancel_event=None,
) -> str:
    """Конвертирует дайджест в ``recipe.output_format`` и доставляет его по каналу рецепта.

    Не требует подключённого USB-ридера и не обращается к очереди Конвертера.
    Возвращает путь к итоговому файлу (сконвертированному или исходному ``fb2_path``).
    """
    cfg = copy.deepcopy(app_settings or {})
    channel = str(getattr(recipe, "delivery_channel", "") or "").strip().lower()
    raw_fmt = str(getattr(recipe, "output_format", "") or "").strip().lower()

    if channel in _NO_TRANSPORT_CHANNELS and not raw_fmt:
        # Если формат не задан явно и доставка не идёт в сетевой транспорт — оставляем FB2 без лишнего запуска fbc.
        target_path = fb2_path
    else:
        target_format = resolve_digest_output_format(raw_fmt, cfg)
        if target_format == "fb2":
            target_path = fb2_path
        else:
            target_path = convert_digest_fb2(
                fb2_path,
                target_format,
                fbc_cmd=fbc_cmd,
                base_config_path=base_config_path,
                base_css_path=base_css_path,
                fonts_dir=fonts_dir,
                presets_dir=presets_dir,
                base_dir=base_dir,
                app_settings=cfg,
                cancel_event=cancel_event,
            )

    if channel in _NO_TRANSPORT_CHANNELS:
        return target_path

    if channel not in _DIRECT_TRANSPORTS:
        raise ValueError(f"Неподдерживаемый канал доставки дайджеста: {channel!r}")

    _validate_file_for_channel(target_path, channel)
    source_dir = os.path.dirname(os.path.abspath(target_path)) or "."

    if channel == "email":
        send_converted_files_via_email(
            cfg,
            [target_path],
            app_name,
            app_version,
            cancel_event=cancel_event,
        )
        return target_path

    if channel == "webdav":
        res = sync_books_to_webdav(
            source_dir,
            str(cfg.get("webdav_url") or ""),
            username=str(cfg.get("webdav_username") or ""),
            password=str(cfg.get("webdav_password") or ""),
            remote_dir=str(cfg.get("webdav_remote_dir") or ""),
            dry_run=False,
            explicit_files=[target_path],
            cancel_event=cancel_event,
        )
        if res.get("no_books"):
            raise RuntimeError("Нет подходящего файла дайджеста для отправки по WebDAV.")
        return target_path

    if channel == "sftp":
        try:
            sftp_port = int(cfg.get("sftp_port") or 22)
        except (TypeError, ValueError):
            sftp_port = 22
        res = sync_books_to_sftp(
            source_dir,
            str(cfg.get("sftp_host") or ""),
            port=sftp_port,
            username=str(cfg.get("sftp_username") or ""),
            key_path=str(cfg.get("sftp_key_path") or ""),
            remote_dir=str(cfg.get("sftp_remote_dir") or ""),
            dry_run=False,
            explicit_files=[target_path],
            cancel_event=cancel_event,
        )
        if res.get("no_books"):
            raise RuntimeError("Нет подходящего файла дайджеста для отправки по SFTP.")
        return target_path

    if channel == "koreader":
        try:
            kr_port = int(cfg.get("koreader_port") or 9090)
        except (TypeError, ValueError):
            kr_port = 9090
        res = sync_books_to_koreader(
            source_dir,
            host=str(cfg.get("koreader_host") or ""),
            port=kr_port,
            password=str(cfg.get("koreader_password") or ""),
            remote_dir=str(cfg.get("koreader_remote_dir") or ""),
            book_metadata_map=_extract_book_meta_map(fb2_path, target_path),
            dry_run=False,
            explicit_files=[target_path],
            cancel_event=cancel_event,
        )
        if res.get("no_books"):
            raise RuntimeError("Нет подходящего файла дайджеста для отправки в KOReader.")
        return target_path

    # channel == "remarkable"
    res = sync_books_to_remarkable(
        source_dir,
        cfg,
        dry_run=False,
        explicit_files=[target_path],
        cancel_event=cancel_event,
    )
    if res.get("no_books"):
        raise RuntimeError("Нет подходящего файла дайджеста для отправки на reMarkable.")
    return target_path
