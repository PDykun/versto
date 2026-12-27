"""Чистая headless бизнес-логика пакетных операций очереди конвертера (без зависимостей от PyQt6)."""

from __future__ import annotations

import copy
import os
from collections.abc import Mapping, MutableMapping, Sequence
from dataclasses import dataclass
from typing import Any

from core.config import DEFAULT_OUTPUT_FORMAT, DEVICE_PROFILES
from core.css_styles import (
    DEFAULT_CSS_UI_STATE,
    MONOCHROME_CSS_UI_STATE,
    generate_css_content,
)
from core.fb2_genres import normalize_genre_list
from core.fb2_processor import (
    apply_fb2_typography,
    apply_spam_cleanup,
    copy_meta_dict,
    export_cleaned_fb2,
    get_book_xml,
    load_cleaner_rules,
    merge_library_metadata,
    parse_metadata,
    save_cleaned_xml_to_source,
    write_session_cleaned_fb2,
)
from core.image_optimizer import get_display_color_palette
from core.logger import get_logger
from core.presets import (
    apply_preset_to_settings,
    find_preset_for_device_profile,
    find_preset_payload_by_name,
)
from core.queue_models import (
    BOOK_OVERRIDE_KEYS,
    BookChange,
    BookStateSnapshot,
    CleanerRulesPaths,
    CleanSummary,
    CleanTargetAction,
    InspectorCleanRequest,
    normalize_book_overrides,
)
from core.queue_store import apply_bg_book_updates, snapshot_book_for_bg_task, snapshot_book_state
from core.settings_services import apply_device_profile_to_settings

logger = get_logger("app")


@dataclass(frozen=True, slots=True)
class BatchCleanApplySummary:
    """Результат разбора ответа пакетного Чистильщика для применения в UI/Undo."""

    queue_changes: tuple[BookChange, ...]
    queue_revisions: tuple[tuple[str, int], ...]
    source_updated_ids: tuple[str, ...]
    skipped_clean: int
    errors: tuple[tuple[str, str], ...]
    total_removed: int
    total_orphans: int
    save_to_source: bool

    @property
    def cleaned_count(self) -> int:
        return len(self.queue_changes) + len(self.source_updated_ids)


def collect_common_batch_meta(
    files_data: Mapping[str, Mapping[str, Any]],
    item_ids: Sequence[str],
    *,
    keys: Sequence[str] = ("last", "first", "mid", "series", "lang"),
) -> dict[str, str]:
    """Возвращает общие значения метаданных по выбранным книгам (или пустую строку при расхождении)."""
    common_meta: dict[str, str] = {}
    for key in keys:
        vals: set[str] = set()
        for item_id in item_ids:
            data = files_data.get(item_id)
            if data is not None:
                vals.add(str((data.get("meta") or {}).get(key, "")))
        common_meta[key] = next(iter(vals)) if len(vals) == 1 else ""
    return common_meta


def build_batch_edit_changes(
    files_data: Mapping[str, Mapping[str, Any]],
    item_ids: Sequence[str],
    updates: Mapping[str, Any] | None,
    *,
    genre_op: tuple[str, Sequence[str]] | None = None,
) -> list[BookChange]:
    """Формирует список Undo-изменений для пакетного редактирования метаданных и жанров."""
    if not updates and genre_op is None:
        return []
    changes: list[BookChange] = []
    for item_id in item_ids:
        data = files_data.get(item_id)
        if data is None:
            continue
        before = snapshot_book_state(data)
        after_meta = copy_meta_dict(before.meta)
        if updates:
            after_meta.update(updates)
        if genre_op is not None:
            g_mode, g_codes = genre_op
            cur_genres = normalize_genre_list(after_meta.get("genres"))
            if g_mode == "replace":
                after_meta["genres"] = list(g_codes)
            elif g_mode == "add":
                after_meta["genres"] = normalize_genre_list(cur_genres + list(g_codes))
            elif g_mode == "remove":
                drop = set(g_codes)
                after_meta["genres"] = [g for g in cur_genres if g not in drop]
        after = BookStateSnapshot(
            meta=after_meta,
            meta_source=before.meta_source,
            cover_bytes=before.cover_bytes,
            cover_mime=before.cover_mime,
            cover_modified=before.cover_modified,
            cleaned_xml_path=before.cleaned_xml_path,
            content_modified=before.content_modified,
            clean_summary=before.clean_summary,
            overrides=normalize_book_overrides(before.overrides),
        )
        if before != after:
            changes.append(BookChange(item_id=item_id, before=before, after=after))
    return changes


