"""Правая E-Ink сцена живого предпросмотра книги для вкладки «Стили».

Содержит:
- Компактную верхнюю микро-панель (переключатель левой колонки, модель ридера,
  режим экрана E-Ink/Бумага/Тёмный, Рамка, Инспектор, меню «Еще», главная кнопка «Конвертировать»);
- Центральный холст с отключаемым силуэтом устройства ReaderDeviceFrameWidget вокруг WebView;
- Нижнюю микро-панель быстрой навигации по якорям и preview-only ползунок кегля ридера.
"""

from __future__ import annotations

from typing import Any

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.i18n import tr
from ui.native_webview import create_preview_widget
from ui.pages.refs import PreviewPageRefs
from ui.svg_icons import SvgIconButton
from ui.theme import BadgeButton, PillSelector
from ui.widgets.device_preview_frame import ReaderDeviceFrameWidget
from ui.widgets.real_preview_widget import RealBookPreviewWidget


def build_preview_pane(win: Any, parent: QWidget | None = None) -> tuple[QWidget, PreviewPageRefs]:
    """Строит правую E-Ink сцену предпросмотра и возвращает корневой виджет и ссылки."""
    pane = QFrame(parent)
    pane.setObjectName("PreviewStagePane")
    pane.setMinimumWidth(490)
    layout = QVBoxLayout(pane)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)

    # --- Компактная верхняя микро-панель (~36 px) ---
    top_bar_frame = QFrame(pane)
    top_bar_frame.setObjectName("PreviewMicroBar")
    top_bar = QHBoxLayout(top_bar_frame)
    top_bar.setContentsMargins(6, 5, 6, 5)
    top_bar.setSpacing(4)

    btn_toggle_styles_left = SvgIconButton("sidebar_collapse", icon_size=13)
    btn_toggle_styles_left.setObjectName("MicroIconButton")
    btn_toggle_styles_left.setCheckable(True)
    btn_toggle_styles_left.setChecked(
        str(win.app_settings.get("styles_left_panel_collapsed", "false")).lower() != "true"
    )
    btn_toggle_styles_left.setFixedSize(24, 24)
    btn_toggle_styles_left.setToolTip(tr("styles.tooltip_toggle_left_panel"))
    btn_toggle_styles_left.toggled.connect(
        lambda checked: win.toggle_styles_left_panel(collapsed=not checked)
    )
    top_bar.addWidget(btn_toggle_styles_left)

    lbl_preview_active_device = QLabel("", top_bar_frame)
    lbl_preview_active_device.setObjectName("MicroMutedLabel")
    lbl_preview_active_device.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
    lbl_preview_active_device.setMaximumWidth(170)
    top_bar.addWidget(lbl_preview_active_device)

    preview_display_mode_selector = PillSelector(
        [
            (tr("preview.display_eink"), "eink"),
            (tr("preview.display_paper"), "paper"),
            (tr("preview.display_dark"), "dark"),
        ],
        default=str(win.app_settings.get("preview_display_mode", "eink") or "eink"),
        callback=win.on_preview_display_mode_changed,
        segmented=True,
        compact=True,
        icon_map={"eink": "eink_mode", "paper": "paper_mode", "dark": "night_mode"},
        tooltip_map={
            "eink": tr("preview.display_eink"),
            "paper": tr("preview.display_paper"),
            "dark": tr("preview.display_dark"),
        },
    )
    top_bar.addWidget(preview_display_mode_selector)

    btn_preview_inspect = SvgIconButton("inspect", icon_size=14, parent=top_bar_frame)
    btn_preview_inspect.setObjectName("MicroIconButton")
    btn_preview_inspect.setProperty("compact", True)
    btn_preview_inspect.setFixedSize(26, 24)
    btn_preview_inspect.setCheckable(True)
    btn_preview_inspect.setChecked(False)
    btn_preview_inspect.setToolTip(f"{tr('preview.btn_inspect')} — {tr('preview.tooltip_inspect')}")
    btn_preview_inspect.toggled.connect(win.on_preview_inspect_toggled)
    top_bar.addWidget(btn_preview_inspect)

    btn_preview_real_render = SvgIconButton("proof_render", icon_size=14, parent=top_bar_frame)
    btn_preview_real_render.setObjectName("MicroIconButton")
    btn_preview_real_render.setProperty("compact", True)
    btn_preview_real_render.setFixedSize(26, 24)
    btn_preview_real_render.setCheckable(True)
    btn_preview_real_render.setChecked(
        str(win.app_settings.get("preview_real_render", "false")).lower() == "true"
    )
    btn_preview_real_render.setToolTip(
        f"{tr('preview.btn_real_render')} — {tr('preview.tooltip_real_render')}"
    )
    btn_preview_real_render.toggled.connect(win.on_preview_real_render_toggled)
    top_bar.addWidget(btn_preview_real_render)

    top_bar.addStretch(1)

    btn_preview_more = SvgIconButton("more_horizontal", icon_size=14, parent=top_bar_frame)
    btn_preview_more.setObjectName("MicroIconButton")
    btn_preview_more.setFixedSize(24, 24)
    btn_preview_more.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_preview_more.setToolTip(tr("preview.tooltip_more"))
    btn_preview_more.clicked.connect(win.open_preview_more_menu)
    top_bar.addWidget(btn_preview_more)

    # Скрытые кнопки обратной совместимости для существующих автотестов и шорткатов
    btn_preview_simulate_eink = QPushButton(tr("preview.btn_eink_short"), top_bar_frame)
    btn_preview_simulate_eink.setCheckable(True)
    btn_preview_simulate_eink.setChecked(
        str(win.app_settings.get("preview_simulate_eink", "true")).lower() == "true"
    )
    btn_preview_simulate_eink.toggled.connect(win.on_preview_simulate_eink_toggled)
    btn_preview_simulate_eink.setVisible(False)

    btn_preview_fullscreen = QPushButton(tr("preview.btn_fullscreen"), top_bar_frame)
    btn_preview_fullscreen.setCheckable(True)
    btn_preview_fullscreen.setChecked(False)
    btn_preview_fullscreen.toggled.connect(win.set_preview_fullscreen)
    btn_preview_fullscreen.setVisible(False)

    # Единственная главная акцентная кнопка действия в правом верхнем углу
    btn_styles_convert = BadgeButton(tr("converter.btn_convert"))
    btn_styles_convert.setObjectName("MicroAccentButton")
    btn_styles_convert.setProperty("compact", True)
    btn_styles_convert.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    btn_styles_convert.setCursor(Qt.CursorShape.PointingHandCursor)
    if hasattr(win, "on_convert_button_clicked"):
        btn_styles_convert.clicked.connect(win.on_convert_button_clicked)
    elif hasattr(win, "convert_all"):
        btn_styles_convert.clicked.connect(win.convert_all)
    top_bar.addWidget(btn_styles_convert)

    layout.addWidget(top_bar_frame)

    # --- Центральный холст с рамкой E-Ink ридера ---
    stage_canvas = QFrame(pane)
    stage_canvas.setObjectName("PreviewStageCanvas")
    stage_lay = QVBoxLayout(stage_canvas)
    stage_lay.setContentsMargins(6, 4, 6, 4)
    stage_lay.setSpacing(0)

    preview_stage_stack = QStackedWidget(stage_canvas)
    preview_stage_stack.setContentsMargins(0, 0, 0, 0)

    preview_browser, engine_kind = create_preview_widget(preview_stage_stack)
    preview_is_webengine = engine_kind != "fallback"
    if hasattr(preview_browser, "inspect_element_clicked"):
        preview_browser.inspect_element_clicked.connect(win.on_preview_inspect_element_clicked)
    preview_stage_stack.addWidget(preview_browser)  # index 0: быстрый HTML-слой

    real_preview_widget = RealBookPreviewWidget(preview_stage_stack)
    real_preview_widget.pageChanged.connect(win.on_real_preview_page_changed)
    preview_stage_stack.addWidget(real_preview_widget)  # index 1: точный PDF-слой (fb2cng)

    reader_device_frame = ReaderDeviceFrameWidget(preview_stage_stack, stage_canvas)
    reader_device_frame.screenSizeChanged.connect(win.on_preview_screen_size_changed)
    stage_lay.addWidget(reader_device_frame, 1)
    layout.addWidget(stage_canvas, 1)

    # --- Компактная нижняя микро-панель: SVG-якоря (HTML) / пагинация (fb2cng) + кегль ридера ---
    bottom_bar_frame = QFrame(pane)
    bottom_bar_frame.setObjectName("PreviewBottomBar")
    bottom_bar = QHBoxLayout(bottom_bar_frame)
    bottom_bar.setContentsMargins(8, 3, 8, 3)
    bottom_bar.setSpacing(4)

    preview_anchors_bar = QWidget(bottom_bar_frame)
    anchors_lay = QHBoxLayout(preview_anchors_bar)
    anchors_lay.setContentsMargins(0, 0, 0, 0)
    anchors_lay.setSpacing(3)

    preview_anchor_buttons: dict[str, SvgIconButton] = {}
    anchors = (
        ("sec-cover", "book_cover", "preview.anchor_cover"),
        ("sec-annotation", "file_text", "preview.anchor_annotation"),
        ("sec-title", "heading_title", "preview.anchor_title"),
        ("sec-chapter", "bookmark_chapter", "preview.anchor_chapter"),
        ("sec-epigraph", "quote", "preview.anchor_epigraph"),
        ("sec-poem", "align_poem", "preview.anchor_poem"),
        ("sec-footnote", "footnote", "preview.anchor_footnote"),
    )
    for idx, (aid, icon_name, key) in enumerate(anchors):
        btn = SvgIconButton(icon_name, icon_size=13, parent=preview_anchors_bar)
        btn.setObjectName("AnchorPillBtn")
        btn.setProperty("compact", True)
        btn.setFixedSize(24, 22)
        btn.setCheckable(True)
        btn.setChecked(idx == 0)
        btn.setToolTip(tr(key))
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(lambda _ch=False, anchor=aid: win.on_preview_anchor_clicked(anchor))
        anchors_lay.addWidget(btn)
        preview_anchor_buttons[aid] = btn
    bottom_bar.addWidget(preview_anchors_bar)

    preview_real_nav_bar = QWidget(bottom_bar_frame)
    real_nav_lay = QHBoxLayout(preview_real_nav_bar)
    real_nav_lay.setContentsMargins(0, 0, 0, 0)
    real_nav_lay.setSpacing(4)

    btn_real_prev_page = SvgIconButton("chevron_left", icon_size=13, parent=preview_real_nav_bar)
    btn_real_prev_page.setObjectName("MicroIconButton")
    btn_real_prev_page.setFixedSize(24, 22)
    btn_real_prev_page.setToolTip(tr("preview.real_prev_page"))
    btn_real_prev_page.clicked.connect(real_preview_widget.prev_page)
    real_nav_lay.addWidget(btn_real_prev_page)

    lbl_real_page_counter = QLabel("— / —", preview_real_nav_bar)
    lbl_real_page_counter.setObjectName("MicroMutedLabel")
    lbl_real_page_counter.setMinimumWidth(42)
    lbl_real_page_counter.setAlignment(Qt.AlignmentFlag.AlignCenter)
    real_nav_lay.addWidget(lbl_real_page_counter)

    btn_real_next_page = SvgIconButton("chevron_right", icon_size=13, parent=preview_real_nav_bar)
    btn_real_next_page.setObjectName("MicroIconButton")
    btn_real_next_page.setFixedSize(24, 22)
    btn_real_next_page.setToolTip(tr("preview.real_next_page"))
    btn_real_next_page.clicked.connect(real_preview_widget.next_page)
    real_nav_lay.addWidget(btn_real_next_page)

    btn_real_refresh = SvgIconButton("refresh", icon_size=13, parent=preview_real_nav_bar)
    btn_real_refresh.setObjectName("MicroIconButton")
    btn_real_refresh.setFixedSize(24, 22)
    btn_real_refresh.setToolTip(tr("preview.real_refresh"))
    btn_real_refresh.clicked.connect(lambda: win.refresh_preview(force=True))
    real_nav_lay.addWidget(btn_real_refresh)

    preview_real_nav_bar.setVisible(False)
    bottom_bar.addWidget(preview_real_nav_bar)

    bottom_bar.addStretch(1)

    lbl_preview_source = QLabel(tr("preview.info_bar"), bottom_bar_frame)
    lbl_preview_source.setObjectName("MicroMutedLabel")
    lbl_preview_source.setVisible(False)

    preview_scale_box = QWidget(bottom_bar_frame)
    scale_lay = QHBoxLayout(preview_scale_box)
    scale_lay.setContentsMargins(0, 0, 0, 0)
    scale_lay.setSpacing(4)

    lbl_scale = QLabel(tr("preview.lbl_reader_scale"), preview_scale_box)
    lbl_scale.setObjectName("MicroMutedLabel")
    scale_lay.addWidget(lbl_scale)

    preview_font_scale_slider = QSlider(Qt.Orientation.Horizontal, preview_scale_box)
    preview_font_scale_slider.setObjectName("MicroSlider")
    preview_font_scale_slider.setRange(85, 135)
    preview_font_scale_slider.setSingleStep(5)
    preview_font_scale_slider.setValue(100)
    preview_font_scale_slider.setFixedWidth(78)
    preview_font_scale_slider.setToolTip(tr("preview.tooltip_reader_scale"))
    preview_font_scale_slider.valueChanged.connect(win.on_preview_font_scale_changed)
    scale_lay.addWidget(preview_font_scale_slider)

    lbl_preview_font_scale_val = QLabel("100%", preview_scale_box)
    lbl_preview_font_scale_val.setObjectName("MicroMutedLabel")
    lbl_preview_font_scale_val.setFixedWidth(34)
    lbl_preview_font_scale_val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    scale_lay.addWidget(lbl_preview_font_scale_val)

    bottom_bar.addWidget(preview_scale_box)

    layout.addWidget(bottom_bar_frame)
    refs = PreviewPageRefs(
        btn_toggle_styles_left=btn_toggle_styles_left,
        lbl_preview_active_device=lbl_preview_active_device,
        preview_display_mode_selector=preview_display_mode_selector,
        btn_preview_inspect=btn_preview_inspect,
        btn_preview_real_render=btn_preview_real_render,
        btn_preview_more=btn_preview_more,
        btn_preview_simulate_eink=btn_preview_simulate_eink,
        btn_preview_fullscreen=btn_preview_fullscreen,
        btn_styles_convert=btn_styles_convert,
        preview_stage_stack=preview_stage_stack,
        preview_browser=preview_browser,
        preview_is_webengine=preview_is_webengine,
        real_preview_widget=real_preview_widget,
        reader_device_frame=reader_device_frame,
        preview_anchors_bar=preview_anchors_bar,
        preview_anchor_buttons=preview_anchor_buttons,
        preview_real_nav_bar=preview_real_nav_bar,
        btn_real_prev_page=btn_real_prev_page,
        lbl_real_page_counter=lbl_real_page_counter,
        btn_real_next_page=btn_real_next_page,
        lbl_preview_source=lbl_preview_source,
        preview_scale_box=preview_scale_box,
        preview_font_scale_slider=preview_font_scale_slider,
        lbl_preview_font_scale_val=lbl_preview_font_scale_val,
    )
    return pane, refs
