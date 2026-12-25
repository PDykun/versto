"""Общие хелперы категорий, фильтрации и условной видимости страницы настроек."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from PyQt6.QtWidgets import QWidget

from core.config import DEFAULT_OUTPUT_FORMAT, is_basic_ui_mode
from core.i18n import tr
from core.metadata_lookup import get_default_enabled_providers
from ui.theme import add_setting_row

if TYPE_CHECKING:
    from ui.pages.refs import SettingsPageRefs

SETTINGS_CATEGORIES = (
    ("general", "settings.cat_general"),
    ("format", "settings.cat_format"),
    ("text", "settings.cat_text"),
    ("images", "settings.cat_images"),
    ("delivery", "settings.cat_delivery"),
    ("clipper", "settings.cat_clipper"),
    ("automation", "settings.cat_automation"),
    ("library", "settings.cat_library"),
    ("ai", "settings.cat_ai"),
)

STUDIO_ONLY_SETTINGS_CATEGORIES = frozenset({"text", "images", "automation", "ai"})


@dataclass(slots=True)
class SettingsBuildRegistry:
    """Реестр карточек, строк и условных подвиджетов, собираемый при построении страницы настроек."""

    cards: list[dict[str, Any]] = field(default_factory=list)
    rows: list[dict[str, Any]] = field(default_factory=list)
    sub_conditions: list[tuple[QWidget, Callable[[], bool]]] = field(default_factory=list)


def _get_settings_refs(win: Any, refs: SettingsPageRefs | None = None) -> SettingsPageRefs | None:
    if refs is not None:
        return refs
    views = getattr(win, "views", None)
    return getattr(views, "settings", None) if views is not None else None


def _is_true(win: Any, key: str, default: str = "false") -> bool:
    return str(win.app_settings.get(key, default)).strip().lower() == "true"


def _cur_format(win: Any) -> str:
    return str(win.app_settings.get("output_format", DEFAULT_OUTPUT_FORMAT)).strip().lower()


def _active_metadata_providers(win: Any) -> set[str]:
    raw = win.app_settings.get("metadata_providers")
    if raw is None:
        return set(get_default_enabled_providers(win.app_settings.get("language")))
    return set(raw)


def _register_card(
    registry: SettingsBuildRegistry,
    card: QWidget,
    category: str,
    title_text: str,
    *,
    studio_only: bool = False,
) -> None:
    registry.cards.append({
        "card": card,
        "category": category,
        "title": str(title_text or "").lower(),
        "studio_only": bool(studio_only),
    })


def _register_row(
    registry: SettingsBuildRegistry,
    card: QWidget,
    category: str,
    parent_layout: Any,
    title: str,
    subtitle: str,
    right_widget: QWidget,
    *,
    cond: Callable[[], bool] | None = None,
    extra_widgets: list[tuple[QWidget, Callable[[], bool]]] | None = None,
    stacked: bool = False,
) -> QWidget:
    row_widget: QWidget = add_setting_row(parent_layout, title, subtitle, right_widget, stacked=stacked)
    registry.rows.append({
        "widget": row_widget,
        "card": card,
        "category": category,
        "search_text": f"{title} {subtitle}".lower(),
        "cond": cond,
        "extra_widgets": list(extra_widgets or ()),
    })
    return row_widget


def _register_sub_cond(
    registry: SettingsBuildRegistry,
    widget: QWidget,
    cond: Callable[[], bool],
) -> None:
    registry.sub_conditions.append((widget, cond))


def _update_sidebar_buttons(
    win: Any,
    *,
    active_cat: str,
    searching: bool,
    cat_matches: dict[str, int] | None = None,
    hidden_cats: frozenset[str] | None = None,
    refs: SettingsPageRefs | None = None,
) -> None:
    srefs = _get_settings_refs(win, refs)
    buttons = srefs.settings_cat_buttons if srefs is not None else {}
    matches = cat_matches or {}
    hidden = hidden_cats or frozenset()
    for cat_key, btn in buttons.items():
        btn.setVisible(cat_key not in hidden)
        is_active = (not searching) and (cat_key == active_cat)
        btn.setProperty("active", is_active)
        btn.setObjectName("NavPillActive" if is_active else "NavPill")
        if hasattr(btn, "set_badge_count"):
            btn.set_badge_count(matches.get(cat_key, 0) if searching else 0)
        style = btn.style()
        if style is not None:
            style.unpolish(btn)
            style.polish(btn)
        btn.update()
    if hasattr(win, "_refresh_halos") and getattr(win, "_halos_active", False):
        win._refresh_halos()


def apply_settings_filter_and_visibility(
    win: Any,
    *,
    reset_scroll: bool = False,
    refs: SettingsPageRefs | None = None,
) -> None:
    """Применяет активную категорию, живой поиск и контекстную видимость параметров."""
    srefs = _get_settings_refs(win, refs)
    if srefs is None:
        return

    basic_mode = is_basic_ui_mode(getattr(win, "app_settings", None))
    hidden_cats = STUDIO_ONLY_SETTINGS_CATEGORIES if basic_mode else frozenset()

    search_edit = srefs.settings_search_edit
    query = search_edit.text().strip().lower() if search_edit is not None else ""
    tokens = query.split() if query else []
    active_cat = getattr(win, "_settings_active_category", None) or srefs.active_category or "general"
    valid_cats = {k for k, _ in SETTINGS_CATEGORIES}
    if active_cat not in valid_cats or active_cat in hidden_cats:
        active_cat = "general"
    srefs.active_category = active_cat

    for sub_w, cond_fn in srefs.settings_sub_conditions:
        try:
            sub_w.setVisible(bool(cond_fn()))
        except RuntimeError:
            pass

    card_titles = {id(c["card"]): c["title"] for c in srefs.settings_cards}
    studio_only_cards = (
        {id(c["card"]) for c in srefs.settings_cards if c.get("studio_only")} if basic_mode else set()
    )
    card_has_visible = {id(c["card"]): False for c in srefs.settings_cards}
    cat_matches = {k: 0 for k, _ in SETTINGS_CATEGORIES}
    hidden_match_found = False

    for entry in srefs.settings_rows:
        card_id = id(entry["card"])
        hidden_in_basic = basic_mode and (entry["category"] in hidden_cats or card_id in studio_only_cards)
        if tokens:
            haystack = f"{entry['search_text']} {card_titles.get(card_id, '')}"
            matched = all(tok in haystack for tok in tokens)
            if matched and hidden_in_basic:
                hidden_match_found = True
                row_vis = False
            else:
                row_vis = matched
        else:
            in_cat = entry["category"] == active_cat
            cond_ok = True if entry["cond"] is None else bool(entry["cond"]())
            row_vis = (not hidden_in_basic) and in_cat and cond_ok

        try:
            entry["widget"].setVisible(row_vis)
            for ew, ew_cond in entry["extra_widgets"]:
                ew.setVisible(row_vis and bool(ew_cond()))
        except RuntimeError:
            continue

        if row_vis:
            card_has_visible[card_id] = True
            if tokens:
                cat_matches[entry["category"]] = cat_matches.get(entry["category"], 0) + 1

    any_card_visible = False
    for c_entry in srefs.settings_cards:
        vis = card_has_visible.get(id(c_entry["card"]), False)
        try:
            c_entry["card"].setVisible(vis)
        except RuntimeError:
            continue
        if vis:
            any_card_visible = True

    empty_lbl = srefs.lbl_settings_search_empty
    if empty_lbl is not None:
        try:
            show_empty = bool(tokens) and not any_card_visible
            if show_empty:
                empty_lbl.setText(
                    tr("settings.search_hidden_in_basic") if hidden_match_found else tr("settings.search_empty")
                )
            empty_lbl.setVisible(show_empty)
        except RuntimeError:
            pass

    _update_sidebar_buttons(
        win,
        active_cat=active_cat,
        searching=bool(tokens),
        cat_matches=cat_matches,
        hidden_cats=hidden_cats,
        refs=srefs,
    )

    btn_studio = srefs.btn_settings_switch_studio
    if btn_studio is not None:
        try:
            btn_studio.setVisible(basic_mode)
        except RuntimeError:
            pass

    if reset_scroll:
        scroll = srefs.settings_scroll
        if scroll is not None:
            try:
                vbar = scroll.verticalScrollBar()
                if vbar is not None:
                    vbar.setValue(0)
            except RuntimeError:
                pass