def build_autonumber_changes(
    files_data: Mapping[str, Mapping[str, Any]],
    item_ids: Sequence[str],
) -> list[BookChange]:
    """Формирует список Undo-изменений для последовательной автонумерации книг в серии."""
    changes: list[BookChange] = []
    for seq_num, item_id in enumerate(item_ids, start=1):
        data = files_data.get(item_id)
        if data is None:
            continue
        before = snapshot_book_state(data)
        after_meta = copy_meta_dict(before.meta)
        after_meta["num"] = str(seq_num)
        after = BookStateSnapshot(
            meta=after_meta,
            meta_source=before.meta_source,
            cover_bytes=before.cover_bytes,
            cover_mime=before.cover_mime,
            cover_modified=before.cover_modified,
            cleaned_xml_path=before.cleaned_xml_path,
            content_modified=before.content_modified,
            clean_summary=before.clean_summary,
            overrides=normalize_book_overrides(before.overrides),
        )
        if before != after:
            changes.append(BookChange(item_id=item_id, before=before, after=after))
    return changes


def can_reload_meta_from_file(
    files_data: Mapping[str, Mapping[str, Any]],
    item_ids: Sequence[str],
) -> bool:
    """Проверяет, есть ли среди выбранных книг те, чьи метаданные отличаются от исходного файла."""
    for item_id in item_ids:
        data = files_data.get(item_id)
        if data is None:
            continue
        orig = data.get("orig_meta")
        if (isinstance(orig, dict) and data.get("meta") != orig) or data.get("meta_source") == "library":
            return True
    return False


def can_apply_library_meta(
    files_data: Mapping[str, Mapping[str, Any]],
    item_ids: Sequence[str],
) -> bool:
    """Проверяет, можно ли применить метаданные библиотеки (library_priority) к выбранным книгам."""
    for item_id in item_ids:
        data = files_data.get(item_id)
        if data is None:
            continue
        lib_meta = data.get("library_meta")
        if not isinstance(lib_meta, dict) or not lib_meta:
            continue
        base_file_meta = data.get("orig_meta") or data.get("meta") or {}
        merged = merge_library_metadata(base_file_meta, lib_meta, policy="library_priority")
        if data.get("meta") != merged:
            return True
    return False


def build_library_meta_changes(
    files_data: Mapping[str, Mapping[str, Any]],
    item_ids: Sequence[str],
) -> list[BookChange]:
    """Формирует список Undo-изменений для применения метаданных библиотеки (library_priority)."""
    changes: list[BookChange] = []
    for item_id in item_ids:
        data = files_data.get(item_id)
        if data is None:
            continue
        lib_meta = data.get("library_meta")
        if not isinstance(lib_meta, dict) or not lib_meta:
            continue
        base_file_meta = data.get("orig_meta") or data.get("meta") or {}
        merged = merge_library_metadata(base_file_meta, lib_meta, policy="library_priority")
        before = snapshot_book_state(data)
        after = BookStateSnapshot(
            meta=copy_meta_dict(merged),
            meta_source="library" if merged != base_file_meta else "file",
            cover_bytes=before.cover_bytes,
            cover_mime=before.cover_mime,
            cover_modified=before.cover_modified,
            cleaned_xml_path=before.cleaned_xml_path,
            content_modified=before.content_modified,
            clean_summary=before.clean_summary,
            overrides=normalize_book_overrides(before.overrides),
        )
        if before != after:
            changes.append(BookChange(item_id=item_id, before=before, after=after))
    return changes


