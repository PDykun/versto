"""Глобальная оболочка приложения (App Shell): Unified Titlebar, Activity Rail, Frameless Mixin, Popovers."""

from ui.shell.activity_rail import ActivityRail, ActivityRailButton, BackgroundTasksRailButton
from ui.shell.bg_tasks_popover import BackgroundTasksPopover
from ui.shell.command_palette import CommandPaletteDialog, collect_window_commands
from ui.shell.frameless_mixin import (
    FramelessWindowMixin,
    apply_windows_immersive_dark_mode,
    is_offscreen_platform,
    is_windows_arm64,
    supports_windows_custom_frame,
)
from ui.shell.unified_titlebar import UnifiedTitlebar

__all__ = [
    "ActivityRail",
    "ActivityRailButton",
    "BackgroundTasksPopover",
    "BackgroundTasksRailButton",
    "CommandPaletteDialog",
    "FramelessWindowMixin",
    "UnifiedTitlebar",
    "apply_windows_immersive_dark_mode",
    "collect_window_commands",
    "is_offscreen_platform",
    "is_windows_arm64",
    "supports_windows_custom_frame",
]
