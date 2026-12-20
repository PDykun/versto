"""Глобальная оболочка приложения (App Shell): Unified Titlebar, Activity Rail, Frameless Mixin."""

from ui.shell.activity_rail import ActivityRail, ActivityRailButton, BackgroundTasksRailButton
from ui.shell.frameless_mixin import FramelessWindowMixin, is_offscreen_platform
from ui.shell.unified_titlebar import UnifiedTitlebar

__all__ = [
    "ActivityRail",
    "ActivityRailButton",
    "BackgroundTasksRailButton",
    "FramelessWindowMixin",
    "UnifiedTitlebar",
    "is_offscreen_platform",
]