def split_reload_meta_targets(
    files_data: Mapping[str, Mapping[str, Any]],
    item_ids: Sequence[str],
) -> tuple[list[BookChange], list[tuple[str, dict[str, Any]]]]:
    """Разделяет книги на мгновенное восстановление из ``orig_meta`` и фоновое чтение XML.

    Возвращает ``(immediate_changes, bg_snapshots)``, где ``bg_snapshots`` — список пар
    ``(item_id, snap_dict)`` для чтения в фоновом воркере без блокировки UI-потока.
    """
    immediate_changes: list[BookChange] = []
    bg_targets: list[tuple[str, dict[str, Any]]] = []
    for item_id in item_ids:
        data = files_data.get(item_id)
        if data is None:
            continue
        file_meta = data.get("orig_meta")
        if isinstance(file_meta, dict) and file_meta:
            before = snapshot_book_state(data)
            after = BookStateSnapshot(
                meta=copy_meta_dict(file_meta),
                meta_source="file",
                cover_bytes=before.cover_bytes,
                cover_mime=before.cover_mime,
                cover_modified=before.cover_modified,
                cleaned_xml_path=before.cleaned_xml_path,
                content_modified=before.content_modified,
                clean_summary=before.clean_summary,
                overrides=normalize_book_overrides(before.overrides),
            )
            if before != after:
                immediate_changes.append(BookChange(item_id=item_id, before=before, after=after))
        else:
            bg_targets.append((item_id, snapshot_book_for_bg_task(data, item_id=item_id).to_dict()))
    return immediate_changes, bg_targets


def read_missing_file_metadata_batch(
    targets: Sequence[tuple[str, Mapping[str, Any]]],
) -> list[tuple[str, dict[str, Any]]]:
    """Читает метаданные из исходных файлов для книг без кэшированного ``orig_meta`` (для фона)."""
    parsed: list[tuple[str, dict[str, Any]]] = []
    for item_id, snap in targets:
        try:
            xml_bytes = get_book_xml(dict(snap))
            file_meta = parse_metadata(xml_bytes) if xml_bytes else None
        except Exception as exc:
            logger.warning(
                "Не удалось прочитать метаданные из файла (%s): %s",
                snap.get("display_name") or snap.get("path"),
                exc,
            )
            file_meta = None
        if isinstance(file_meta, dict) and file_meta:
            parsed.append((item_id, copy_meta_dict(file_meta)))
    return parsed


def build_reload_meta_changes_from_parsed(
    files_data: Mapping[str, Mapping[str, Any]],
    parsed_pairs: Sequence[tuple[str, Mapping[str, Any]]],
) -> list[BookChange]:
    """Собирает ``BookChange`` на основе метаданных, прочитанных из файлов в фоновом потоке."""
    changes: list[BookChange] = []
    for item_id, file_meta in parsed_pairs:
        data = files_data.get(item_id)
        if data is None or not isinstance(file_meta, Mapping) or not file_meta:
            continue
        before = snapshot_book_state(data)
        after = BookStateSnapshot(
            meta=copy_meta_dict(dict(file_meta)),
            meta_source="file",
            cover_bytes=before.cover_bytes,
            cover_mime=before.cover_mime,
            cover_modified=before.cover_modified,
            cleaned_xml_path=before.cleaned_xml_path,
            content_modified=before.content_modified,
            clean_summary=before.clean_summary,
            overrides=normalize_book_overrides(before.overrides),
        )
        if before != after:
            changes.append(BookChange(item_id=item_id, before=before, after=after))
    return changes


def build_omnibus_default_path(
    items: Sequence[Mapping[str, Any]],
    omnibus_suffix: str,
    *,
    ext: str = ".fb2",
) -> str:
    """Формирует путь по умолчанию для сохранения объединённого тома (FB2 или CBZ Омнибуса)."""
    first = items[0]
    first_meta = first.get("meta") or {}
    base_dir = os.path.dirname(os.path.abspath(str(first.get("path") or "")))
    default_stem = str(first_meta.get("series") or first_meta.get("title") or "omnibus").strip()
    safe_stem = "".join(ch for ch in default_stem if ch not in '<>:"/\\|?*').strip() or "omnibus"
    clean_ext = ext if str(ext).startswith(".") else f".{ext}"
    return os.path.join(base_dir, f"{safe_stem} ({omnibus_suffix}){clean_ext}")


