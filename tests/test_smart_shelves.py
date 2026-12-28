"""Юнит-тесты движка правил, пресетов и вычисления умных полок (core/smart_shelves.py)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
import zipfile

from core.inpx_library import InpxLibraryIndex
from core.online_libraries.models import (
    MEDIA_TYPE_COMIC,
    MEDIA_TYPE_TEXT,
    PROVIDER_LITRES,
    PROVIDER_LOCAL_FOLDER,
    LibrarySourceConfig,
    RemoteBook,
)
from core.online_libraries.storage import OnlineLibraryCatalogIndex
from core.smart_shelves import (
    SMART_SHELF_PRESETS,
    build_book_match_keys,
    build_reader_item_match_keys,
    create_smart_shelf_from_preset,
    evaluate_smart_shelf,
    parse_smart_shelf_rules,
)
from core.user_state import BookHighlight, UserStateStore
from core.web_articles.models import WEB_ARTICLES_INDEX_FILE, WEB_ARTICLES_SOURCE_ID

INP_SEP = "\x04"


def _make_inp_row(author, title, series="", serno="", file_stem="1", libid="100", ext="fb2", lang="ru", genres="sf:"):
    return INP_SEP.join([
        author, genres, title, series, serno, file_stem, "250000", libid,
        "0", ext, "2024-01-01", lang, "4", "",
    ])


def _build_inpx(inpx_path: str, lines: list[str]) -> None:
    with zipfile.ZipFile(inpx_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("collection.info", "TestLib\r\n")
        zf.writestr("fb2-001.inp", ("\r\n".join(lines) + "\r\n").encode("utf-8"))


class TestSmartShelvesEngine(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.td = self._tmp.name
        self.state_db = os.path.join(self.td, "user_state.db")
        self.inpx_path = os.path.join(self.td, "lib.inpx")
        self.inpx_db = os.path.join(self.td, "library_cache.sqlite")
        self.online_db = os.path.join(self.td, "online_catalog.sqlite")
        self.comics_dir = os.path.join(self.td, "comics")
        self.web_dir = os.path.join(self.td, "web_articles")
        os.makedirs(self.comics_dir, exist_ok=True)
        os.makedirs(self.web_dir, exist_ok=True)

        _build_inpx(
            self.inpx_path,
            [
                _make_inp_row("Лукьяненко,Сергей:", "Ночной дозор", "Дозоры", "1", "101", libid="5001", genres="sf_fantasy:"),
                _make_inp_row("Лукьяненко,Сергей:", "Дневной дозор", "Дозоры", "2", "102", libid="5002", genres="sf_fantasy:"),
                _make_inp_row("Лукьяненко,Сергей:", "Сумеречный дозор", "Дозоры", "3", "103", libid="5003", genres="sf_fantasy:"),
                _make_inp_row("Лем,Станислав:", "Солярис", "", "", "104", libid="5004", lang="ru", genres="sf:"),
            ],
        )
        self.inpx = InpxLibraryIndex(self.inpx_db)
        self.inpx.build_index(self.inpx_path)

        self.online = OnlineLibraryCatalogIndex(self.online_db)
        self.source_configs = [
            LibrarySourceConfig(
                source_id="local_comics",
                provider_type=PROVIDER_LOCAL_FOLDER,
                name="Комиксы",
                custom_dir=self.comics_dir,
                include_media_types=(MEDIA_TYPE_TEXT, MEDIA_TYPE_COMIC),
            ),
            LibrarySourceConfig(
                source_id=WEB_ARTICLES_SOURCE_ID,
                provider_type=PROVIDER_LOCAL_FOLDER,
                name="Веб-клиппер",
                custom_dir=self.web_dir,
                include_media_types=(MEDIA_TYPE_TEXT,),
            ),
            LibrarySourceConfig(
                source_id="litres_1",
                provider_type=PROVIDER_LITRES,
                name="Литрес",
                include_media_types=(MEDIA_TYPE_TEXT,),
            ),
        ]

        # Заполняем articles_index.json для Веб-клиппера
        with open(os.path.join(self.web_dir, WEB_ARTICLES_INDEX_FILE), "w", encoding="utf-8") as fh:
            json.dump(
                [
                    {"filename": "fast_note.fb2", "title": "Короткая заметка", "reading_minutes": 7},
                    {"filename": "deep_dive.fb2", "title": "Длинный лонгрид", "reading_minutes": 35},
                ],
                fh,
                ensure_ascii=False,
            )

        self.online.upsert_books(
            "local_comics",
            [
                RemoteBook(
                    source_id="local_comics",
                    remote_id="c1",
                    title="Watchmen",
                    authors=("Alan Moore",),
                    media_type=MEDIA_TYPE_COMIC,
                    available_formats=("cbz",),
                    local_path=os.path.join(self.comics_dir, "Alan Moore - Watchmen.cbz"),
                    local_format="cbz",
                    local_size=120_000_000,
                ),
                RemoteBook(
                    source_id="local_comics",
                    remote_id="c2",
                    title="Sandman Vol 1",
                    authors=("Neil Gaiman",),
                    media_type=MEDIA_TYPE_COMIC,
                    available_formats=("cbr",),
                    local_path=os.path.join(self.comics_dir, "Neil Gaiman - Sandman Vol 1.cbr"),
                    local_format="cbr",
                    local_size=80_000_000,
                ),
            ],
        )
        self.online.upsert_books(
            WEB_ARTICLES_SOURCE_ID,
            [
                RemoteBook(
                    source_id=WEB_ARTICLES_SOURCE_ID,
                    remote_id="a1",
                    title="Короткая заметка",
                    authors=("habr.com",),
                    media_type=MEDIA_TYPE_TEXT,
                    available_formats=("fb2",),
                    local_path=os.path.join(self.web_dir, "fast_note.fb2"),
                    local_format="fb2",
                    local_size=12_000,
                ),
                RemoteBook(
                    source_id=WEB_ARTICLES_SOURCE_ID,
                    remote_id="a2",
                    title="Длинный лонгрид",
                    authors=("habr.com",),
                    media_type=MEDIA_TYPE_TEXT,
                    available_formats=("fb2",),
                    local_path=os.path.join(self.web_dir, "deep_dive.fb2"),
                    local_format="fb2",
                    local_size=95_000,
                ),
            ],
        )
        self.online.upsert_books(
            "litres_1",
            [
                RemoteBook(
                    source_id="litres_1",
                    remote_id="cloud_1",
                    title="Облачная книга",
                    authors=("Автор Облака",),
                    series="Дозоры",
                    series_index="4",
                    media_type=MEDIA_TYPE_TEXT,
                    available_formats=("fb2", "epub"),
                    local_path="",
                ),
            ],
        )

        self.store = UserStateStore(self.state_db)

    def tearDown(self):
        self.store.close()
        self.inpx.close()
        self._tmp.cleanup()

    def test_unread_in_series_across_inpx_and_online(self):
        self.store.set_status("inpx:5001", "read", now_iso="2026-06-01T10:00:00Z")
        self.store.set_status("inpx:5002", "reading", progress_pct=40, now_iso="2026-06-02T10:00:00Z")
        # inpx:5003 без статуса (unread), litres_1:cloud_1 без статуса (unread)

        shelf = self.store.create_smart_shelf(
            "Непрочитанное в Дозорах",
            rules={
                "match": "all",
                "conditions": [
                    {"field": "series", "op": "contains", "value": "Дозоры"},
                    {"field": "status", "op": "eq", "value": "unread"},
                ],
            },
            scope=["inpx", "local", "online"],
            sort_by="series",
        )
        res = evaluate_smart_shelf(
            shelf,
            self.store,
            inpx_index=self.inpx,
            online_catalog_index=self.online,
            source_configs=self.source_configs,
        )
        self.assertEqual([it.title for it in res.items], ["Дневной дозор", "Сумеречный дозор", "Облачная книга"])
        # OPDS-словарь корректно собирается для INPX и для RemoteBook
        opds_inpx = res.items[0].to_opds_book_dict()
        self.assertEqual(opds_inpx.get("libid"), "5002")
        opds_online = res.items[2].to_opds_book_dict()
        self.assertIn("_local_rowid", opds_online)
        self.assertIn("_remote_book", opds_online)

    def test_comics_not_on_reader_live_and_disconnected_snapshot(self):
        shelf = create_smart_shelf_from_preset(self.store, "comics_not_on_reader")

        # 1. Нет ни подключённого ридера, ни снимка -> оба комикса не на ридере, inventory_source='none'
        res_none = evaluate_smart_shelf(
            shelf,
            self.store,
            inpx_index=self.inpx,
            online_catalog_index=self.online,
            source_configs=self.source_configs,
        )
        self.assertEqual(res_none.inventory_source, "none")
        self.assertEqual({it.title for it in res_none.items}, {"Watchmen", "Sandman Vol 1"})

        # 2. Сохраняем снимок инвентаря: Watchmen есть на ридере (по имени файла)
        watchmen_keys = build_reader_item_match_keys(filename="Alan Moore - Watchmen.cbz")
        self.store.replace_device_inventory("kobo:1", "Kobo Elipsa", watchmen_keys, now_iso="2026-06-10T10:00:00Z")

        # Ридер отключён (live_reader_keys=None) -> используется снимок из user_state.db
        res_snap = evaluate_smart_shelf(
            shelf,
            self.store,
            inpx_index=self.inpx,
            online_catalog_index=self.online,
            source_configs=self.source_configs,
            live_reader_keys=None,
        )
        self.assertEqual(res_snap.inventory_source, "snapshot")
        self.assertEqual([it.title for it in res_snap.items], ["Sandman Vol 1"])

        # 3. Ридер подключён (live_reader_keys задан): на живом ридере только Sandman
        sandman_keys = build_reader_item_match_keys(filename="Neil Gaiman - Sandman Vol 1.cbr")
        res_live = evaluate_smart_shelf(
            shelf,
            self.store,
            inpx_index=self.inpx,
            online_catalog_index=self.online,
            source_configs=self.source_configs,
            live_reader_keys=sandman_keys,
        )
        self.assertEqual(res_live.inventory_source, "live")
        self.assertEqual([it.title for it in res_live.items], ["Watchmen"])

    def test_short_articles_reading_minutes_excludes_novels(self):
        shelf = create_smart_shelf_from_preset(self.store, "short_articles")
        res = evaluate_smart_shelf(
            shelf,
            self.store,
            inpx_index=self.inpx,
            online_catalog_index=self.online,
            source_configs=self.source_configs,
        )
        self.assertEqual([it.title for it in res.items], ["Короткая заметка"])
        self.assertEqual(res.items[0].reading_minutes, 7)

        # Даже без условия is_web_article книги с reading_minutes=None НЕ проходят reading_minutes <= 15
        shelf_raw = self.store.create_smart_shelf(
            "Только <= 15 мин",
            rules={"match": "all", "conditions": [{"field": "reading_minutes", "op": "lte", "value": 15}]},
            scope=["inpx", "local", "online"],
        )
        res_raw = evaluate_smart_shelf(
            shelf_raw,
            self.store,
            inpx_index=self.inpx,
            online_catalog_index=self.online,
            source_configs=self.source_configs,
        )
        self.assertEqual([it.title for it in res_raw.items], ["Короткая заметка"])

    def test_with_highlights_fast_path_and_soft_delete(self):
        self.store.upsert_highlights([
            BookHighlight(
                id=None,
                book_key="inpx:5004",
                source_device="kobo:1",
                external_uid="hl-solaris",
                quote_text="Человеку нужен человек",
                updated_at="2026-06-05T10:00:00Z",
            ),
            BookHighlight(
                id=None,
                book_key="lib:local_comics:c1",
                source_device="kobo:1",
                external_uid="hl-watchmen",
                quote_text="Who watches the Watchmen?",
                updated_at="2026-06-06T10:00:00Z",
            ),
            BookHighlight(
                id=None,
                book_key="inpx:5001",
                source_device="kobo:1",
                external_uid="hl-deleted",
                quote_text="Удалённая цитата",
                updated_at="2026-06-07T10:00:00Z",
                deleted=True,
            ),
        ])
        shelf = create_smart_shelf_from_preset(self.store, "with_highlights")
        res = evaluate_smart_shelf(
            shelf,
            self.store,
            inpx_index=self.inpx,
            online_catalog_index=self.online,
            source_configs=self.source_configs,
        )
        self.assertEqual({it.title for it in res.items}, {"Солярис", "Watchmen"})

    def test_any_match_manual_shelf_rating_note_sorting_and_truncation(self):
        self.store.set_rating("inpx:5004", 5, now_iso="2026-06-10T10:00:00Z")
        self.store.set_note("inpx:5002", "Важная заметка", now_iso="2026-06-09T10:00:00Z")
        sh = self.store.create_shelf("Отпуск")
        self.store.set_book_shelf("inpx:5003", sh.id, True)

        # match='any': рейтинг >= 5 ИЛИ есть заметка ИЛИ на ручной полке «Отпуск»
        smart = self.store.create_smart_shelf(
            "Подборка OR",
            rules={
                "match": "any",
                "conditions": [
                    {"field": "rating", "op": "gte", "value": 5},
                    {"field": "has_note", "op": "is_true"},
                    {"field": "shelf", "op": "eq", "value": "Отпуск"},
                ],
            },
            scope=["inpx"],
            sort_by="rating_desc",
            max_items=2,
        )
        res = evaluate_smart_shelf(smart, self.store, inpx_index=self.inpx)
        self.assertEqual(res.total_matched, 3)
        self.assertTrue(res.truncated)
        self.assertEqual(len(res.items), 2)
        # Первый элемент — Солярис с рейтингом 5
        self.assertEqual(res.items[0].title, "Солярис")
        self.assertEqual(res.items[0].rating, 5)

    def test_match_keys_and_presets_creation(self):
        bkeys = build_book_match_keys(
            book_key="inpx:5004",
            author="Лем Станислав",
            title="Солярис",
            filename="Лем Станислав - Солярис.fb2",
        )
        rkeys = build_reader_item_match_keys(filename="Лем Станислав - Солярис.kepub.epub")
        self.assertTrue(bool(bkeys & rkeys))

        # Все встроенные пресеты валидно создаются и парсятся
        for preset in SMART_SHELF_PRESETS:
            created = create_smart_shelf_from_preset(self.store, preset.preset_id)
            ruleset = parse_smart_shelf_rules(created.rules_json)
            self.assertGreaterEqual(len(ruleset.conditions), 1)

        with self.assertRaises(KeyError):
            create_smart_shelf_from_preset(self.store, "nonexistent_preset")

    def test_smart_shelves_and_library_localization_keys(self):
        from core.i18n import LOCALE, init_locale, tr

        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        locales_dir = os.path.join(project_root, "locales")

        prev_state = (
            LOCALE.locales_dir,
            LOCALE.bundled_dir,
            LOCALE.lang_code,
            LOCALE.strings,
            LOCALE.fallback,
        )
        try:
            init_locale(locales_dir, locales_dir)

            LOCALE.set_language("ru")
            ru_tab = tr("smart_shelves.tab_title")
            ru_sel = tr("library.selected_count", count=3)
            self.assertNotEqual(ru_tab, "smart_shelves.tab_title")
            self.assertEqual(ru_tab, "Умная полка")
            self.assertNotEqual(ru_sel, "library.selected_count")
            self.assertEqual(ru_sel, "Выбрано: 3")

            LOCALE.set_language("en")
            en_tab = tr("smart_shelves.tab_title")
            en_sel = tr("library.selected_count", count=3)
            self.assertNotEqual(en_tab, "smart_shelves.tab_title")
            self.assertEqual(en_tab, "Smart Shelf")
            self.assertNotEqual(en_sel, "library.selected_count")
            self.assertEqual(en_sel, "Selected: 3")
        finally:
            (
                LOCALE.locales_dir,
                LOCALE.bundled_dir,
                LOCALE.lang_code,
                LOCALE.strings,
                LOCALE.fallback,
            ) = prev_state


if __name__ == "__main__":
    unittest.main()
