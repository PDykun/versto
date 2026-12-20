"""Глобальная оболочка приложения (App Shell): Unified Titlebar, Activity Rail, Frameless Mixin, Popovers."""

from ui.shell.activity_rail import ActivityRail, ActivityRailButton, BackgroundTasksRailButton
from ui.shell.bg_tasks_popover import BackgroundTasksPopover
from ui.shell.command_palette import CommandPaletteDialog, collect_window_commands
from ui.shell.frameless_mixin import FramelessWindowMixin, is_offscreen_platform
from ui.shell.unified_titlebar import UnifiedTitlebar

__all__ = [
    "ActivityRail",
    "ActivityRailButton",
    "BackgroundTasksPopover",
    "BackgroundTasksRailButton",
    "CommandPaletteDialog",
    "FramelessWindowMixin",
    "UnifiedTitlebar",
    "collect_window_commands",
    "is_offscreen_platform",
]