def build_reset_clean_change(
    item_id: str,
    live_data: Mapping[str, Any],
) -> BookChange | None:
    """Формирует Undo-изменение для сброса временной очистки контента книги в очереди."""
    before = snapshot_book_state(live_data)
    after = BookStateSnapshot(
        meta=copy_meta_dict(before.meta),
        meta_source=before.meta_source,
        cover_bytes=before.cover_bytes,
        cover_mime=before.cover_mime,
        cover_modified=before.cover_modified,
        cleaned_xml_path="",
        content_modified=False,
        clean_summary=None,
        overrides=normalize_book_overrides(before.overrides),
    )
    return BookChange(item_id=item_id, before=before, after=after) if before != after else None


def run_inspector_clean_pipeline(
    snap: Mapping[str, Any],
    request: InspectorCleanRequest,
    *,
    rules_paths: CleanerRulesPaths,
    lang: str = "ru",
) -> dict[str, Any]:
    """Выполняет фоновый пайплайн чистки/типографики одной книги из Инспектора."""
    snap_dict = dict(snap)
    orig_xml_bytes = get_book_xml(snap_dict)
    base_xml_bytes = request.edited_xml_bytes if request.edited_xml_bytes else orig_xml_bytes
    if not base_xml_bytes:
        raise RuntimeError("Не удалось прочитать исходный FB2")
    old_size_bytes = len(orig_xml_bytes or base_xml_bytes)

    if request.selected_match_ids:
        rules = load_cleaner_rules(
            bundled_path=rules_paths.bundled_path,
            user_rules_path=rules_paths.user_path,
        )
        cleaned_bytes, stats = apply_spam_cleanup(
            base_xml_bytes,
            list(request.selected_match_ids),
            rules=rules,
            matches=list(request.spam_matches) if request.spam_matches else None,
            remove_orphan_binaries=request.remove_orphan_binaries,
            lang=lang,
        )
        stats["old_size"] = old_size_bytes
    else:
        cleaned_bytes = base_xml_bytes
        stats = {
            "removed_sections": 0,
            "removed_paragraphs": 0,
            "removed_annotation_paragraphs": 0,
            "removed_orphan_binaries": 0,
            "total_removed": 0,
            "old_size": old_size_bytes,
            "new_size": len(cleaned_bytes),
        }

    typo_opts = request.typography_options
    if typo_opts is not None and typo_opts.any_enabled():
        typo_res = apply_fb2_typography(cleaned_bytes, options=typo_opts, max_samples=0)
        cleaned_bytes = typo_res.xml_bytes
        stats["new_size"] = len(cleaned_bytes)
        stats["typography"] = typo_res.to_stats_dict()

    if request.action == CleanTargetAction.APPLY_QUEUE:
        ovl_path = write_session_cleaned_fb2(
            cleaned_bytes,
            item_id=request.item_id,
            revision=request.revision,
        )
        return {
            "action": CleanTargetAction.APPLY_QUEUE.value,
            "overlay_path": ovl_path,
            "stats": stats,
            "rev": request.revision,
        }
    if request.action == CleanTargetAction.SAVE_SOURCE:
        updates = save_cleaned_xml_to_source(snap_dict, cleaned_bytes, mutate=False)
        return {
            "action": CleanTargetAction.SAVE_SOURCE.value,
            "updates": updates,
            "stats": stats,
        }
    saved_path = export_cleaned_fb2(cleaned_bytes, request.export_dest)
    return {
        "action": CleanTargetAction.EXPORT_FB2.value,
        "export_path": saved_path,
        "stats": stats,
    }


def build_inspector_queue_clean_change(
    item_id: str,
    live_data: Mapping[str, Any],
    *,
    overlay_path: str,
    stats: Mapping[str, Any] | None,
) -> BookChange:
    """Формирует ``BookChange`` для применения очищенного оверлея к книге в очереди."""
    prev_summary = CleanSummary.from_mapping(live_data.get("clean_summary")) or CleanSummary()
    merged_summary = prev_summary.merged_with(stats)
    before = snapshot_book_state(live_data)
    after = BookStateSnapshot(
        meta=copy_meta_dict(before.meta),
        meta_source=before.meta_source,
        cover_bytes=before.cover_bytes,
        cover_mime=before.cover_mime,
        cover_modified=before.cover_modified,
        cleaned_xml_path=overlay_path,
        content_modified=True,
        clean_summary=merged_summary,
        overrides=normalize_book_overrides(before.overrides),
    )
    return BookChange(item_id=item_id, before=before, after=after)


