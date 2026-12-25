import csv
import json
import os
import sqlite3
import tempfile
import unicodedata
import unittest
import zipfile
from unittest.mock import patch

from core.inpx_library import InpxLibraryIndex
from core.user_state import (
    CSV_EXPORT_COLUMNS,
    DEFAULT_SMART_SHELF_COLOR,
    DEFAULT_SMART_SHELF_SORT,
    MAX_SMART_SHELF_ITEMS_LIMIT,
    USER_STATE_BACKUP_VERSION,
    USER_STATE_SCHEMA_VERSION,
    BookHighlight,
    UserStateStore,
    make_book_key,
    make_fallback_fp,
    normalize_book_text,
)

INP_SEP = "\x04"


def _make_inp_row(author, title, series="", serno="", file_stem="1", libid="100", deleted="0"):
    return INP_SEP.join([
        author, "sf:", title, series, serno, file_stem, "250000", libid,
        deleted, "fb2", "2024-01-01", "ru", "4", "",
    ])


def _build_inpx(inpx_path, lines):
    with zipfile.ZipFile(inpx_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("collection.info", "TestLib\r\n")
        zf.writestr("fb2-001.inp", ("\r\n".join(lines) + "\r\n").encode("utf-8"))


class TestUserState(unittest.TestCase):
    def test_book_key_determinism_and_cyrillic_nfc_nfd_fallback(self):
        # 1. Приоритет LIBID -> inpx:{libid}
        self.assertEqual(make_book_key({"libid": "42915", "author": "А", "title": "Б"}), "inpx:42915")
        self.assertEqual(make_book_key({"LIBID": "  777  ", "author": "А", "title": "Б"}), "inpx:777")

        # 2. Фолбэк fp:{sha1_hex_16} при пустом LIBID
        author_nfc = unicodedata.normalize("NFC", "Ёлкин   Сергей   Александрович")
        author_nfd = unicodedata.normalize("NFD", "ёлкин сергей\tалександрович ")
        title_nfc = unicodedata.normalize("NFC", "  Ночной   Дозор  ")
        title_nfd = unicodedata.normalize("NFD", "ночной дозор")

        self.assertEqual(normalize_book_text(author_nfc), normalize_book_text(author_nfd))
        self.assertEqual(normalize_book_text(title_nfc), normalize_book_text(title_nfd))

        fp_nfc = make_fallback_fp(author_nfc, title_nfc)
        fp_nfd = make_fallback_fp(author_nfd, title_nfd)
        self.assertEqual(fp_nfc, fp_nfd)
        self.assertTrue(fp_nfc.startswith("fp:"))
        self.assertEqual(len(fp_nfc), 3 + 16)

        key_no_libid = make_book_key({"libid": "", "author": author_nfd, "title": title_nfd})
        self.assertEqual(key_no_libid, fp_nfc)

    def test_db_creation_wal_migration_and_isolation_from_inpx_rebuild(self):
        with tempfile.TemporaryDirectory() as td:
            inpx_path = os.path.join(td, "lib.inpx")
            inpx_db = os.path.join(td, "library_cache.sqlite")
            state_db = os.path.join(td, "user_state.db")

            _build_inpx(inpx_path, [
                _make_inp_row("Лукьяненко,Сергей:", "Ночной дозор", "Дозоры", "1", "101", libid="5001"),
                _make_inp_row("Лукьяненко,Сергей:", "Дневной дозор", "Дозоры", "2", "102", libid="5002"),
            ])

            with InpxLibraryIndex(inpx_db) as idx:
                idx.build_index(inpx_path)
                books = idx.search(query="дозор")["items"]
                self.assertEqual(len(books), 2)
                self.assertEqual({b["libid"] for b in books}, {"5001", "5002"})

            with UserStateStore(state_db) as store:
                self.assertEqual(store.get_schema_version(), USER_STATE_SCHEMA_VERSION)
                self.assertEqual(store.get_journal_mode(), "wal")
                # Проверка foreign_keys=ON
                fk = store._conn.execute("PRAGMA foreign_keys").fetchone()[0]
                self.assertEqual(int(fk), 1)

                store.set_status(books[0], "read", now_iso="2026-01-10T10:00:00Z")
                store.set_rating(books[0], 5, now_iso="2026-01-10T10:01:00Z")
                store.set_note(books[0], "Отличная книга", now_iso="2026-01-10T10:02:00Z")
                sh = store.create_shelf("Избранное", "#FF8800")
                store.set_book_shelf(books[0], sh.id, True)

            # Полностью удаляем и пересобираем library_cache.sqlite — user_state.db не должен пострадать
            os.remove(inpx_db)
            with InpxLibraryIndex(inpx_db) as idx2:
                idx2.build_index(inpx_path)
                rebuilt_books = idx2.search(query="дозор")["items"]

            with UserStateStore(state_db) as store2:
                hit = store2.get_item(book_row=rebuilt_books[0])
                self.assertIsNotNone(hit)
                self.assertEqual(hit.status, "read")
                self.assertEqual(hit.rating, 5)
                self.assertEqual(hit.user_note, "Отличная книга")
                self.assertEqual(len(store2.get_book_shelf_ids(book_row=rebuilt_books[0])), 1)

                # Поиск по fallback_fp (для стыковки с вкладкой «Ридер») находит запись, сохранённую по inpx:
                fp_only = make_fallback_fp(rebuilt_books[0]["author"], rebuilt_books[0]["title"])
                hit_by_fp = store2.get_item(fallback_fp=fp_only)
                self.assertIsNotNone(hit_by_fp)
                self.assertEqual(hit_by_fp.book_key, hit.book_key)

    def test_crud_timestamps_bulk_series_and_cascade_delete(self):
        with tempfile.TemporaryDirectory() as td:
            state_db = os.path.join(td, "user_state.db")
            b1 = {"libid": "10", "author": "Стругацкий А.", "title": "Книга 1"}
            b2 = {"libid": "11", "author": "Стругацкий А.", "title": "Книга 2"}
            b3 = {"libid": "12", "author": "Стругацкий А.", "title": "Книга 3"}

            with UserStateStore(state_db) as store:
                # Автопростановка started_at при первом переходе в reading
                it = store.set_status(b1, "reading", progress_pct=35, now_iso="2026-02-01T08:00:00Z")
                self.assertEqual(it.started_at, "2026-02-01T08:00:00Z")
                self.assertIsNone(it.finished_at)
                self.assertEqual(it.progress_pct, 35)

                # Автопростановка finished_at при переходе в read (started_at сохраняется)
                it2 = store.set_status(b1, "read", now_iso="2026-02-05T19:30:00Z")
                self.assertEqual(it2.started_at, "2026-02-01T08:00:00Z")
                self.assertEqual(it2.finished_at, "2026-02-05T19:30:00Z")
                self.assertEqual(it2.progress_pct, 100)

                # Рейтинг и снятие рейтинга
                store.set_rating(b1, 4)
                self.assertEqual(store.get_item(book_row=b1).rating, 4)
                store.set_rating(b1, None)
                self.assertIsNone(store.get_item(book_row=b1).rating)

                # Пакетное обновление серии в одной транзакции
                updated = store.set_status_bulk([b1, b2, b3], "read", now_iso="2026-03-01T12:00:00Z")
                self.assertEqual(updated, 3)
                self.assertEqual(store.compute_series_progress([b1, b2, b3]), (3, 3, 3))

                # Пакетный сброс
                cleared = store.set_status_bulk([b2, b3], None)
                self.assertEqual(cleared, 2)
                self.assertIsNone(store.get_item(book_row=b2))
                self.assertEqual(store.compute_series_progress([b1, b2, b3]), (1, 1, 3))

                # Полки и ON DELETE CASCADE
                sh = store.create_shelf("Классика", "#123456")
                store.rename_shelf(sh.id, "Золотая полка")
                store.update_shelf_color(sh.id, "#ABCDEF")
                store.set_book_shelf(b1, sh.id, True)
                store.set_book_shelf(b2, sh.id, True)
                self.assertEqual(store.get_books_on_shelf(sh.id), {"inpx:10", "inpx:11"})

                self.assertTrue(store.delete_shelf(sh.id))
                self.assertEqual(store.list_shelves(), [])
                self.assertEqual(store.get_book_shelf_ids(book_row=b1), set())

                # Проверяем напрямую в SQLite, что book_shelves очистилась каскадно
                cnt = store._conn.execute("SELECT COUNT(*) FROM book_shelves").fetchone()[0]
                self.assertEqual(cnt, 0)

    def test_series_progress_and_unread_filtering(self):
        with tempfile.TemporaryDirectory() as td:
            state_db = os.path.join(td, "user_state.db")
            books = [
                {"libid": "1", "author": "Автор", "title": "Том 1"},
                {"libid": "2", "author": "Автор", "title": "Том 2"},
                {"libid": "3", "author": "Автор", "title": "Том 3"},
                {"libid": "4", "author": "Автор", "title": "Том 4"},
                {"libid": "5", "author": "Автор", "title": "Том 5"},
            ]
            with UserStateStore(state_db) as store:
                store.set_status(books[0], "read")
                store.set_status(books[1], "dropped")
                store.set_status(books[2], "reading", progress_pct=50)
                store.set_status(books[3], "want")
                # books[4] без статуса

                sh = store.create_shelf("Отпуск")
                store.set_book_shelf(books[2], sh.id, True)
                store.set_book_shelf(books[3], sh.id, True)

                self.assertEqual(store.compute_series_progress(books), (1, 4, 5))

                # «Непрочитанные тома серии» исключают read и dropped
                unread = store.filter_unread_books(books)
                self.assertEqual([b["libid"] for b in unread], ["3", "4", "5"])

                # Комбинированный фильтр статус + полка
                want_on_shelf = [
                    b["libid"] for b in books
                    if store.matches_filter(b, status_filter="want", shelf_id=sh.id)
                ]
                self.assertEqual(want_on_shelf, ["4"])

    def test_json_backup_roundtrip_merge_conflict_and_csv_export(self):
        with tempfile.TemporaryDirectory() as td:
            db_a = os.path.join(td, "state_a.db")
            db_b = os.path.join(td, "state_b.db")
            backup_path = os.path.join(td, "backup.json")
            csv_path = os.path.join(td, "reading.csv")
            inpx_path = os.path.join(td, "lib.inpx")
            inpx_db = os.path.join(td, "library_cache.sqlite")

            _build_inpx(inpx_path, [
                _make_inp_row("Толстой,Лев:", "Война и мир", "Классика", "1", "1", libid="901"),
                _make_inp_row("Булгаков,Михаил:", "Мастер и Маргарита", "", "", "2", libid="902"),
            ])
            with InpxLibraryIndex(inpx_db) as idx:
                idx.build_index(inpx_path)
                meta_by_lid = idx.get_books_by_libids(["901", "902"])

            with UserStateStore(db_a) as sa:
                sa.set_status("inpx:901", "read", now_iso="2026-05-10T12:00:00Z")
                sa.set_rating("inpx:901", 5, now_iso="2026-05-10T12:01:00Z")
                sa.set_note("inpx:901", "Шедевр", now_iso="2026-05-10T12:02:00Z")
                sa.set_status("inpx:902", "want", now_iso="2026-05-01T09:00:00Z")
                sh1 = sa.create_shelf("Топ-10", "#E63946")
                sa.set_book_shelf("inpx:901", sh1.id, True)
                exp_stats = sa.export_json(backup_path)
                self.assertEqual(exp_stats["items"], 2)
                self.assertEqual(exp_stats["shelves"], 1)

                # Экспорт CSV с обогащением метаданными из INPX
                written = sa.export_csv(
                    csv_path,
                    metadata_resolver=lambda keys: {f"inpx:{k}": v for k, v in meta_by_lid.items()},
                )
                self.assertEqual(written, 2)

            # Проверяем CSV
            with open(csv_path, encoding="utf-8", newline="") as fh:
                reader = csv.DictReader(fh)
                self.assertEqual(tuple(reader.fieldnames or ()), CSV_EXPORT_COLUMNS)
                rows = {r["Title"]: r for r in reader}
            self.assertIn("Война и мир", rows)
            self.assertEqual(rows["Война и мир"]["Author"], "Толстой Лев")
            self.assertEqual(rows["Война и мир"]["Series"], "Классика")
            self.assertEqual(rows["Война и мир"]["SeriesNum"], "1")
            self.assertEqual(rows["Война и мир"]["Status"], "read")
            self.assertEqual(rows["Война и мир"]["Rating"], "5")
            self.assertEqual(rows["Война и мир"]["DateRead"], "2026-05-10")
            self.assertEqual(rows["Война и мир"]["Shelves"], "Топ-10")
            self.assertEqual(rows["Война и мир"]["Note"], "Шедевр")

            # Проверяем merge по updated_at в db_b:
            # inpx:901 в db_b СТАРШЕ -> должен обновиться из бэкапа;
            # inpx:902 в db_b НОВЕЕ -> должен остаться из db_b.
            with UserStateStore(db_b) as sb:
                sb.set_status("inpx:901", "reading", now_iso="2026-05-01T00:00:00Z")
                sb.set_status("inpx:902", "read", now_iso="2026-06-01T10:00:00Z")
                sb.set_status("inpx:999", "dropped", now_iso="2026-05-15T00:00:00Z")

                m_stats = sb.import_json(backup_path, mode="merge")
                self.assertEqual(m_stats["items"], 1)
                self.assertEqual(m_stats["skipped_older"], 1)
                self.assertEqual(sb.get_item("inpx:901").status, "read")
                self.assertEqual(sb.get_item("inpx:901").rating, 5)
                self.assertEqual(sb.get_item("inpx:902").status, "read")  # более свежая осталась
                self.assertEqual(sb.get_item("inpx:999").status, "dropped")  # локальная сохранилась
                self.assertEqual(len(sb.get_book_shelf_ids("inpx:901")), 1)

                # Режим overwrite полностью заменяет данные
                o_stats = sb.import_json(backup_path, mode="overwrite")
                self.assertEqual(o_stats["items"], 2)
                self.assertIsNone(sb.get_item("inpx:999"))
                self.assertEqual(sb.get_item("inpx:902").status, "want")

    def test_library_ui_tracker_badges_filters_and_card_controls(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication

        import versto

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as td:
            custom_state_db = os.path.join(td, "user_state.db")
            with (
                patch.object(versto.SettingsController, "load_app_settings", lambda self: None),
                patch.object(versto.UpdatesController, "_ensure_fbc_on_startup", lambda self, *a, **kw: None),
                patch.object(versto.UpdatesController, "_schedule_startup_update_check", lambda self, *a, **kw: None),
            ):
                win = versto.MainWindow()
                try:
                    win.app_settings["user_state_db_path"] = custom_state_db
                    sample_books = [
                        {"id": 1, "libid": "101", "author": "Лукьяненко Сергей", "series": "Дозоры", "serno": "1", "title": "Ночной дозор", "size": 1000, "librate": 5, "date": "2022-01-01", "genres": "sf_fantasy", "file": "1", "ext": "fb2"},
                        {"id": 2, "libid": "102", "author": "Лукьяненко Сергей", "series": "Дозоры", "serno": "2", "title": "Дневной дозор", "size": 2000, "librate": 4, "date": "2022-01-02", "genres": "sf_fantasy", "file": "2", "ext": "fb2"},
                    ]
                    store = win._get_user_state_store()
                    store.set_status(sample_books[0], "read")
                    sh = store.create_shelf("Любимое")
                    store.set_book_shelf(sample_books[1], sh.id, True)
                    win._refresh_library_shelves_filter()
                    win._populate_library_book_tree(sample_books)

                    author_node = win.views.library.lib_book_tree.topLevelItem(0)
                    series_node = author_node.child(0)
                    # Бейдж прогресса серии [1 / 2]
                    self.assertIn("[1 / 2]", series_node.text(0))
                    # Маркер прочитанной книги
                    self.assertIn("✔", series_node.child(0).text(0))

                    # Карточка книги синхронизирована с первой книгой
                    self.assertTrue(win.views.library.lib_tracker_bar.isEnabled())
                    self.assertEqual(win.views.library.lib_tracker_status_combo.currentData(), "read")

                    # Интерактивный рейтинг (клик и повторный клик для сброса)
                    win.views.library.lib_tracker_rating._on_star_clicked(4)
                    self.assertEqual(store.get_item(book_row=sample_books[0]).rating, 4)
                    win.views.library.lib_tracker_rating._on_star_clicked(4)
                    self.assertIsNone(store.get_item(book_row=sample_books[0]).rating)

                    # Фильтр «Непрочитанные» скрывает прочитанную книгу, оставляя 1 том
                    idx_unread = win.views.library.lib_status_filter_combo.findData("unread")
                    win.views.library.lib_status_filter_combo.setCurrentIndex(idx_unread)
                    self.assertEqual(win.views.library.lib_book_tree.topLevelItem(0).child(0).childCount(), 1)
                    self.assertIn("Дневной дозор", win.views.library.lib_book_tree.topLevelItem(0).child(0).child(0).text(0))

                    # Фильтр по полке
                    idx_all = win.views.library.lib_status_filter_combo.findData("all")
                    win.views.library.lib_status_filter_combo.setCurrentIndex(idx_all)
                    idx_sh = win.views.library.lib_shelf_filter_combo.findData(sh.id)
                    win.views.library.lib_shelf_filter_combo.setCurrentIndex(idx_sh)
                    self.assertEqual(win.views.library.lib_book_tree.topLevelItem(0).child(0).childCount(), 1)
                finally:
                    from PyQt6.QtCore import QEvent

                    win._force_quit = True
                    win.close()
                    win.deleteLater()
                    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                    app.processEvents()

    def test_duplicate_shelf_name_raises_integrity_error(self):
        with tempfile.TemporaryDirectory() as td:
            with UserStateStore(os.path.join(td, "user_state.db")) as store:
                store.create_shelf("Фантастика")
                with self.assertRaises(sqlite3.IntegrityError):
                    store.create_shelf("Фантастика")

    def test_migrate_book_key_preserves_state_and_shelves(self):
        with tempfile.TemporaryDirectory() as td:
            with UserStateStore(os.path.join(td, "user_state.db")) as store:
                old_key = "lib:local_1:unsorted/book.fb2"
                new_key = "lib:local_1:Автор/Серия/01. Книга.fb2"
                store.set_status(old_key, "reading", progress_pct=40, now_iso="2026-04-01T10:00:00Z")
                store.set_rating(old_key, 5, now_iso="2026-04-01T10:05:00Z")
                store.set_note(old_key, "Отличная книга", now_iso="2026-04-01T10:06:00Z")
                sh1 = store.create_shelf("Читаю сейчас")
                sh2 = store.create_shelf("Любимое")
                store.set_book_shelf(old_key, sh1.id, True)
                store.set_book_shelf(old_key, sh2.id, True)

                # Успешная миграция переносит статус, рейтинг, заметку, даты и полки
                self.assertTrue(store.migrate_book_key(old_key, new_key))
                self.assertIsNone(store.get_item(old_key))
                migrated = store.get_item(new_key)
                self.assertIsNotNone(migrated)
                self.assertEqual(migrated.status, "reading")
                self.assertEqual(migrated.progress_pct, 40)
                self.assertEqual(migrated.rating, 5)
                self.assertEqual(migrated.user_note, "Отличная книга")
                self.assertEqual(migrated.started_at, "2026-04-01T10:00:00Z")
                self.assertEqual(store.get_book_shelf_ids(new_key), {sh1.id, sh2.id})
                self.assertEqual(store.get_book_shelf_ids(old_key), set())

                # Идемпотентность при одинаковых ключах или отсутствующем старом ключе
                self.assertFalse(store.migrate_book_key(new_key, new_key))
                self.assertFalse(store.migrate_book_key("lib:local_1:missing.fb2", "lib:local_1:other.fb2"))

                # Если новый ключ уже занят — существующий статус dst сохраняется, а полки объединяются
                other_key = "lib:local_1:existing.fb2"
                store.set_status(other_key, "read", now_iso="2026-04-02T12:00:00Z")
                self.assertTrue(store.migrate_book_key(new_key, other_key))
                self.assertIsNone(store.get_item(new_key))
                self.assertEqual(store.get_item(other_key).status, "read")
                self.assertEqual(store.get_book_shelf_ids(other_key), {sh1.id, sh2.id})

    def test_schema_v2_to_v3_migration_preserves_existing_data(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = os.path.join(td, "legacy_v2.db")
            conn = sqlite3.connect(db_path)
            with conn:
                conn.executescript(
                    """
                    CREATE TABLE reading_items (
                        book_key      TEXT PRIMARY KEY,
                        fallback_fp   TEXT,
                        status        TEXT NOT NULL CHECK (status IN ('want', 'reading', 'read', 'dropped')),
                        rating        INTEGER CHECK (rating IS NULL OR (rating BETWEEN 1 AND 5)),
                        progress_pct  INTEGER NOT NULL DEFAULT 0 CHECK (progress_pct BETWEEN 0 AND 100),
                        started_at    TEXT,
                        finished_at   TEXT,
                        user_note     TEXT DEFAULT '',
                        source_device TEXT,
                        updated_at    TEXT NOT NULL
                    );
                    CREATE TABLE shelves (
                        id         INTEGER PRIMARY KEY AUTOINCREMENT,
                        name       TEXT NOT NULL UNIQUE,
                        color_hex  TEXT DEFAULT '#4A90E2',
                        sort_order INTEGER NOT NULL DEFAULT 0
                    );
                    CREATE TABLE book_shelves (
                        book_key TEXT NOT NULL,
                        shelf_id INTEGER NOT NULL REFERENCES shelves(id) ON DELETE CASCADE,
                        PRIMARY KEY (book_key, shelf_id)
                    );
                    CREATE TABLE book_highlights (
                        id            INTEGER PRIMARY KEY AUTOINCREMENT,
                        book_key      TEXT NOT NULL,
                        source_device TEXT NOT NULL,
                        external_uid  TEXT NOT NULL,
                        kind          TEXT NOT NULL CHECK (kind IN ('highlight', 'note', 'bookmark')),
                        quote_text    TEXT NOT NULL DEFAULT '',
                        note_text     TEXT NOT NULL DEFAULT '',
                        chapter       TEXT DEFAULT '',
                        location      TEXT DEFAULT '',
                        progress_pct  INTEGER CHECK (progress_pct IS NULL OR (progress_pct BETWEEN 0 AND 100)),
                        color         TEXT DEFAULT '',
                        created_at    TEXT,
                        updated_at    TEXT NOT NULL,
                        deleted       INTEGER NOT NULL DEFAULT 0,
                        UNIQUE(source_device, external_uid)
                    );
                    CREATE TABLE device_book_links (
                        device_family TEXT NOT NULL,
                        external_id   TEXT NOT NULL,
                        book_key      TEXT NOT NULL,
                        confidence    TEXT NOT NULL DEFAULT 'exact',
                        updated_at    TEXT NOT NULL,
                        PRIMARY KEY (device_family, external_id)
                    );
                    CREATE TABLE sync_cursors (
                        device_id      TEXT PRIMARY KEY,
                        last_synced_at TEXT NOT NULL,
                        last_cursor    TEXT DEFAULT '',
                        stats_json     TEXT DEFAULT '{}'
                    );
                    INSERT INTO reading_items (book_key, fallback_fp, status, rating, progress_pct, updated_at)
                    VALUES ('inpx:42', 'fp:0011223344556677', 'read', 5, 100, '2026-01-01T00:00:00Z');
                    INSERT INTO shelves (id, name, color_hex, sort_order)
                    VALUES (1, 'Классика', '#112233', 0);
                    INSERT INTO book_shelves (book_key, shelf_id) VALUES ('inpx:42', 1);
                    INSERT INTO book_highlights (book_key, source_device, external_uid, kind, quote_text, updated_at, deleted)
                    VALUES
                        ('inpx:42', 'kobo:1', 'u1', 'highlight', 'Цитата', '2026-01-01T00:00:00Z', 0),
                        ('inpx:99', 'kobo:1', 'u2', 'highlight', 'Удалённая', '2026-01-01T00:00:00Z', 1);
                    INSERT INTO device_book_links (device_family, external_id, book_key, confidence, updated_at)
                    VALUES ('kobo', 'ext:42', 'inpx:42', 'exact', '2026-01-01T00:00:00Z');
                    PRAGMA user_version = 2;
                    """
                )
            conn.close()

            with UserStateStore(db_path) as store:
                self.assertEqual(store.get_schema_version(), USER_STATE_SCHEMA_VERSION)
                self.assertEqual(store.get_schema_version(), 3)
                # Существующие данные v2 сохранены
                item = store.get_item("inpx:42")
                self.assertIsNotNone(item)
                self.assertEqual(item.status, "read")
                self.assertEqual(item.rating, 5)
                self.assertEqual([s.name for s in store.list_shelves()], ["Классика"])
                self.assertEqual(store.get_book_shelf_ids("inpx:42"), {1})
                self.assertIsNotNone(store.get_device_book_link("kobo", "ext:42"))
                # Кэш активных цитат учитывает deleted = 0
                self.assertTrue(store.has_highlights("inpx:42"))
                self.assertFalse(store.has_highlights("inpx:99"))
                self.assertEqual(store.get_books_with_highlights(), {"inpx:42"})
                # Новые таблицы и индексы v3 созданы
                tables = {
                    r[0]
                    for r in store._conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                }
                self.assertIn("smart_shelves", tables)
                self.assertIn("device_inventory", tables)
                indexes = {
                    r[0]
                    for r in store._conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
                }
                self.assertIn("idx_device_inventory_match_key", indexes)
                self.assertIn("idx_highlights_active_book_key", indexes)

    def test_smart_shelves_crud_validation_and_persistence(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = os.path.join(td, "user_state.db")
            rules_dict = {
                "match": "all",
                "conditions": [
                    {"field": "series", "op": "contains", "value": "Дозоры"},
                    {"field": "status", "op": "not_in", "value": ["read", "dropped"]},
                ],
            }
            with UserStateStore(db_path) as store:
                s1 = store.create_smart_shelf(
                    "Непрочитанное в Дозорах",
                    rules=rules_dict,
                    scope=["inpx", "local", "INVALID", "inpx"],
                    color_hex="#ff5500",
                    sort_by="series",
                    max_items=9999,
                    now_iso="2026-06-01T10:00:00Z",
                )
                self.assertEqual(s1.name, "Непрочитанное в Дозорах")
                self.assertEqual(s1.color_hex, "#FF5500")
                self.assertEqual(json.loads(s1.scope_json), ["inpx", "local"])
                self.assertEqual(s1.sort_by, "series")
                self.assertEqual(s1.max_items, MAX_SMART_SHELF_ITEMS_LIMIT)
                self.assertEqual(json.loads(s1.rules_json), rules_dict)

                # Дубликат имени вызывает IntegrityError
                with self.assertRaises(sqlite3.IntegrityError):
                    store.create_smart_shelf("Непрочитанное в Дозорах")

                # Невалидные входные данные
                with self.assertRaises(ValueError):
                    store.create_smart_shelf("   ")
                with self.assertRaises(ValueError):
                    store.create_smart_shelf("Bad JSON", rules="{not-json")

                # Нормализация невалидных color/sort/scope/max_items
                s2 = store.create_smart_shelf(
                    "Короткие статьи",
                    rules={"match": "any", "conditions": [{"field": "reading_minutes", "op": "lte", "value": 15}]},
                    scope=["unknown"],
                    color_hex="bad",
                    sort_by="unknown_sort",
                    max_items=-5,
                    now_iso="2026-06-01T11:00:00Z",
                )
                self.assertEqual(s2.color_hex, DEFAULT_SMART_SHELF_COLOR)
                self.assertEqual(s2.sort_by, DEFAULT_SMART_SHELF_SORT)
                self.assertEqual(json.loads(s2.scope_json), ["inpx", "local", "online"])
                self.assertEqual(s2.max_items, 1)

                # Обновление
                upd = store.update_smart_shelf(
                    s1.id,
                    name="Дозоры (непрочитанное)",
                    sort_by="rating_desc",
                    max_items=50,
                    now_iso="2026-06-02T12:00:00Z",
                )
                self.assertEqual(upd.name, "Дозоры (непрочитанное)")
                self.assertEqual(upd.sort_by, "rating_desc")
                self.assertEqual(upd.max_items, 50)
                self.assertEqual(upd.updated_at, "2026-06-02T12:00:00Z")
                with self.assertRaises(KeyError):
                    store.update_smart_shelf(999999, name="Нет такой")

            # Проверка персистентности после переоткрытия БД
            with UserStateStore(db_path) as store2:
                listed = store2.list_smart_shelves()
                self.assertEqual([s.name for s in listed], ["Дозоры (непрочитанное)", "Короткие статьи"])
                fetched = store2.get_smart_shelf(listed[0].id)
                self.assertIsNotNone(fetched)
                self.assertEqual(fetched.max_items, 50)
                self.assertTrue(store2.delete_smart_shelf(listed[0].id))
                self.assertFalse(store2.delete_smart_shelf(listed[0].id))
                self.assertEqual([s.name for s in store2.list_smart_shelves()], ["Короткие статьи"])

    def test_highlights_cache_consistency(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = os.path.join(td, "user_state.db")
            book_row = {"libid": "555", "author": "Лем Станислав", "title": "Солярис"}
            fp = make_fallback_fp(book_row["author"], book_row["title"])

            with UserStateStore(db_path) as store:
                self.assertFalse(store.has_highlights(book_row))
                self.assertEqual(store.get_books_with_highlights(), set())

                ins, upd = store.upsert_highlights([
                    BookHighlight(
                        id=None,
                        book_key="inpx:555",
                        source_device="kobo:1",
                        external_uid="hl-1",
                        quote_text="Человеку нужен человек",
                        updated_at="2026-06-01T10:00:00Z",
                    ),
                    BookHighlight(
                        id=None,
                        book_key=fp,
                        source_device="kobo:1",
                        external_uid="hl-2",
                        quote_text="Удалённая цитата",
                        updated_at="2026-06-01T10:00:00Z",
                        deleted=True,
                    ),
                ])
                self.assertEqual((ins, upd), (2, 0))
                self.assertTrue(store.has_highlights(book_row))
                self.assertTrue(store.has_highlights("inpx:555"))
                self.assertEqual(store.get_books_with_highlights(), {"inpx:555"})

                # Миграция ключа обновляет кэш цитат
                self.assertTrue(store.migrate_book_key("inpx:555", "lib:local_1:solaris.fb2"))
                self.assertFalse(store.has_highlights("inpx:555"))
                self.assertTrue(store.has_highlights("lib:local_1:solaris.fb2"))

                # Мягкое удаление последней цитаты убирает книгу из кэша
                hls = store.get_highlights("lib:local_1:solaris.fb2")
                self.assertEqual(len(hls), 1)
                self.assertTrue(store.delete_highlight(hls[0].id))
                self.assertFalse(store.has_highlights("lib:local_1:solaris.fb2"))
                self.assertEqual(store.get_books_with_highlights(), set())

    def test_device_inventory_crud_union_and_persistence(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = os.path.join(td, "user_state.db")
            with UserStateStore(db_path) as store:
                self.assertEqual(store.get_device_inventory_keys(), set())
                self.assertEqual(store.list_device_inventory_devices(), [])

                cnt1 = store.replace_device_inventory(
                    "kobo:/Volumes/KOBOeReader",
                    "Kobo Libra",
                    ["fp:aaa", "fp:bbb", "fp:aaa", "  "],
                    now_iso="2026-06-10T10:00:00Z",
                )
                self.assertEqual(cnt1, 2)
                cnt2 = store.replace_device_inventory(
                    "kindle:/Volumes/Kindle",
                    "Kindle Paperwhite",
                    ["fp:bbb", "fp:ccc"],
                    now_iso="2026-06-11T12:00:00Z",
                )
                self.assertEqual(cnt2, 2)
                self.assertEqual(store.get_device_inventory_keys(), {"fp:aaa", "fp:bbb", "fp:ccc"})
                self.assertEqual(store.get_device_inventory_keys("kobo:/Volumes/KOBOeReader"), {"fp:aaa", "fp:bbb"})

                devs = store.list_device_inventory_devices()
                self.assertEqual(len(devs), 2)
                self.assertEqual(devs[0].device_id, "kindle:/Volumes/Kindle")
                self.assertEqual(devs[0].device_name, "Kindle Paperwhite")
                self.assertEqual(devs[0].keys_count, 2)

                # device_inventory не попадает в переносимый JSON-бэкап
                exported = store.export_to_dict()
                self.assertNotIn("device_inventory", exported)

                # Атомарная замена инвентаря одного устройства
                store.replace_device_inventory(
                    "kobo:/Volumes/KOBOeReader",
                    "Kobo Libra",
                    ["fp:ddd"],
                    now_iso="2026-06-12T08:00:00Z",
                )
                self.assertEqual(store.get_device_inventory_keys(), {"fp:bbb", "fp:ccc", "fp:ddd"})

            # Проверка персистентности после переоткрытия
            with UserStateStore(db_path) as store2:
                self.assertEqual(store2.get_device_inventory_keys(), {"fp:bbb", "fp:ccc", "fp:ddd"})
                removed = store2.clear_device_inventory("kindle:/Volumes/Kindle")
                self.assertEqual(removed, 2)
                self.assertEqual(store2.get_device_inventory_keys(), {"fp:ddd"})
                removed_all = store2.clear_device_inventory()
                self.assertEqual(removed_all, 1)
                self.assertEqual(store2.get_device_inventory_keys(), set())

    def test_json_backup_v3_smart_shelves_and_v2_backward_compat(self):
        with tempfile.TemporaryDirectory() as td:
            db_a = os.path.join(td, "a.db")
            db_b = os.path.join(td, "b.db")
            backup_path = os.path.join(td, "backup_v3.json")

            with UserStateStore(db_a) as sa:
                sa.create_smart_shelf(
                    "С цитатами",
                    rules={"match": "all", "conditions": [{"field": "has_highlights", "op": "is_true"}]},
                    color_hex="#22AA66",
                    sort_by="updated_desc",
                    max_items=120,
                    now_iso="2026-06-10T10:00:00Z",
                )
                sa.create_smart_shelf(
                    "Комиксы не на ридере",
                    rules={
                        "match": "all",
                        "conditions": [
                            {"field": "format", "op": "in", "value": ["cbz", "cbr"]},
                            {"field": "on_reader", "op": "is_false"},
                        ],
                    },
                    now_iso="2026-06-05T10:00:00Z",
                )
                sa.upsert_highlights([
                    BookHighlight(
                        id=None,
                        book_key="inpx:777",
                        source_device="kobo:1",
                        external_uid="hl-777",
                        quote_text="Цитата",
                        updated_at="2026-06-10T10:00:00Z",
                    )
                ])
                payload = sa.export_to_dict()
                self.assertEqual(payload["backup_version"], USER_STATE_BACKUP_VERSION)
                self.assertEqual(len(payload["smart_shelves"]), 2)
                exp_stats = sa.export_json(backup_path)
                self.assertEqual(exp_stats["smart_shelves"], 2)

            with UserStateStore(db_b) as sb:
                # Локальная «С цитатами» старше -> обновится; «Комиксы не на ридере» новее -> сохранится
                sb.create_smart_shelf("С цитатами", max_items=10, now_iso="2026-06-01T00:00:00Z")
                sb.create_smart_shelf("Комиксы не на ридере", max_items=33, now_iso="2026-06-20T00:00:00Z")
                sb.create_smart_shelf("Локальная", max_items=40, now_iso="2026-06-01T00:00:00Z")

                m_stats = sb.import_json(backup_path, mode="merge")
                self.assertEqual(m_stats["smart_shelves"], 1)
                by_name = {s.name: s for s in sb.list_smart_shelves()}
                self.assertEqual(by_name["С цитатами"].max_items, 120)
                self.assertEqual(by_name["Комиксы не на ридере"].max_items, 33)
                self.assertIn("Локальная", by_name)
                # Кэш цитат синхронизирован после импорта
                self.assertTrue(sb.has_highlights("inpx:777"))

                # Режим overwrite полностью заменяет smart_shelves
                o_stats = sb.import_json(backup_path, mode="overwrite")
                self.assertEqual(o_stats["smart_shelves"], 2)
                self.assertEqual(
                    {s.name for s in sb.list_smart_shelves()},
                    {"С цитатами", "Комиксы не на ридере"},
                )

                # Обратная совместимость: импорт старого v2-бэкапа без ключа smart_shelves
                v2_payload = {
                    "backup_version": 2,
                    "schema_version": 2,
                    "reading_items": [
                        {"book_key": "inpx:1001", "status": "want", "updated_at": "2026-06-01T00:00:00Z"}
                    ],
                    "shelves": [],
                    "book_shelves": [],
                    "book_highlights": [],
                    "device_book_links": [],
                }
                v2_stats = sb.import_from_dict(v2_payload, mode="merge")
                self.assertEqual(v2_stats["items"], 1)
                self.assertEqual(v2_stats["smart_shelves"], 0)
                self.assertEqual(len(sb.list_smart_shelves()), 2)


if __name__ == "__main__":
    unittest.main()
