"""Типизированные View-объекты (Refs) страниц главного окна Versto."""

from __future__ import annotations

from dataclasses import dataclass

from PyQt6.QtWidgets import QLabel, QPushButton


@dataclass(slots=True)
class AboutPageRefs:
    """Ссылки на виджеты страницы «О программе», управляемые контроллерами и тестами."""

    lbl_app_version: QLabel
    btn_check_updates: QPushButton
    lbl_third_party_ver: QLabel
    btn_manage_fbc: QPushButton


@dataclass(slots=True)
class WindowViews:
    """Корневой контейнер типизированных ссылок на виджеты страниц главного окна."""

    about: AboutPageRefs | None = None


__all__ = [
    "AboutPageRefs",
    "WindowViews",
]
