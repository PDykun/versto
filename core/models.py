"""Типизированные контракты данных очереди конвертера Versto (чистый Python, без PyQt6)."""

from __future__ import annotations

from typing import Any, TypedDict


class QueueBookItem(TypedDict, total=False):
    """Типизированный словарь элемента очереди книг (``MainWindow.files_data[item_id]``).

    Определён с ``total=False`` для полной обратной совместимости с частичными снимками
    (``snapshot_book_for_bg_task``, тестовыми фикстурами и инкрементальными апдейтами).
    """

    # Идентификация и расположение исходного файла
    item_id: str
    path: str
    archive_entry: str | None
    source_key: str
    display_name: str
    source_format: str
    file_size: int
    mtime: float

    # Метаданные (текущие, исходные из файла, базовые при импорте, из каталога библиотеки)
    meta: dict[str, Any]
    orig_meta: dict[str, Any]
    baseline_meta: dict[str, Any]
    library_meta: dict[str, Any] | None
    library_source_id: str
    library_book_id: str

    # Обложка (текущая и исходная)
    cover_bytes: bytes | None
    cover_mime: str | None
    orig_cover_bytes: bytes | None
    orig_cover_mime: str | None
    cover_modified: bool

    # Содержимое / очистка FB2
    xml: bytes | None
    content_modified: bool
    cleaned_xml_path: str
    clean_summary: dict[str, Any] | None

    # Диагностика, статус и результаты конвертации
    warnings: list[str]
    status: str
    status_error: str
    progress: float
    converted_outputs: list[str]
    is_duplicate: bool

    # Пер-книжные переопределения (device_profile, output_format, style_preset)
    overrides: dict[str, str | None]

    # Комиксы и PDF-сканы
    is_comic: bool
    comic_manga: str
    page_count: int


__all__ = ["QueueBookItem"]