def apply_batch_clean_payload(
    files_data: MutableMapping[str, dict[str, Any]],
    res: Mapping[str, Any],
) -> BatchCleanApplySummary:
    """Разбирает результат пакетного Чистильщика, формирует Undo-изменения и обновляет source-книги."""
    cleaned_items = list(res.get("cleaned_items") or [])
    skipped_clean = int(res.get("skipped_clean", 0) or 0)
    raw_errors = list(res.get("errors") or [])
    errors = tuple((str(name), str(msg)) for name, msg in raw_errors)
    total_removed = int(res.get("total_removed", 0) or 0)
    total_orphans = int(res.get("total_orphans", 0) or 0)
    save_to_source = bool(res.get("save_to_source", False))

    queue_changes: list[BookChange] = []
    queue_revisions: list[tuple[str, int]] = []
    source_updated_ids: list[str] = []

    for entry in cleaned_items:
        iid = entry.get("item_id")
        if iid is None:
            continue
        live_data = files_data.get(iid)
        if live_data is None:
            continue
        stats = entry.get("stats") or {}
        action = entry.get("action")
        if action == CleanTargetAction.APPLY_QUEUE.value:
            rev = int(entry.get("rev", 1) or 1)
            live_data["_clean_rev"] = rev
            queue_revisions.append((iid, rev))
            queue_changes.append(
                build_inspector_queue_clean_change(
                    iid,
                    live_data,
                    overlay_path=str(entry.get("overlay_path") or ""),
                    stats=stats,
                )
            )
        elif action == CleanTargetAction.SAVE_SOURCE.value:
            updated = apply_bg_book_updates(files_data, iid, entry.get("updates"))
            if updated is not None:
                updated["converted_outputs"] = []
                source_updated_ids.append(iid)

    return BatchCleanApplySummary(
        queue_changes=tuple(queue_changes),
        queue_revisions=tuple(queue_revisions),
        source_updated_ids=tuple(source_updated_ids),
        skipped_clean=skipped_clean,
        errors=errors,
        total_removed=total_removed,
        total_orphans=total_orphans,
        save_to_source=save_to_source,
    )


def has_book_overrides(data: Mapping[str, Any] | None) -> bool:
    """Возвращает True, если у книги задано хотя бы одно переопределение."""
    if not isinstance(data, Mapping):
        return False
    ovr = normalize_book_overrides(data.get("overrides"))
    return any(v is not None for v in ovr.values())


def format_author_display(meta: Mapping[str, Any] | None) -> str:
    """Форматирует имя автора для поля Инспектора («Имя Отчество Фамилия» или «Имя Фамилия»)."""
    if not isinstance(meta, Mapping):
        return ""
    parts = [
        str(meta.get("first") or "").strip(),
        str(meta.get("mid") or "").strip(),
        str(meta.get("last") or "").strip(),
    ]
    return " ".join(p for p in parts if p)


def parse_author_display(text: str) -> tuple[str, str, str]:
    """Разбирает строку автора из Инспектора в кортеж ``(first, mid, last)``."""
    raw = str(text or "").strip()
    if not raw:
        return ("", "", "")
    if "," in raw:
        last_part, rest_part = raw.split(",", 1)
        last = last_part.strip()
        rest_tokens = [t for t in rest_part.strip().split() if t]
        first = rest_tokens[0] if rest_tokens else ""
        mid = " ".join(rest_tokens[1:]) if len(rest_tokens) > 1 else ""
        return (first, mid, last)
    tokens = [t for t in raw.split() if t]
    if len(tokens) == 1:
        return ("", "", tokens[0])
    if len(tokens) == 2:
        return (tokens[0], "", tokens[1])
    return (tokens[0], tokens[1], " ".join(tokens[2:]))


