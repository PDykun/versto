"""Чистый Qt-free фасад Watch Folder: правила, обогащение, состояние и точки подмены конвертации."""

from core.device_sync import DEVICE_SYNC_EXEC_LOCK as DEVICE_SYNC_EXEC_LOCK
from core.fb2_processor import convert_book_file as convert_book_file
from core.metadata_lookup import (
    fetch_candidate_covers,
    search_book_metadata,
)
from core.watch_enrich import (
    _TITLE_NOISE_RE as _TITLE_NOISE_RE,
)
from core.watch_enrich import (
    WATCH_ENRICH_CONFIDENCE_PRESETS as WATCH_ENRICH_CONFIDENCE_PRESETS,
)
from core.watch_enrich import (
    WATCH_ENRICH_MODES as WATCH_ENRICH_MODES,
)
from core.watch_enrich import (
    _merge_empty_meta_fields as _merge_empty_meta_fields,
)
from core.watch_enrich import (
    _needs_enrichment as _needs_enrichment,
)
from core.watch_enrich import (
    _norm_match_text as _norm_match_text,
)
from core.watch_enrich import (
    match_best_enrich_candidate as match_best_enrich_candidate,
)
from core.watch_enrich import (
    prepare_watch_book_item as _prepare_watch_book_item,
)
from core.watch_rules import (  # noqa: F401
    MAX_WATCHED_SUBDIRS,
    PRESET_CURRENT_TOKEN,
    WATCH_CLEAN_MODES,
    WATCH_DELIVERY_MODES,
    WATCH_IGNORED_TEMP_EXTS,
    WATCH_INTERNAL_SUBDIRS,
    WATCH_POST_ACTIONS,
    WATCH_RETRY_BASE_SEC,
    WATCH_RETRY_MAX_SEC,
    WATCH_STATE_FILENAME,
    WATCH_SUPPORTED_EXTS,
    WatchStateStore,
    _extract_title_style_params,
    _is_strict_subpath,
    _unique_dest_path,
    apply_post_action,
    build_isolated_conversion_env,
    is_file_readable_and_ready,
    is_ignored_watch_path,
    is_supported_watch_book,
    normalize_watch_rule,
    normalize_watch_rules,
    register_trash_file_provider,
)


def prepare_watch_book_item(
    item_data,
    xml_bytes,
    rule,
    base_app_settings=None,
    *,
    fonts_dir=None,
    base_dir=None,
    enrich_cache=None,
    cancel_event=None,
):
    """Фасад предконвертационной подготовки книги с сохранением точек подмены в core.watch_folder."""
    return _prepare_watch_book_item(
        item_data,
        xml_bytes,
        rule,
        base_app_settings=base_app_settings,
        fonts_dir=fonts_dir,
        base_dir=base_dir,
        enrich_cache=enrich_cache,
        cancel_event=cancel_event,
        normalize_rule_fn=normalize_watch_rule,
        search_metadata_fn=search_book_metadata,
        fetch_covers_fn=fetch_candidate_covers,
    )
