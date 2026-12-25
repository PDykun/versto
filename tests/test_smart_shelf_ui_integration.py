"""Интеграционные тесты Этапа 4: снимок инвентаря ридера и UI умных полок в библиотеке."""

from __future__ import annotations

import os
import tempfile
import unittest
from dataclasses import dataclass
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QWidget

from core.i18n import LOCALE, init_locale
from core.online_libraries import (
    PROVIDER_LOCAL_FOLDER,
    LibrarySourceConfig,
    OnlineLibraryCatalogIndex,
    RemoteBook,
)
from core.smart_shelves import build_reader_item_match_keys
from core.user_state import UserStateStore
from ui.controllers.library_controller import LibraryController
from ui.controllers.reader_controller import ReaderController
from ui.controllers.smart_shelves_controller_mixin import (
    make_smart_shelf_source_id,
    parse_smart_shelf_source_id,
)
from ui.pages.library_page import LIB_SOURCE_VIEW_SMART, build_library_page


@dataclass
class _FakeEntry:
    name: str
    object_id: str = "id1"
    parent_id: str = ""
    path: str = ""


@dataclass
class _FakeReaderBook:
    entry: _FakeEntry
    match_key: str = ""


@dataclass
class _FakeReader:
    identity_key: str
    name: str


class _SmartShelfHarness(LibraryController):
    """Минимальный хост для интеграционного тестирования вкладки умных полок."""

    def __init__(
        self,
        store: UserStateStore,
        catalog: OnlineLibraryCatalogIndex,
        source_cfg: LibrarySourceConfig,
    ):
        self.app_settings = {
            "online_libraries_sources": [source_cfg.to_dict()],
            "online_libraries_active_source": "",
            "library_rail_collapsed": False,
        }
        self._store = store
        self._catalog = catalog
        self._source_cfg = source_cfg
        self._live_reader_keys: frozenset[str] | None = None
        self.enqueued_entries: list[dict] = []
        self.sent_to_reader_entries: list[dict] = []
        self.toasts: list[str] = []

        self._root = QWidget()
        refs = build_library_page(self, self._root)
        self.views = SimpleNamespace(library=refs)

    def _qt_parent(self):
        return self._root

    def _get_user_state_store(self) -> UserStateStore:
        return self._store

    def _get_online_catalog_index(self) -> OnlineLibraryCatalogIndex:
        return self._catalog

    def _get_online_library_sources(self) -> list[LibrarySourceConfig]:
        return [self._source_cfg]

    def _online_catalog_db_path(self) -> str:
        return ""

    def save_app_settings(self) -> None:
        pass

    def build_smart_shelf_live_reader_keys(self) -> frozenset[str] | None:
        return self._live_reader_keys

    def enqueue_library_entries(self, entries) -> None:
        self.enqueued_entries.extend(list(entries or []))

    def _start_library_books_to_reader(self, resolved, missing) -> None:
        self.sent_to_reader_entries.extend(list(resolved or []))

    def show_toast(self, text: str, kind: str = "info") -> None:
        self.toasts.append(text)


class TestSmartShelfUiIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])
        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        locales_dir = os.path.join(project_root, "locales")
        init_locale(locales_dir, locales_dir)
        LOCALE.set_language("ru")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store = UserStateStore(os.path.join(self._tmp.name, "user_state.db"))
        self.addCleanup(self.store.close)

    def test_smart_shelf_source_id_helpers(self):
        sid = make_smart_shelf_source_id(42)
        self.assertEqual(sid, "smart:42")
        self.assertEqual(parse_smart_shelf_source_id(sid), 42)
        self.assertIsNone(parse_smart_shelf_source_id("local_1"))
        self.assertIsNone(parse_smart_shelf_source_id("smart:0"))
        self.assertIsNone(parse_smart_shelf_source_id("smart:abc"))
        self.assertIsNone(parse_smart_shelf_source_id(""))

    def test_reader_inventory_snapshot_and_live_keys(self):
        store = self.store

        class _Host:
            _collect_smart_shelf_reader_keys = staticmethod(ReaderController._collect_smart_shelf_reader_keys)
            _persist_reader_inventory_snapshot = ReaderController._persist_reader_inventory_snapshot
            build_smart_shelf_live_reader_keys = ReaderController.build_smart_shelf_live_reader_keys

            def __init__(self):
                self._connected_readers = []
                self._reader_books = []
                self._reader_loaded_signature = None

            def _get_user_state_store(self):
                return store

            def _get_active_reader(self):
                return self._connected_readers[0] if self._connected_readers else None

        host = _Host()
        self.assertIsNone(host.build_smart_shelf_live_reader_keys())

        reader = _FakeReader(identity_key="mtp:kindle:001", name="Kindle Paperwhite")
        books = [
            _FakeReaderBook(entry=_FakeEntry(name="Dune.epub"), match_key="dune"),
            _FakeReaderBook(entry=_FakeEntry(name="Deleted.epub", parent_id="trash"), match_key="deleted"),
        ]
        host._connected_readers = [reader]
        host._reader_books = books
        host._reader_loaded_signature = ("mtp:kindle:001", 2)

        saved_count = host._persist_reader_inventory_snapshot(reader, books)
        self.assertGreater(saved_count, 0)

        live_keys = host.build_smart_shelf_live_reader_keys()
        self.assertIsNotNone(live_keys)
        self.assertIn("dune", live_keys)
        self.assertNotIn("deleted", live_keys)

        # После отключения ридера live-ключи становятся None, а снимок остаётся в user_state.db
        host._connected_readers = []
        host._reader_loaded_signature = None
        self.assertIsNone(host.build_smart_shelf_live_reader_keys())

        snap_keys = store.get_device_inventory_keys()
        self.assertIn("dune", snap_keys)
        self.assertNotIn("deleted", snap_keys)

    def test_smart_shelf_ui_rail_view_filter_and_actions(self):
        catalog = OnlineLibraryCatalogIndex(os.path.join(self._tmp.name, "online_cache.sqlite"))

        books_dir = os.path.join(self._tmp.name, "books")
        os.makedirs(books_dir, exist_ok=True)
        f_dune = os.path.join(books_dir, "Dune.epub")
        with open(f_dune, "wb") as fh:
            fh.write(b"EPUB-DUNE")
        f_found = os.path.join(books_dir, "Foundation.epub")
        with open(f_found, "wb") as fh:
            fh.write(b"EPUB-FOUNDATION")

        src_cfg = LibrarySourceConfig(
            source_id="local_1",
            provider_type=PROVIDER_LOCAL_FOLDER,
            name="Мои книги",
            custom_dir=books_dir,
        )
        catalog.upsert_books(
            "local_1",
            [
                RemoteBook(
                    source_id="local_1",
                    remote_id="b1",
                    title="Дюна",
                    authors=("Фрэнк Герберт",),
                    series="Хроники Дюны",
                    series_index="1",
                    available_formats=("epub",),
                    local_path=f_dune,
                    local_format="epub",
                ),
                RemoteBook(
                    source_id="local_1",
                    remote_id="b2",
                    title="Основание",
                    authors=("Айзек Азимов",),
                    series="Основание",
                    series_index="1",
                    available_formats=("epub",),
                    local_path=f_found,
                    local_format="epub",
                ),
            ],
        )

        rules_json = json.dumps(
            {"match": "all", "conditions": [{"field": "on_reader", "op": "is_false"}]},
            ensure_ascii=False,
        )
        shelf = self.store.create_smart_shelf(
            name="Не на ридере",
            rules=rules_json,
            sort_by="title",
        )

        harness = _SmartShelfHarness(self.store, catalog, src_cfg)

        def _cleanup_root():
            harness._root.close()
            harness._root.deleteLater()
            QApplication.processEvents()

        self.addCleanup(_cleanup_root)
        harness._rebuild_library_source_rail()

        sid = make_smart_shelf_source_id(shelf.id)
        self.assertIn(sid, harness._online_rail_buttons)
        for combo_attr in ("lib_source_combo", "online_lib_source_combo", "smart_shelf_source_combo"):
            combo = getattr(harness.views.library, combo_attr)
            self.assertGreaterEqual(combo.findData(sid), 0)

        # 1. Без инвентаря (inventory_source == "none"): обе книги на полке
        harness._select_library_source(sid)
        self.assertEqual(harness.views.library.lib_source_stack.currentIndex(), LIB_SOURCE_VIEW_SMART)
        self.assertEqual(harness.views.library.smart_shelf_tree.topLevelItemCount(), 2)
        self.assertIsNotNone(harness._smart_shelf_result)
        self.assertEqual(harness._smart_shelf_result.inventory_source, "none")

        # 2. Снимок инвентаря в БД (ридер отключён -> snapshot): «Дюна» на ридере, остаётся «Основание»
        dune_keys = build_reader_item_match_keys(filename="Dune.epub")
        found_keys = build_reader_item_match_keys(filename="Foundation.epub")
        self.store.replace_device_inventory("mtp:k1", "Kindle", dune_keys)
        harness._refresh_smart_shelf_view()
        self.assertEqual(harness._smart_shelf_result.inventory_source, "snapshot")
        self.assertEqual(harness.views.library.smart_shelf_tree.topLevelItemCount(), 1)
        self.assertEqual(harness.views.library.smart_shelf_tree.topLevelItem(0).text(0), "Основание")

        # 3. Live-инвентарь подключённого ридера перекрывает снимок: обе на ридере -> 0 книг
        harness._live_reader_keys = dune_keys | found_keys
        harness._refresh_smart_shelf_view_if_active()
        self.assertEqual(harness._smart_shelf_result.inventory_source, "live")
        self.assertEqual(harness.views.library.smart_shelf_tree.topLevelItemCount(), 0)

        # 4. Сбрасываем live-ключи обратно в None -> снова используется снимок (1 книга: Основание)
        harness._live_reader_keys = None
        harness._refresh_smart_shelf_view()
        self.assertEqual(harness.views.library.smart_shelf_tree.topLevelItemCount(), 1)

        # 5. Фильтрация по строке поиска
        harness.views.library.smart_shelf_search_edit.setText("Несуществующая")
        self.assertEqual(harness.views.library.smart_shelf_tree.topLevelItemCount(), 0)
        self.assertEqual(harness.views.library.smart_shelf_count_lbl.text(), "0/1")
        harness.views.library.smart_shelf_search_edit.setText("")
        self.assertEqual(harness.views.library.smart_shelf_tree.topLevelItemCount(), 1)

        # 6. Выбор чекбоксом, панель действий, отправка в конвертер и на ридер, очистка
        row = harness.views.library.smart_shelf_tree.topLevelItem(0)
        row.setCheckState(0, Qt.CheckState.Checked)
        self.assertTrue(harness.views.library.smart_shelf_action_bar.isVisibleTo(harness._root))
        self.assertEqual(len(harness._smart_shelf_checked_keys), 1)

        harness._add_smart_shelf_books_to_converter()
        self.assertEqual(len(harness.enqueued_entries), 1)
        self.assertEqual(harness.enqueued_entries[0]["path"], f_found)

        harness._send_smart_shelf_books_to_reader()
        self.assertEqual(len(harness.sent_to_reader_entries), 1)
        self.assertEqual(harness.sent_to_reader_entries[0]["path"], f_found)

        harness._clear_smart_shelf_checks()
        self.assertFalse(harness.views.library.smart_shelf_action_bar.isVisibleTo(harness._root))
        self.assertEqual(len(harness._smart_shelf_checked_keys), 0)


if __name__ == "__main__":
    unittest.main()