def build_book_overrides_changes(
    files_data: Mapping[str, Mapping[str, Any]],
    item_ids: Sequence[str],
    override_updates: Mapping[str, str | None],
) -> list[BookChange]:
    """Формирует список Undo-изменений для обновления пер-книжных переопределений."""
    valid_updates = {k: override_updates[k] for k in BOOK_OVERRIDE_KEYS if k in override_updates}
    if not valid_updates:
        return []
    changes: list[BookChange] = []
    for item_id in item_ids:
        data = files_data.get(item_id)
        if data is None:
            continue
        before = snapshot_book_state(data)
        merged = dict(before.overrides)
        merged.update(valid_updates)
        normalized = normalize_book_overrides(merged)
        after = BookStateSnapshot(
            meta=copy_meta_dict(before.meta),
            meta_source=before.meta_source,
            cover_bytes=before.cover_bytes,
            cover_mime=before.cover_mime,
            cover_modified=before.cover_modified,
            cleaned_xml_path=before.cleaned_xml_path,
            content_modified=before.content_modified,
            clean_summary=before.clean_summary,
            overrides=normalized,
        )
        if before != after:
            changes.append(BookChange(item_id=item_id, before=before, after=after))
    return changes


_PRESET_VISUAL_STYLE_KEYS = (
    "css_ui_state",
    "dropcaps_enable",
    "vignettes_enabled",
    "vignettes_pack",
    "vignettes_slots",
)


def resolve_effective_item_profile(
    item: Mapping[str, Any],
    app_settings: Mapping[str, Any],
    *,
    presets_dir: str = "",
    bundled_presets_dir: str = "",
) -> tuple[str, str, str]:
    """Вычисляет эффективный кортеж ``(device_profile, output_format, style_preset)`` для книги."""
    ovr = normalize_book_overrides(item.get("overrides"))
    base_profile = str(app_settings.get("device_profile", "custom") or "custom").strip().lower()
    base_format = str(app_settings.get("output_format", DEFAULT_OUTPUT_FORMAT) or DEFAULT_OUTPUT_FORMAT).strip().lower()

    preset_profile = ""
    preset_format = ""
    eff_preset = ovr["style_preset"] or ""
    if eff_preset and (presets_dir or bundled_presets_dir):
        payload = find_preset_payload_by_name(presets_dir, eff_preset, bundled_presets_dir=bundled_presets_dir)
        if isinstance(payload, dict):
            pset = payload.get("settings") or {}
            preset_profile = str(pset.get("device_profile") or "").strip().lower()
            preset_format = str(pset.get("output_format") or "").strip().lower()

    eff_profile = ovr["device_profile"] or preset_profile or base_profile
    if ovr["output_format"]:
        eff_format = ovr["output_format"]
    elif ovr["device_profile"] and ovr["device_profile"] in DEVICE_PROFILES:
        eff_format = str(DEVICE_PROFILES[ovr["device_profile"]].get("output_format") or base_format).strip().lower()
    elif preset_format:
        eff_format = preset_format
    elif preset_profile and preset_profile in DEVICE_PROFILES:
        eff_format = str(DEVICE_PROFILES[preset_profile].get("output_format") or base_format).strip().lower()
    else:
        eff_format = base_format
    return (eff_profile, eff_format, eff_preset)


def group_items_by_effective_overrides(
    items: Sequence[Mapping[str, Any]],
    app_settings: Mapping[str, Any],
    *,
    presets_dir: str = "",
    bundled_presets_dir: str = "",
) -> list[dict[str, Any]]:
    """Группирует книги по эффективным ``(device_profile, output_format, style_preset)`` с сохранением порядка."""
    groups: dict[tuple[str, str, str, bool, str, str], dict[str, Any]] = {}
    for item in items:
        ovr = normalize_book_overrides(item.get("overrides"))
        eff_profile, eff_format, eff_preset = resolve_effective_item_profile(
            item,
            app_settings,
            presets_dir=presets_dir,
            bundled_presets_dir=bundled_presets_dir,
        )
        item_has_ovr = has_book_overrides(item)
        key = (
            eff_profile,
            eff_format,
            eff_preset,
            item_has_ovr,
            ovr["device_profile"] or "",
            ovr["output_format"] or "",
        )
        grp = groups.get(key)
        if grp is None:
            grp = {
                "key": (eff_profile, eff_format, eff_preset),
                "device_profile": eff_profile,
                "output_format": eff_format,
                "style_preset": eff_preset,
                "override_device_profile": ovr["device_profile"],
                "override_output_format": ovr["output_format"],
                "override_style_preset": ovr["style_preset"],
                "has_overrides": item_has_ovr,
                "items": [],
            }
            groups[key] = grp
        grp["items"].append(item)
    return list(groups.values())


