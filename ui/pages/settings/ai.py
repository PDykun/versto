"""Категория «AI и плагины»: LLM, генерация обложек и озвучка TTS -> M4B."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QIntValidator
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from core.i18n import tr
from ui.pages.settings.common import (
    SettingsBuildRegistry,
    _get_settings_refs,
    _is_true,
    _register_card,
    _register_row,
)
from ui.theme import FormatComboBox, PillSelector, create_section_card

AI_LLM_PROVIDER_OPTIONS: tuple[tuple[str, str], ...] = (
    ("settings.opt_ai_llm_ollama", "ollama"),
    ("settings.opt_ai_llm_openai_compat", "openai_compat"),
    ("settings.opt_ai_llm_openai", "openai"),
    ("settings.opt_ai_llm_openrouter", "openrouter"),
    ("settings.opt_ai_llm_gemini", "gemini"),
)


@dataclass(slots=True)
class _AiRefs:
    ai_enabled_selector: PillSelector
    ai_allow_local_selector: PillSelector
    lbl_ai_cache_stats: QLabel
    btn_ai_clear_cache: QPushButton
    ai_llm_enabled_selector: PillSelector
    lbl_ai_llm_status: QLabel
    ai_llm_provider_combo: FormatComboBox
    ai_llm_url_edit: QLineEdit
    ai_llm_model_edit: QLineEdit
    btn_ai_llm_fetch_models: QPushButton
    btn_ai_llm_pull_model: QPushButton
    ai_llm_num_ctx_selector: PillSelector
    ai_llm_key_edit: QLineEdit
    btn_ai_test_llm: QPushButton
    ai_image_enabled_selector: PillSelector
    lbl_ai_image_status: QLabel
    ai_image_provider_combo: FormatComboBox
    ai_image_url_edit: QLineEdit
    ai_image_model_edit: QLineEdit
    btn_ai_image_fetch_models: QPushButton
    ai_image_timeout_edit: QLineEdit
    ai_image_key_edit: QLineEdit
    btn_ai_test_image: QPushButton
    ai_tts_enabled_selector: PillSelector
    lbl_ai_tts_status: QLabel
    ai_tts_engine_combo: FormatComboBox
    lbl_ai_tts_ollama_note: QLabel
    ai_tts_url_edit: QLineEdit
    ai_tts_voice_edit: QLineEdit
    btn_ai_tts_fetch_voices: QPushButton
    lbl_ai_tts_voice_profile: QLabel
    btn_ai_tts_voice_profiles: QPushButton
    ai_tts_instruct_edit: QLineEdit
    ai_tts_exag_edit: QLineEdit
    ai_tts_cfg_edit: QLineEdit
    ai_tts_model_edit: QLineEdit
    btn_ai_tts_fetch_models: QPushButton
    btn_ai_tts_pull_model: QPushButton
    ai_tts_bitrate_selector: PillSelector
    ai_tts_mode_selector: PillSelector
    ai_tts_norm_ru_selector: PillSelector
    ai_tts_ruaccent_selector: PillSelector
    ai_tts_loudnorm_selector: PillSelector
    ai_tts_resume_selector: PillSelector
    btn_ai_tts_setup: QPushButton
    btn_ai_test_tts: QPushButton


def populate_ai_provider_combos(win: Any, *, refs: Any = None) -> None:
    """Пересобирает выпадающие списки LLM/Image/TTS-провайдеров с учётом ai_allow_local_endpoints."""
    from core.ai import (
        DEFAULT_IMAGE_URLS,
        DEFAULT_LLM_URLS,
        DEFAULT_TTS_MODELS,
        DEFAULT_TTS_URLS,
        LOCAL_LLM_PROVIDERS,
        TTS_ENGINE_SPECS,
    )
    from core.ai.http import allow_local_endpoints
    from core.cover_ai import IMAGE_PROVIDER_SPECS

    srefs = refs if refs is not None else _get_settings_refs(win)
    if srefs is None:
        return

    allow_local = allow_local_endpoints(win.app_settings)

    llm_combo = getattr(srefs, "ai_llm_provider_combo", None)
    if llm_combo is not None:
        cur_llm = str(win.app_settings.get("ai_llm_provider", "ollama") or "ollama").strip().lower()
        llm_combo.blockSignals(True)
        llm_combo.clear()
        for lbl_k, val in AI_LLM_PROVIDER_OPTIONS:
            if not allow_local and val in LOCAL_LLM_PROVIDERS:
                continue
            llm_combo.addItem(tr(lbl_k), val)
        llm_idx = llm_combo.findData(cur_llm)
        if llm_idx < 0 and llm_combo.count() > 0:
            llm_idx = 0
            new_llm = str(llm_combo.itemData(0) or "openai")
            prev_url = str(win.app_settings.get("ai_llm_base_url") or "").strip()
            win.app_settings["ai_llm_provider"] = new_llm
            if not prev_url or prev_url in DEFAULT_LLM_URLS.values():
                win.app_settings["ai_llm_base_url"] = DEFAULT_LLM_URLS.get(new_llm, "")
        if llm_idx >= 0:
            llm_combo.setCurrentIndex(llm_idx)
        llm_combo.blockSignals(False)
        ed_llm = getattr(srefs, "ai_llm_url_edit", None)
        if ed_llm is not None:
            eff_llm = str(win.app_settings.get("ai_llm_provider", "ollama") or "ollama").strip().lower()
            eff_url = str(win.app_settings.get("ai_llm_base_url") or DEFAULT_LLM_URLS.get(eff_llm, ""))
            ed_llm.blockSignals(True)
            ed_llm.setText(eff_url)
            ed_llm.setPlaceholderText(DEFAULT_LLM_URLS.get(eff_llm, "") or "https://...")
            ed_llm.blockSignals(False)

    img_combo = getattr(srefs, "ai_image_provider_combo", None)
    if img_combo is not None:
        cur_img = str(win.app_settings.get("ai_image_provider", "comfyui") or "comfyui").strip().lower()
        img_combo.blockSignals(True)
        img_combo.clear()
        for img_spec in IMAGE_PROVIDER_SPECS.values():
            if not allow_local and img_spec.is_local:
                continue
            img_combo.addItem(tr(img_spec.label_key), img_spec.provider_id)
        img_idx = img_combo.findData(cur_img)
        if img_idx < 0 and img_combo.count() > 0:
            img_idx = 0
            new_img = str(img_combo.itemData(0) or "openai_images")
            prev_url = str(win.app_settings.get("ai_image_base_url") or "").strip()
            win.app_settings["ai_image_provider"] = new_img
            if not prev_url or prev_url in DEFAULT_IMAGE_URLS.values():
                win.app_settings["ai_image_base_url"] = DEFAULT_IMAGE_URLS.get(new_img, "")
        if img_idx >= 0:
            img_combo.setCurrentIndex(img_idx)
        img_combo.blockSignals(False)
        ed_img = getattr(srefs, "ai_image_url_edit", None)
        if ed_img is not None:
            eff_img = str(win.app_settings.get("ai_image_provider", "comfyui") or "comfyui").strip().lower()
            eff_url = str(win.app_settings.get("ai_image_base_url") or DEFAULT_IMAGE_URLS.get(eff_img, ""))
            ed_img.blockSignals(True)
            ed_img.setText(eff_url)
            ed_img.setPlaceholderText(DEFAULT_IMAGE_URLS.get(eff_img, "") or "https://...")
            ed_img.blockSignals(False)

    tts_combo = getattr(srefs, "ai_tts_engine_combo", None)
    if tts_combo is not None:
        cur_tts = str(win.app_settings.get("ai_tts_engine", "kokoro") or "kokoro").strip().lower()
        tts_combo.blockSignals(True)
        tts_combo.clear()
        for tts_spec in TTS_ENGINE_SPECS.values():
            if not allow_local and tts_spec.is_local:
                continue
            tts_combo.addItem(tr(tts_spec.label_key), tts_spec.engine_id)
        tts_idx = tts_combo.findData(cur_tts)
        if tts_idx < 0 and tts_combo.count() > 0:
            tts_idx = 0
            new_tts = str(tts_combo.itemData(0) or "edge_tts")
            win.app_settings["ai_tts_engine"] = new_tts
            new_url = DEFAULT_TTS_URLS.get(new_tts, "")
            prev_url = str(win.app_settings.get("ai_tts_base_url") or "").strip()
            if new_url and (not prev_url or prev_url in DEFAULT_TTS_URLS.values()):
                win.app_settings["ai_tts_base_url"] = new_url
        if tts_idx >= 0:
            tts_combo.setCurrentIndex(tts_idx)
        tts_combo.blockSignals(False)
        eff_tts = str(win.app_settings.get("ai_tts_engine", "kokoro") or "kokoro").strip().lower()
        ed_tts_url = getattr(srefs, "ai_tts_url_edit", None)
        if ed_tts_url is not None:
            ed_tts_url.blockSignals(True)
            ed_tts_url.setText(str(win.app_settings.get("ai_tts_base_url") or DEFAULT_TTS_URLS.get(eff_tts, "")))
            ed_tts_url.setPlaceholderText(DEFAULT_TTS_URLS.get(eff_tts, DEFAULT_TTS_URLS["kokoro"]))
            ed_tts_url.blockSignals(False)
        ed_tts_model = getattr(srefs, "ai_tts_model_edit", None)
        if ed_tts_model is not None:
            ed_tts_model.setPlaceholderText(DEFAULT_TTS_MODELS.get(eff_tts, "") or tr("settings.ph_ai_tts_model"))


def _make_service_toggle_widget(selector: PillSelector, status_label: QLabel) -> QWidget:
    wrap = QWidget()
    lay = QHBoxLayout(wrap)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(10)
    status_label.setObjectName("RowDesc")
    lay.addWidget(status_label)
    lay.addWidget(selector)
    return wrap


@dataclass(slots=True)
class _AiTtsCardRefs:
    ai_tts_enabled_selector: PillSelector
    lbl_ai_tts_status: QLabel
    ai_tts_engine_combo: FormatComboBox
    lbl_ai_tts_ollama_note: QLabel
    ai_tts_url_edit: QLineEdit
    ai_tts_voice_edit: QLineEdit
    btn_ai_tts_fetch_voices: QPushButton
    lbl_ai_tts_voice_profile: QLabel
    btn_ai_tts_voice_profiles: QPushButton
    ai_tts_instruct_edit: QLineEdit
    ai_tts_exag_edit: QLineEdit
    ai_tts_cfg_edit: QLineEdit
    ai_tts_model_edit: QLineEdit
    btn_ai_tts_fetch_models: QPushButton
    btn_ai_tts_pull_model: QPushButton
    ai_tts_bitrate_selector: PillSelector
    ai_tts_mode_selector: PillSelector
    ai_tts_norm_ru_selector: PillSelector
    ai_tts_ruaccent_selector: PillSelector
    ai_tts_loudnorm_selector: PillSelector
    ai_tts_resume_selector: PillSelector
    btn_ai_tts_setup: QPushButton
    btn_ai_test_tts: QPushButton


def _build_ai_general_card(
    win: Any,
    s_layout: QVBoxLayout,
    registry: SettingsBuildRegistry,
    ai_on: Any,
) -> tuple[PillSelector, PillSelector, QLabel, QPushButton]:
    title_gen = tr("settings.sec_ai_general")
    card_gen, l_gen = create_section_card(title_gen)
    _register_card(registry, card_gen, "ai", title_gen)

    ai_enabled_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("ai_enabled", "false")),
        callback=lambda v: win.on_ai_setting_changed("ai_enabled", v),
    )
    _register_row(
        registry, card_gen, "ai", l_gen,
        tr("settings.lbl_ai_enabled"),
        tr("settings.desc_ai_enabled"),
        ai_enabled_selector,
    )

    ai_allow_local_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("ai_allow_local_endpoints", "true")),
        callback=lambda v: win.on_ai_setting_changed("ai_allow_local_endpoints", v),
    )
    _register_row(
        registry, card_gen, "ai", l_gen,
        tr("settings.lbl_ai_allow_local"),
        tr("settings.desc_ai_allow_local"),
        ai_allow_local_selector,
        cond=ai_on,
    )

    cache_widget = QWidget()
    cache_lay = QHBoxLayout(cache_widget)
    cache_lay.setContentsMargins(0, 0, 0, 0)
    cache_lay.setSpacing(8)
    lbl_ai_cache_stats = QLabel(tr("settings.ai_cache_stats", count=0, size="0 B"))
    lbl_ai_cache_stats.setObjectName("RowDesc")
    cache_lay.addWidget(lbl_ai_cache_stats)
    btn_ai_clear_cache = QPushButton(tr("settings.btn_ai_clear_cache"))
    btn_ai_clear_cache.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_ai_clear_cache.clicked.connect(win.clear_ai_cache_clicked)
    cache_lay.addWidget(btn_ai_clear_cache)
    _register_row(
        registry, card_gen, "ai", l_gen,
        tr("settings.lbl_ai_cache"),
        tr("settings.desc_ai_cache"),
        cache_widget,
        cond=ai_on,
    )
    s_layout.addWidget(card_gen)
    return ai_enabled_selector, ai_allow_local_selector, lbl_ai_cache_stats, btn_ai_clear_cache


def _build_ai_llm_card(
    win: Any,
    s_layout: QVBoxLayout,
    registry: SettingsBuildRegistry,
    ai_on: Any,
    llm_on: Any,
    cur_llm_prov: Any,
) -> tuple[
    PillSelector,
    QLabel,
    FormatComboBox,
    QLineEdit,
    QLineEdit,
    QPushButton,
    QPushButton,
    PillSelector,
    QLineEdit,
    QPushButton,
]:
    from core.ai import DEFAULT_LLM_URLS

    title_llm = tr("settings.sec_ai_llm")
    card_llm, l_llm = create_section_card(title_llm)
    _register_card(registry, card_llm, "ai", title_llm)

    ai_llm_enabled_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("ai_llm_enabled", "false")),
        callback=lambda v: win.on_ai_setting_changed("ai_llm_enabled", v),
    )
    lbl_ai_llm_status = QLabel("")
    _register_row(
        registry, card_llm, "ai", l_llm,
        tr("settings.lbl_ai_llm_enabled"),
        tr("settings.desc_ai_llm_enabled"),
        _make_service_toggle_widget(ai_llm_enabled_selector, lbl_ai_llm_status),
        cond=ai_on,
    )

    ai_llm_provider_combo = FormatComboBox()
    ai_llm_provider_combo.setMinimumWidth(240)
    ai_llm_provider_combo.currentIndexChanged.connect(
        lambda idx: win.on_ai_setting_changed("ai_llm_provider", ai_llm_provider_combo.itemData(idx))
        if idx >= 0 and ai_llm_provider_combo.itemData(idx)
        else None
    )
    _register_row(
        registry, card_llm, "ai", l_llm,
        tr("settings.lbl_ai_llm_provider"),
        tr("settings.desc_ai_llm_provider"),
        ai_llm_provider_combo,
        cond=llm_on,
    )

    ai_llm_url_edit = QLineEdit(str(win.app_settings.get("ai_llm_base_url", DEFAULT_LLM_URLS["ollama"])))
    ai_llm_url_edit.setPlaceholderText(DEFAULT_LLM_URLS["ollama"])
    ai_llm_url_edit.setMinimumWidth(260)
    ai_llm_url_edit.textChanged.connect(lambda v: win.on_ai_setting_changed("ai_llm_base_url", v))
    _register_row(
        registry, card_llm, "ai", l_llm,
        tr("settings.lbl_ai_llm_url"),
        tr("settings.desc_ai_llm_url"),
        ai_llm_url_edit,
        cond=llm_on,
    )

    llm_model_widget = QWidget()
    llm_model_lay = QHBoxLayout(llm_model_widget)
    llm_model_lay.setContentsMargins(0, 0, 0, 0)
    llm_model_lay.setSpacing(8)
    ai_llm_model_edit = QLineEdit(str(win.app_settings.get("ai_llm_model", "")))
    ai_llm_model_edit.setPlaceholderText(tr("settings.ph_ai_llm_model"))
    ai_llm_model_edit.setMinimumWidth(190)
    ai_llm_model_edit.textChanged.connect(lambda v: win.on_ai_setting_changed("ai_llm_model", v))
    llm_model_lay.addWidget(ai_llm_model_edit, 1)
    btn_ai_llm_fetch_models = QPushButton(tr("settings.btn_ollama_models"))
    btn_ai_llm_fetch_models.setObjectName("SecondaryButton")
    btn_ai_llm_fetch_models.setProperty("variant", "secondary")
    btn_ai_llm_fetch_models.setToolTip(tr("settings.tip_ollama_models_llm"))
    btn_ai_llm_fetch_models.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_ai_llm_fetch_models.clicked.connect(win.fetch_ai_llm_ollama_models_clicked)
    llm_model_lay.addWidget(btn_ai_llm_fetch_models)
    btn_ai_llm_pull_model = QPushButton(tr("settings.btn_ollama_pull"))
    btn_ai_llm_pull_model.setObjectName("SecondaryButton")
    btn_ai_llm_pull_model.setProperty("variant", "secondary")
    btn_ai_llm_pull_model.setToolTip(tr("settings.tip_ollama_pull_llm"))
    btn_ai_llm_pull_model.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_ai_llm_pull_model.clicked.connect(win.pull_ai_llm_ollama_model_clicked)
    llm_model_lay.addWidget(btn_ai_llm_pull_model)
    _register_row(
        registry, card_llm, "ai", l_llm,
        tr("settings.lbl_ai_llm_model"),
        tr("settings.desc_ai_llm_model"),
        llm_model_widget,
        cond=llm_on,
    )

    ai_llm_num_ctx_selector = PillSelector(
        [
            (tr("settings.opt_auto"), "auto"),
            ("2048", "2048"),
            ("4096", "4096"),
            ("8192", "8192"),
        ],
        default=str(win.app_settings.get("ai_llm_num_ctx", "auto") or "auto"),
        callback=lambda v: win.on_ai_setting_changed("ai_llm_num_ctx", v),
    )
    _register_row(
        registry, card_llm, "ai", l_llm,
        tr("settings.lbl_ai_llm_num_ctx"),
        tr("settings.desc_ai_llm_num_ctx"),
        ai_llm_num_ctx_selector,
        cond=lambda: llm_on() and cur_llm_prov() == "ollama",
    )

    ai_llm_key_edit = QLineEdit(str(win.app_settings.get("ai_llm_api_key", "")))
    ai_llm_key_edit.setPlaceholderText(tr("settings.ph_ai_api_key"))
    ai_llm_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
    ai_llm_key_edit.setMinimumWidth(240)
    ai_llm_key_edit.textChanged.connect(lambda v: win.on_ai_setting_changed("ai_llm_api_key", v))
    _register_row(
        registry, card_llm, "ai", l_llm,
        tr("settings.lbl_ai_llm_key"),
        tr("settings.desc_ai_llm_key"),
        ai_llm_key_edit,
        cond=lambda: llm_on() and cur_llm_prov() != "ollama",
    )

    btn_ai_test_llm = QPushButton(tr("settings.btn_ai_test"))
    btn_ai_test_llm.setObjectName("SecondaryButton")
    btn_ai_test_llm.setProperty("variant", "secondary")
    btn_ai_test_llm.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_ai_test_llm.clicked.connect(win.test_ai_llm_connection_clicked)
    _register_row(
        registry, card_llm, "ai", l_llm,
        tr("settings.lbl_ai_llm_test"),
        tr("settings.desc_ai_llm_test"),
        btn_ai_test_llm,
        cond=llm_on,
    )
    s_layout.addWidget(card_llm)
    return (
        ai_llm_enabled_selector,
        lbl_ai_llm_status,
        ai_llm_provider_combo,
        ai_llm_url_edit,
        ai_llm_model_edit,
        btn_ai_llm_fetch_models,
        btn_ai_llm_pull_model,
        ai_llm_num_ctx_selector,
        ai_llm_key_edit,
        btn_ai_test_llm,
    )


def _build_ai_image_card(
    win: Any,
    s_layout: QVBoxLayout,
    registry: SettingsBuildRegistry,
    ai_on: Any,
    img_on: Any,
    cur_img_prov: Any,
) -> tuple[
    PillSelector,
    QLabel,
    FormatComboBox,
    QLineEdit,
    QLineEdit,
    QPushButton,
    QLineEdit,
    QLineEdit,
    QPushButton,
]:
    from core.ai import DEFAULT_IMAGE_URLS
    from core.cover_ai import get_image_provider_spec

    title_img = tr("settings.sec_ai_image")
    card_img_ai, l_img_ai = create_section_card(title_img)
    _register_card(registry, card_img_ai, "ai", title_img)

    ai_image_enabled_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("ai_image_enabled", "false")),
        callback=lambda v: win.on_ai_setting_changed("ai_image_enabled", v),
    )
    lbl_ai_image_status = QLabel("")
    _register_row(
        registry, card_img_ai, "ai", l_img_ai,
        tr("settings.lbl_ai_image_enabled"),
        tr("settings.desc_ai_image_enabled"),
        _make_service_toggle_widget(ai_image_enabled_selector, lbl_ai_image_status),
        cond=ai_on,
    )

    ai_image_provider_combo = FormatComboBox()
    ai_image_provider_combo.setMinimumWidth(240)
    ai_image_provider_combo.currentIndexChanged.connect(
        lambda idx: win.on_ai_setting_changed("ai_image_provider", ai_image_provider_combo.itemData(idx))
        if idx >= 0 and ai_image_provider_combo.itemData(idx)
        else None
    )
    _register_row(
        registry, card_img_ai, "ai", l_img_ai,
        tr("settings.lbl_ai_image_provider"),
        tr("settings.desc_ai_image_provider"),
        ai_image_provider_combo,
        cond=img_on,
    )

    ai_image_url_edit = QLineEdit(str(win.app_settings.get("ai_image_base_url", DEFAULT_IMAGE_URLS["comfyui"])))
    ai_image_url_edit.setPlaceholderText(DEFAULT_IMAGE_URLS["comfyui"])
    ai_image_url_edit.setMinimumWidth(260)
    ai_image_url_edit.textChanged.connect(lambda v: win.on_ai_setting_changed("ai_image_base_url", v))
    _register_row(
        registry, card_img_ai, "ai", l_img_ai,
        tr("settings.lbl_ai_image_url"),
        tr("settings.desc_ai_image_url"),
        ai_image_url_edit,
        cond=img_on,
    )

    img_model_widget = QWidget()
    img_model_lay = QHBoxLayout(img_model_widget)
    img_model_lay.setContentsMargins(0, 0, 0, 0)
    img_model_lay.setSpacing(8)
    ai_image_model_edit = QLineEdit(str(win.app_settings.get("ai_image_model", "")))
    ai_image_model_edit.setPlaceholderText(tr("settings.ph_ai_image_model"))
    ai_image_model_edit.setMinimumWidth(190)
    ai_image_model_edit.textChanged.connect(lambda v: win.on_ai_setting_changed("ai_image_model", v))
    img_model_lay.addWidget(ai_image_model_edit, 1)
    btn_ai_image_fetch_models = QPushButton(tr("settings.btn_ai_image_models"))
    btn_ai_image_fetch_models.setObjectName("SecondaryButton")
    btn_ai_image_fetch_models.setProperty("variant", "secondary")
    btn_ai_image_fetch_models.setToolTip(tr("settings.tip_ai_image_models"))
    btn_ai_image_fetch_models.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_ai_image_fetch_models.clicked.connect(win.fetch_ai_image_models_clicked)
    img_model_lay.addWidget(btn_ai_image_fetch_models)
    _register_row(
        registry, card_img_ai, "ai", l_img_ai,
        tr("settings.lbl_ai_image_model"),
        tr("settings.desc_ai_image_model"),
        img_model_widget,
        cond=img_on,
    )

    ai_image_timeout_edit = QLineEdit(str(win.app_settings.get("ai_image_timeout_sec", "600")))
    ai_image_timeout_edit.setPlaceholderText("600")
    ai_image_timeout_edit.setValidator(QIntValidator(0, 86400, ai_image_timeout_edit))
    ai_image_timeout_edit.setFixedWidth(96)
    ai_image_timeout_edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
    ai_image_timeout_edit.textChanged.connect(lambda v: win.on_ai_setting_changed("ai_image_timeout_sec", v))
    _register_row(
        registry, card_img_ai, "ai", l_img_ai,
        tr("settings.lbl_ai_image_timeout"),
        tr("settings.desc_ai_image_timeout"),
        ai_image_timeout_edit,
        cond=img_on,
    )

    ai_image_key_edit = QLineEdit(str(win.app_settings.get("ai_image_api_key", "")))
    ai_image_key_edit.setPlaceholderText(tr("settings.ph_ai_api_key"))
    ai_image_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
    ai_image_key_edit.setMinimumWidth(240)
    ai_image_key_edit.textChanged.connect(lambda v: win.on_ai_setting_changed("ai_image_api_key", v))
    _register_row(
        registry, card_img_ai, "ai", l_img_ai,
        tr("settings.lbl_ai_image_key"),
        tr("settings.desc_ai_image_key"),
        ai_image_key_edit,
        cond=lambda: img_on() and bool((sp := get_image_provider_spec(cur_img_prov())) and sp.requires_api_key),
    )

    btn_ai_test_image = QPushButton(tr("settings.btn_ai_test"))
    btn_ai_test_image.setObjectName("SecondaryButton")
    btn_ai_test_image.setProperty("variant", "secondary")
    btn_ai_test_image.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_ai_test_image.clicked.connect(win.test_ai_image_connection_clicked)
    _register_row(
        registry, card_img_ai, "ai", l_img_ai,
        tr("settings.lbl_ai_image_test"),
        tr("settings.desc_ai_image_test"),
        btn_ai_test_image,
        cond=img_on,
    )
    s_layout.addWidget(card_img_ai)
    return (
        ai_image_enabled_selector,
        lbl_ai_image_status,
        ai_image_provider_combo,
        ai_image_url_edit,
        ai_image_model_edit,
        btn_ai_image_fetch_models,
        ai_image_timeout_edit,
        ai_image_key_edit,
        btn_ai_test_image,
    )


def _build_ai_tts_card(
    win: Any,
    s_layout: QVBoxLayout,
    registry: SettingsBuildRegistry,
    ai_on: Any,
    tts_on: Any,
) -> _AiTtsCardRefs:
    from core.ai import DEFAULT_TTS_URLS, TTS_BITRATES, get_tts_engine_spec

    cur_tts_eng = lambda: str(win.app_settings.get("ai_tts_engine", "kokoro") or "kokoro").strip().lower()  # noqa: E731
    cur_tts_spec = lambda: get_tts_engine_spec(cur_tts_eng())  # noqa: E731
    title_tts = tr("settings.sec_ai_tts")
    card_tts, l_tts = create_section_card(title_tts)
    _register_card(registry, card_tts, "ai", title_tts)

    ai_tts_enabled_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("ai_tts_enabled", "false")),
        callback=lambda v: win.on_ai_setting_changed("ai_tts_enabled", v),
    )
    lbl_ai_tts_status = QLabel("")
    _register_row(
        registry, card_tts, "ai", l_tts,
        tr("settings.lbl_ai_tts_enabled"),
        tr("settings.desc_ai_tts_enabled"),
        _make_service_toggle_widget(ai_tts_enabled_selector, lbl_ai_tts_status),
        cond=ai_on,
    )

    ai_tts_engine_combo = FormatComboBox()
    ai_tts_engine_combo.setMinimumWidth(260)
    ai_tts_engine_combo.currentIndexChanged.connect(
        lambda idx: win.on_ai_setting_changed("ai_tts_engine", ai_tts_engine_combo.itemData(idx))
        if idx >= 0 and ai_tts_engine_combo.itemData(idx)
        else None
    )
    _register_row(
        registry, card_tts, "ai", l_tts,
        tr("settings.lbl_ai_tts_engine"),
        tr("settings.desc_ai_tts_engine"),
        ai_tts_engine_combo,
        cond=tts_on,
    )

    lbl_ai_tts_ollama_note = QLabel(tr("settings.ai_tts_ollama_lang_badge"))
    lbl_ai_tts_ollama_note.setObjectName("RowDesc")
    lbl_ai_tts_ollama_note.setToolTip(tr("settings.desc_ai_tts_ollama_note"))
    _register_row(
        registry, card_tts, "ai", l_tts,
        tr("settings.lbl_ai_tts_ollama_note"),
        tr("settings.desc_ai_tts_ollama_note"),
        lbl_ai_tts_ollama_note,
        cond=lambda: tts_on() and cur_tts_spec().show_ollama_lang_note,
    )

    ai_tts_url_edit = QLineEdit(str(win.app_settings.get("ai_tts_base_url", DEFAULT_TTS_URLS["kokoro"])))
    ai_tts_url_edit.setPlaceholderText(DEFAULT_TTS_URLS.get(cur_tts_eng(), DEFAULT_TTS_URLS["kokoro"]))
    ai_tts_url_edit.setMinimumWidth(260)
    ai_tts_url_edit.textChanged.connect(lambda v: win.on_ai_setting_changed("ai_tts_base_url", v))
    _register_row(
        registry, card_tts, "ai", l_tts,
        tr("settings.lbl_ai_tts_url"),
        tr("settings.desc_ai_tts_url"),
        ai_tts_url_edit,
        cond=lambda: tts_on() and cur_tts_spec().has_base_url,
    )

    tts_voice_widget = QWidget()
    tts_voice_lay = QHBoxLayout(tts_voice_widget)
    tts_voice_lay.setContentsMargins(0, 0, 0, 0)
    tts_voice_lay.setSpacing(8)
    ai_tts_voice_edit = QLineEdit(str(win.app_settings.get("ai_tts_voice", "")))
    ai_tts_voice_edit.setPlaceholderText(tr("settings.ph_ai_tts_voice"))
    ai_tts_voice_edit.setMinimumWidth(190)
    ai_tts_voice_edit.textChanged.connect(lambda v: win.on_ai_setting_changed("ai_tts_voice", v))
    tts_voice_lay.addWidget(ai_tts_voice_edit, 1)
    btn_ai_tts_fetch_voices = QPushButton(tr("settings.btn_ai_tts_fetch_voices"))
    btn_ai_tts_fetch_voices.setObjectName("SecondaryButton")
    btn_ai_tts_fetch_voices.setProperty("variant", "secondary")
    btn_ai_tts_fetch_voices.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_ai_tts_fetch_voices.clicked.connect(win.fetch_ai_tts_voices_clicked)
    tts_voice_lay.addWidget(btn_ai_tts_fetch_voices)
    _register_row(
        registry, card_tts, "ai", l_tts,
        tr("settings.lbl_ai_tts_voice"),
        tr("settings.desc_ai_tts_voice"),
        tts_voice_widget,
        cond=tts_on,
    )

    tts_clone_widget = QWidget()
    tts_clone_lay = QHBoxLayout(tts_clone_widget)
    tts_clone_lay.setContentsMargins(0, 0, 0, 0)
    tts_clone_lay.setSpacing(8)
    cur_prof = str(win.app_settings.get("ai_tts_voice_profile") or "").strip()
    lbl_ai_tts_voice_profile = QLabel(
        tr("settings.ai_tts_profile_active", slug=cur_prof) if cur_prof else tr("settings.ai_tts_profile_none")
    )
    lbl_ai_tts_voice_profile.setObjectName("RowDesc")
    tts_clone_lay.addWidget(lbl_ai_tts_voice_profile, 1)
    btn_ai_tts_voice_profiles = QPushButton(tr("settings.btn_ai_tts_voice_profiles"))
    btn_ai_tts_voice_profiles.setObjectName("SecondaryButton")
    btn_ai_tts_voice_profiles.setProperty("variant", "secondary")
    btn_ai_tts_voice_profiles.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_ai_tts_voice_profiles.clicked.connect(win.manage_ai_tts_voice_profiles_clicked)
    tts_clone_lay.addWidget(btn_ai_tts_voice_profiles)
    _register_row(
        registry, card_tts, "ai", l_tts,
        tr("settings.lbl_ai_tts_voice_profile"),
        tr("settings.desc_ai_tts_voice_profile"),
        tts_clone_widget,
        cond=lambda: tts_on() and cur_tts_spec().supports_voice_clone,
    )

    ai_tts_instruct_edit = QLineEdit(str(win.app_settings.get("ai_tts_instruct", "")))
    ai_tts_instruct_edit.setPlaceholderText(tr("settings.ph_ai_tts_instruct"))
    ai_tts_instruct_edit.setMinimumWidth(260)
    ai_tts_instruct_edit.textChanged.connect(lambda v: win.on_ai_setting_changed("ai_tts_instruct", v))
    _register_row(
        registry, card_tts, "ai", l_tts,
        tr("settings.lbl_ai_tts_instruct"),
        tr("settings.desc_ai_tts_instruct"),
        ai_tts_instruct_edit,
        cond=lambda: tts_on() and cur_tts_spec().supports_instruct,
    )

    cb_params_widget = QWidget()
    cb_params_lay = QHBoxLayout(cb_params_widget)
    cb_params_lay.setContentsMargins(0, 0, 0, 0)
    cb_params_lay.setSpacing(8)
    cb_params_lay.addWidget(QLabel(tr("settings.lbl_ai_tts_exaggeration")))
    ai_tts_exag_edit = QLineEdit(str(win.app_settings.get("ai_tts_exaggeration", "0.5")))
    ai_tts_exag_edit.setFixedWidth(64)
    ai_tts_exag_edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
    ai_tts_exag_edit.textEdited.connect(lambda v: win.on_ai_setting_changed("ai_tts_exaggeration", v))
    cb_params_lay.addWidget(ai_tts_exag_edit)
    cb_params_lay.addWidget(QLabel(tr("settings.lbl_ai_tts_cfg_weight")))
    ai_tts_cfg_edit = QLineEdit(str(win.app_settings.get("ai_tts_cfg_weight", "0.5")))
    ai_tts_cfg_edit.setFixedWidth(64)
    ai_tts_cfg_edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
    ai_tts_cfg_edit.textEdited.connect(lambda v: win.on_ai_setting_changed("ai_tts_cfg_weight", v))
    cb_params_lay.addWidget(ai_tts_cfg_edit)
    _register_row(
        registry, card_tts, "ai", l_tts,
        tr("settings.lbl_ai_tts_chatterbox_params"),
        tr("settings.desc_ai_tts_chatterbox_params"),
        cb_params_widget,
        cond=lambda: tts_on() and cur_tts_spec().supports_chatterbox_prosody,
    )

    tts_model_widget = QWidget()
    tts_model_lay = QHBoxLayout(tts_model_widget)
    tts_model_lay.setContentsMargins(0, 0, 0, 0)
    tts_model_lay.setSpacing(8)
    ai_tts_model_edit = QLineEdit(str(win.app_settings.get("ai_tts_model", "")))
    ai_tts_model_edit.setPlaceholderText(tr("settings.ph_ai_tts_model"))
    ai_tts_model_edit.setMinimumWidth(190)
    ai_tts_model_edit.textChanged.connect(lambda v: win.on_ai_setting_changed("ai_tts_model", v))
    tts_model_lay.addWidget(ai_tts_model_edit, 1)
    btn_ai_tts_fetch_models = QPushButton(tr("settings.btn_ollama_models"))
    btn_ai_tts_fetch_models.setObjectName("SecondaryButton")
    btn_ai_tts_fetch_models.setProperty("variant", "secondary")
    btn_ai_tts_fetch_models.setToolTip(tr("settings.tip_ollama_models_tts"))
    btn_ai_tts_fetch_models.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_ai_tts_fetch_models.clicked.connect(win.fetch_ai_tts_ollama_models_clicked)
    tts_model_lay.addWidget(btn_ai_tts_fetch_models)
    btn_ai_tts_pull_model = QPushButton(tr("settings.btn_ollama_pull"))
    btn_ai_tts_pull_model.setObjectName("SecondaryButton")
    btn_ai_tts_pull_model.setProperty("variant", "secondary")
    btn_ai_tts_pull_model.setToolTip(tr("settings.tip_ollama_pull_tts"))
    btn_ai_tts_pull_model.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_ai_tts_pull_model.clicked.connect(win.pull_ai_tts_ollama_model_clicked)
    tts_model_lay.addWidget(btn_ai_tts_pull_model)
    _register_row(
        registry, card_tts, "ai", l_tts,
        tr("settings.lbl_ai_tts_model"),
        tr("settings.desc_ai_tts_model"),
        tts_model_widget,
        cond=lambda: tts_on() and cur_tts_spec().has_model_field,
    )

    ai_tts_bitrate_selector = PillSelector(
        [(b, b) for b in TTS_BITRATES],
        default=str(win.app_settings.get("ai_tts_bitrate", "64k")),
        callback=lambda v: win.on_ai_setting_changed("ai_tts_bitrate", v),
    )
    _register_row(
        registry, card_tts, "ai", l_tts,
        tr("settings.lbl_ai_tts_bitrate"),
        tr("settings.desc_ai_tts_bitrate"),
        ai_tts_bitrate_selector,
        cond=tts_on,
    )

    ai_tts_mode_selector = PillSelector(
        [
            (tr("settings.opt_ai_tts_mode_standard"), "standard"),
            (tr("settings.opt_ai_tts_mode_pro"), "professional"),
        ],
        default=str(win.app_settings.get("ai_tts_mode", "standard") or "standard"),
        callback=lambda v: win.on_ai_setting_changed("ai_tts_mode", v),
    )
    _register_row(
        registry, card_tts, "ai", l_tts,
        tr("settings.lbl_ai_tts_mode"),
        tr("settings.desc_ai_tts_mode"),
        ai_tts_mode_selector,
        cond=tts_on,
    )

    ai_tts_norm_ru_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("ai_tts_normalize_ru", "true")),
        callback=lambda v: win.on_ai_setting_changed("ai_tts_normalize_ru", v),
    )
    _register_row(
        registry, card_tts, "ai", l_tts,
        tr("settings.lbl_ai_tts_normalize_ru"),
        tr("settings.desc_ai_tts_normalize_ru"),
        ai_tts_norm_ru_selector,
        cond=tts_on,
    )

    ai_tts_ruaccent_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("ai_tts_ruaccent", "false")),
        callback=lambda v: win.on_ai_setting_changed("ai_tts_ruaccent", v),
    )
    _register_row(
        registry, card_tts, "ai", l_tts,
        tr("settings.lbl_ai_tts_ruaccent"),
        tr("settings.desc_ai_tts_ruaccent"),
        ai_tts_ruaccent_selector,
        cond=lambda: tts_on() and _is_true(win, "ai_tts_normalize_ru", "true"),
    )

    ai_tts_loudnorm_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("ai_tts_loudnorm", "true")),
        callback=lambda v: win.on_ai_setting_changed("ai_tts_loudnorm", v),
    )
    _register_row(
        registry, card_tts, "ai", l_tts,
        tr("settings.lbl_ai_tts_loudnorm"),
        tr("settings.desc_ai_tts_loudnorm"),
        ai_tts_loudnorm_selector,
        cond=tts_on,
    )

    ai_tts_resume_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("ai_tts_resume_enabled", "true")),
        callback=lambda v: win.on_ai_setting_changed("ai_tts_resume_enabled", v),
    )
    _register_row(
        registry, card_tts, "ai", l_tts,
        tr("settings.lbl_ai_tts_resume"),
        tr("settings.desc_ai_tts_resume"),
        ai_tts_resume_selector,
        cond=tts_on,
    )

    btn_ai_tts_setup = QPushButton(tr("settings.btn_ai_tts_setup"))
    btn_ai_tts_setup.setObjectName("SecondaryButton")
    btn_ai_tts_setup.setProperty("variant", "secondary")
    btn_ai_tts_setup.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_ai_tts_setup.clicked.connect(win.open_ai_tts_setup_clicked)
    _register_row(
        registry, card_tts, "ai", l_tts,
        tr("settings.lbl_ai_tts_setup"),
        tr("settings.desc_ai_tts_setup"),
        btn_ai_tts_setup,
        cond=tts_on,
    )

    btn_ai_test_tts = QPushButton(tr("settings.btn_ai_test"))
    btn_ai_test_tts.setObjectName("SecondaryButton")
    btn_ai_test_tts.setProperty("variant", "secondary")
    btn_ai_test_tts.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_ai_test_tts.clicked.connect(win.test_ai_tts_connection_clicked)
    _register_row(
        registry, card_tts, "ai", l_tts,
        tr("settings.lbl_ai_tts_test"),
        tr("settings.desc_ai_tts_test"),
        btn_ai_test_tts,
        cond=tts_on,
    )
    s_layout.addWidget(card_tts)
    return _AiTtsCardRefs(
        ai_tts_enabled_selector=ai_tts_enabled_selector,
        lbl_ai_tts_status=lbl_ai_tts_status,
        ai_tts_engine_combo=ai_tts_engine_combo,
        lbl_ai_tts_ollama_note=lbl_ai_tts_ollama_note,
        ai_tts_url_edit=ai_tts_url_edit,
        ai_tts_voice_edit=ai_tts_voice_edit,
        btn_ai_tts_fetch_voices=btn_ai_tts_fetch_voices,
        lbl_ai_tts_voice_profile=lbl_ai_tts_voice_profile,
        btn_ai_tts_voice_profiles=btn_ai_tts_voice_profiles,
        ai_tts_instruct_edit=ai_tts_instruct_edit,
        ai_tts_exag_edit=ai_tts_exag_edit,
        ai_tts_cfg_edit=ai_tts_cfg_edit,
        ai_tts_model_edit=ai_tts_model_edit,
        btn_ai_tts_fetch_models=btn_ai_tts_fetch_models,
        btn_ai_tts_pull_model=btn_ai_tts_pull_model,
        ai_tts_bitrate_selector=ai_tts_bitrate_selector,
        ai_tts_mode_selector=ai_tts_mode_selector,
        ai_tts_norm_ru_selector=ai_tts_norm_ru_selector,
        ai_tts_ruaccent_selector=ai_tts_ruaccent_selector,
        ai_tts_loudnorm_selector=ai_tts_loudnorm_selector,
        ai_tts_resume_selector=ai_tts_resume_selector,
        btn_ai_tts_setup=btn_ai_tts_setup,
        btn_ai_test_tts=btn_ai_test_tts,
    )


def _build_ai_section(
    win: Any,
    s_layout: QVBoxLayout,
    registry: SettingsBuildRegistry,
) -> _AiRefs:
    ai_on = lambda: _is_true(win, "ai_enabled", "false")  # noqa: E731
    llm_on = lambda: ai_on() and _is_true(win, "ai_llm_enabled", "false")  # noqa: E731
    img_on = lambda: ai_on() and _is_true(win, "ai_image_enabled", "false")  # noqa: E731
    tts_on = lambda: ai_on() and _is_true(win, "ai_tts_enabled", "false")  # noqa: E731
    cur_llm_prov = lambda: str(win.app_settings.get("ai_llm_provider", "ollama") or "ollama").strip().lower()  # noqa: E731
    cur_img_prov = lambda: str(win.app_settings.get("ai_image_provider", "comfyui") or "comfyui").strip().lower()  # noqa: E731

    (
        ai_enabled_selector,
        ai_allow_local_selector,
        lbl_ai_cache_stats,
        btn_ai_clear_cache,
    ) = _build_ai_general_card(win, s_layout, registry, ai_on)

    (
        ai_llm_enabled_selector,
        lbl_ai_llm_status,
        ai_llm_provider_combo,
        ai_llm_url_edit,
        ai_llm_model_edit,
        btn_ai_llm_fetch_models,
        btn_ai_llm_pull_model,
        ai_llm_num_ctx_selector,
        ai_llm_key_edit,
        btn_ai_test_llm,
    ) = _build_ai_llm_card(win, s_layout, registry, ai_on, llm_on, cur_llm_prov)

    (
        ai_image_enabled_selector,
        lbl_ai_image_status,
        ai_image_provider_combo,
        ai_image_url_edit,
        ai_image_model_edit,
        btn_ai_image_fetch_models,
        ai_image_timeout_edit,
        ai_image_key_edit,
        btn_ai_test_image,
    ) = _build_ai_image_card(win, s_layout, registry, ai_on, img_on, cur_img_prov)

    tts = _build_ai_tts_card(win, s_layout, registry, ai_on, tts_on)

    ai_refs = _AiRefs(
        ai_enabled_selector=ai_enabled_selector,
        ai_allow_local_selector=ai_allow_local_selector,
        lbl_ai_cache_stats=lbl_ai_cache_stats,
        btn_ai_clear_cache=btn_ai_clear_cache,
        ai_llm_enabled_selector=ai_llm_enabled_selector,
        lbl_ai_llm_status=lbl_ai_llm_status,
        ai_llm_provider_combo=ai_llm_provider_combo,
        ai_llm_url_edit=ai_llm_url_edit,
        ai_llm_model_edit=ai_llm_model_edit,
        btn_ai_llm_fetch_models=btn_ai_llm_fetch_models,
        btn_ai_llm_pull_model=btn_ai_llm_pull_model,
        ai_llm_num_ctx_selector=ai_llm_num_ctx_selector,
        ai_llm_key_edit=ai_llm_key_edit,
        btn_ai_test_llm=btn_ai_test_llm,
        ai_image_enabled_selector=ai_image_enabled_selector,
        lbl_ai_image_status=lbl_ai_image_status,
        ai_image_provider_combo=ai_image_provider_combo,
        ai_image_url_edit=ai_image_url_edit,
        ai_image_model_edit=ai_image_model_edit,
        btn_ai_image_fetch_models=btn_ai_image_fetch_models,
        ai_image_timeout_edit=ai_image_timeout_edit,
        ai_image_key_edit=ai_image_key_edit,
        btn_ai_test_image=btn_ai_test_image,
        ai_tts_enabled_selector=tts.ai_tts_enabled_selector,
        lbl_ai_tts_status=tts.lbl_ai_tts_status,
        ai_tts_engine_combo=tts.ai_tts_engine_combo,
        lbl_ai_tts_ollama_note=tts.lbl_ai_tts_ollama_note,
        ai_tts_url_edit=tts.ai_tts_url_edit,
        ai_tts_voice_edit=tts.ai_tts_voice_edit,
        btn_ai_tts_fetch_voices=tts.btn_ai_tts_fetch_voices,
        lbl_ai_tts_voice_profile=tts.lbl_ai_tts_voice_profile,
        btn_ai_tts_voice_profiles=tts.btn_ai_tts_voice_profiles,
        ai_tts_instruct_edit=tts.ai_tts_instruct_edit,
        ai_tts_exag_edit=tts.ai_tts_exag_edit,
        ai_tts_cfg_edit=tts.ai_tts_cfg_edit,
        ai_tts_model_edit=tts.ai_tts_model_edit,
        btn_ai_tts_fetch_models=tts.btn_ai_tts_fetch_models,
        btn_ai_tts_pull_model=tts.btn_ai_tts_pull_model,
        ai_tts_bitrate_selector=tts.ai_tts_bitrate_selector,
        ai_tts_mode_selector=tts.ai_tts_mode_selector,
        ai_tts_norm_ru_selector=tts.ai_tts_norm_ru_selector,
        ai_tts_ruaccent_selector=tts.ai_tts_ruaccent_selector,
        ai_tts_loudnorm_selector=tts.ai_tts_loudnorm_selector,
        ai_tts_resume_selector=tts.ai_tts_resume_selector,
        btn_ai_tts_setup=tts.btn_ai_tts_setup,
        btn_ai_test_tts=tts.btn_ai_test_tts,
    )
    populate_ai_provider_combos(win, refs=ai_refs)
    return ai_refs