_CSS_COLOR_ADAPT_KEYS = (
    "h1_cl",
    "auth_cl",
    "h2_cl",
    "h3_cl",
    "h4_cl",
    "h5_cl",
    "drop_color",
    "anno_color",
    "epi_color",
    "poem_color",
    "note_color",
    "note_bg",
    "note_border",
    "img_cap_cl",
)


def _is_monochrome_settings(settings: Mapping[str, Any]) -> bool:
    """Возвращает True, если экран в settings является монохромным."""
    profile_id = str(settings.get("image_color_profile", "none") or "none").strip()
    grayscale = str(settings.get("grayscale", "none") or "none").strip().lower() == "luma"
    custom_prof = settings.get("image_color_profile_custom")
    pal = get_display_color_palette(profile_id, grayscale=grayscale, custom_profile=custom_prof)
    return str(pal.get("mode") or "") == "grayscale"


def _adapt_css_state_for_screen(css_state: Mapping[str, Any] | None, *, monochrome: bool) -> dict[str, Any]:
    """Адаптирует цветовые ключи css_ui_state под монохромный или цветной экран при отсутствии пресета."""
    adapted = dict(DEFAULT_CSS_UI_STATE)
    if isinstance(css_state, Mapping):
        adapted.update(css_state)
    palette_src = MONOCHROME_CSS_UI_STATE if monochrome else DEFAULT_CSS_UI_STATE
    for key in _CSS_COLOR_ADAPT_KEYS:
        adapted[key] = palette_src[key]
    return adapted


def build_override_app_settings(
    base_settings: Mapping[str, Any],
    *,
    device_profile: str | None = None,
    output_format: str | None = None,
    style_preset: str | None = None,
    presets_dir: str = "",
    bundled_presets_dir: str = "",
    fonts_dir: str = "",
) -> tuple[dict[str, Any], str | None]:
    """Строит временную копию ``app_settings`` и CSS для книги/группы с переопределениями без мутации ``base_settings``.

    Порядок приоритета: ``base_settings`` → ``style_preset`` → явный ``device_profile`` → явный ``output_format``.
    Если переопределён только ``device_profile`` (без ``style_preset``) и профиль отличается от базового,
    подтягиваются визуальный стиль и CSS из эталонного пресета этого устройства; при отсутствии пресета
    цвета ``css_ui_state`` адаптируются под монохромный/цветной экран целевого устройства и генерируется CSS.
    """
    eff_settings: dict[str, Any] = copy.deepcopy(dict(base_settings))
    override_css: str | None = None
    base_profile = str(base_settings.get("device_profile", "custom") or "custom").strip().lower()

    clean_preset = str(style_preset or "").strip()
    if clean_preset and (presets_dir or bundled_presets_dir):
        payload = find_preset_payload_by_name(
            presets_dir,
            clean_preset,
            bundled_presets_dir=bundled_presets_dir,
        )
        if isinstance(payload, dict):
            apply_preset_to_settings(eff_settings, payload)
            css_text = str(payload.get("css_content") or "")
            if css_text.strip():
                override_css = css_text

    clean_profile = str(device_profile or "").strip().lower()
    if clean_profile:
        dev_payload = None
        if not clean_preset and clean_profile != base_profile and (presets_dir or bundled_presets_dir):
            dev_payload = find_preset_for_device_profile(
                presets_dir,
                clean_profile,
                bundled_presets_dir=bundled_presets_dir,
            )
            if isinstance(dev_payload, dict):
                dev_settings = dev_payload.get("settings") or {}
                for style_key in _PRESET_VISUAL_STYLE_KEYS:
                    if style_key in dev_settings:
                        eff_settings[style_key] = copy.deepcopy(dev_settings[style_key])
                dev_css = str(dev_payload.get("css_content") or "")
                if dev_css.strip():
                    override_css = dev_css
        if clean_profile != str(eff_settings.get("device_profile", "custom") or "custom").strip().lower():
            apply_device_profile_to_settings(eff_settings, clean_profile)
        if not clean_preset and clean_profile != base_profile and not isinstance(dev_payload, dict):
            base_mono = _is_monochrome_settings(base_settings)
            target_mono = _is_monochrome_settings(eff_settings)
            if target_mono != base_mono:
                adapted_css_state = _adapt_css_state_for_screen(
                    eff_settings.get("css_ui_state"),
                    monochrome=target_mono,
                )
                eff_settings["css_ui_state"] = adapted_css_state
                override_css = generate_css_content(adapted_css_state, fonts_dir)

    clean_format = str(output_format or "").strip().lower()
    if clean_format:
        eff_settings["output_format"] = clean_format

    return eff_settings, override_css


def format_file_size_human(size_bytes: int | None, lang: str = "ru") -> str:
    """Форматирует размер файла в человекочитаемом виде (КБ/МБ или KB/MB)."""
    if size_bytes is None:
        return ""
    try:
        n = int(size_bytes)
    except (TypeError, ValueError):
        return ""
    if n <= 0:
        return ""
    is_ru = str(lang or "ru").strip().lower().startswith("ru")
    if n < 1024:
        return f"{n} Б" if is_ru else f"{n} B"
    kb = n / 1024.0
    if kb < 1024.0:
        val = int(round(kb))
        return f"{val} КБ" if is_ru else f"{val} KB"
    mb = kb / 1024.0
    if mb < 100.0:
        return f"{mb:.1f} МБ" if is_ru else f"{mb:.1f} MB"
    return f"{int(round(mb))} МБ" if is_ru else f"{int(round(mb))} MB"


def format_group_book_count(count: int, lang: str = "ru") -> str:
    """Возвращает склоняемую подпись количества книг для заголовка группы (например, «3 книги» / «3 books»)."""
    n = max(0, int(count or 0))
    is_ru = str(lang or "ru").strip().lower().startswith("ru")
    if not is_ru:
        word = "book" if n == 1 else "books"
        return f"{n} {word}"
    mod10 = n % 10
    mod100 = n % 100
    if mod10 == 1 and mod100 != 11:
        word = "книга"
    elif 2 <= mod10 <= 4 and not (12 <= mod100 <= 14):
        word = "книги"
    else:
        word = "книг"
    return f"{n} {word}"


def build_converter_queue_groups(
    ordered_items: Sequence[tuple[str, Mapping[str, Any]]],
    app_settings: Mapping[str, Any],
    *,
    presets_dir: str = "",
    bundled_presets_dir: str = "",
) -> list[dict[str, Any]]:
    """Группирует видимые книги очереди по эффективным ``(device_profile, output_format, style_preset)``.

    Сохраняет порядок первого появления каждой группы и порядок книг внутри группы.
    """
    groups: dict[tuple[str, str, str], dict[str, Any]] = {}
    for item_id, item_data in ordered_items:
        eff_profile, eff_format, eff_preset = resolve_effective_item_profile(
            item_data,
            app_settings,
            presets_dir=presets_dir,
            bundled_presets_dir=bundled_presets_dir,
        )
        key = (eff_profile, eff_format, eff_preset)
        grp = groups.get(key)
        if grp is None:
            grp = {
                "key": key,
                "device_profile": eff_profile,
                "output_format": eff_format,
                "style_preset": eff_preset,
                "item_ids": [],
                "items": [],
                "count": 0,
            }
            groups[key] = grp
        grp["item_ids"].append(item_id)
        grp["items"].append((item_id, item_data))
        grp["count"] += 1
    return list(groups.values())
