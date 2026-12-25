"""Тесты Этапа 5: интеграция умных полок в OPDS (/opds/shelves) и веб-полку (/libraries)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET

from core.i18n import LOCALE, init_locale
from core.lan_server import LanDeliveryServer
from core.online_libraries import (
    PROVIDER_LOCAL_FOLDER,
    LibrarySourceConfig,
    OnlineLibraryCatalogIndex,
    RemoteBook,
)
from core.smart_shelves import build_reader_item_match_keys
from core.user_state import UserStateStore
from tests.test_lan_server import _dispatch_http


class TestLanSmartShelves(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        locales_dir = os.path.join(project_root, "locales")
        init_locale(locales_dir, locales_dir)
        LOCALE.set_language("ru")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

        self.store = UserStateStore(os.path.join(self._tmp.name, "user_state.db"))
        self.addCleanup(self.store.close)

        self.catalog = OnlineLibraryCatalogIndex(os.path.join(self._tmp.name, "online_cache.sqlite"))

        books_dir = os.path.join(self._tmp.name, "books")
        os.makedirs(books_dir, exist_ok=True)
        self.f_dune = os.path.join(books_dir, "Dune.epub")
        self.f_found = os.path.join(books_dir, "Foundation.epub")
        self.f_solaris = os.path.join(books_dir, "Solaris.epub")
        for fp, payload in (
            (self.f_dune, b"EPUB-DUNE"),
            (self.f_found, b"EPUB-FOUND"),
            (self.f_solaris, b"EPUB-SOLARIS"),
        ):
            with open(fp, "wb") as fh:
                fh.write(payload)

        self.src_cfg = LibrarySourceConfig(
            source_id="local_1",
            provider_type=PROVIDER_LOCAL_FOLDER,
            name="Домашняя папка",
            custom_dir=books_dir,
        )
        self.catalog.upsert_books(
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
                    local_path=self.f_dune,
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
                    local_path=self.f_found,
                    local_format="epub",
                ),
                RemoteBook(
                    source_id="local_1",
                    remote_id="b3",
                    title="Солярис",
                    authors=("Станислав Лем",),
                    available_formats=("epub",),
                    local_path=self.f_solaris,
                    local_format="epub",
                ),
            ],
        )

        # Умная полка «Не на ридере»
        self.smart_not_on_reader = self.store.create_smart_shelf(
            name="Не на ридере",
            rules=json.dumps({"match": "all", "conditions": [{"field": "on_reader", "op": "is_false"}]}),
            sort_by="title",
        )
        # Снимок инвентаря: «Дюна» на ридере
        self.dune_keys = build_reader_item_match_keys(filename="Dune.epub")
        self.found_keys = build_reader_item_match_keys(filename="Foundation.epub")
        self.store.replace_device_inventory("mtp:k1", "Kindle", self.dune_keys)

        self.live_keys: frozenset[str] | None = None

        self.srv = LanDeliveryServer(
            app_name="VerstoTest",
            auth_mode="none",
            lan_only=True,
            user_state_store=self.store,
            online_catalog_index=self.catalog,
            local_folder_sources=[self.src_cfg],
            opds_enabled=True,
            opds_page_size=5,
            live_reader_keys_provider=lambda: self.live_keys,
        )

    def test_opds_shelves_lists_smart_shelves_and_serves_acquisition_feed(self):
        status, headers, raw = _dispatch_http(self.srv, "GET", "/opds/shelves")
        self.assertEqual(status, 200)
        self.assertIn("application/atom+xml", headers.get("Content-Type", ""))

        root = ET.fromstring(raw)
        entries = root.findall("{*}entry")
        hrefs = [
            link.attrib.get("href", "")
            for entry in entries
            for link in entry.findall("{*}link")
        ]
        smart_href = f"/opds/shelves/smart/{self.smart_not_on_reader.id}"
        self.assertIn(smart_href, hrefs)

        # 1. Ридер отключён -> используется снимок (Дюна на ридере -> остаются Основание и Солярис)
        st2, headers2, raw2 = _dispatch_http(self.srv, "GET", smart_href)
        self.assertEqual(st2, 200)
        self.assertIn("application/atom+xml", headers2.get("Content-Type", ""))
        feed2 = ET.fromstring(raw2)
        titles_snap = [
            (e.findtext("{*}title", default="") or "").strip()
            for e in feed2.findall("{*}entry")
        ]
        self.assertEqual(titles_snap, ["Основание", "Солярис"])

        # 2. Ридер подключён -> live-ключи (Дюна + Основание на ридере -> остаётся только Солярис)
        self.live_keys = self.dune_keys | self.found_keys
        st3, _hdr3, raw3 = _dispatch_http(self.srv, "GET", smart_href)
        self.assertEqual(st3, 200)
        feed3 = ET.fromstring(raw3)
        titles_live = [
            (e.findtext("{*}title", default="") or "").strip()
            for e in feed3.findall("{*}entry")
        ]
        self.assertEqual(titles_live, ["Солярис"])

        # 3. Несуществующая умная полка -> 404
        st404, _hdr404, _raw404 = _dispatch_http(self.srv, "GET", "/opds/shelves/smart/99999")
        self.assertEqual(st404, 404)

    def test_web_shelf_libraries_renders_smart_shelf_pills_and_filters(self):
        # 1. Общая страница /libraries содержит пилюлю умной полки
        st, headers, raw = _dispatch_http(self.srv, "GET", "/libraries")
        self.assertEqual(st, 200)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        html_all = raw.decode("utf-8")
        self.assertIn(f"/libraries?smart={self.smart_not_on_reader.id}", html_all)
        self.assertIn("✦ Не на ридере", html_all)
        self.assertIn("Дюна", html_all)

        # 2. Фильтр по умной полке /libraries?smart=<id>: Дюна скрыта (по снимку на ридере)
        st2, _hdr2, raw2 = _dispatch_http(self.srv, "GET", f"/libraries?smart={self.smart_not_on_reader.id}")
        self.assertEqual(st2, 200)
        html_smart = raw2.decode("utf-8")
        self.assertNotIn("Дюна", html_smart)
        self.assertIn("Основание", html_smart)
        self.assertIn("Солярис", html_smart)
        self.assertIn(f'<input type="hidden" name="smart" value="{self.smart_not_on_reader.id}">', html_smart)

        # 3. Поиск внутри умной полки ?smart=<id>&q=Солярис
        st3, _hdr3, raw3 = _dispatch_http(
            self.srv,
            "GET",
            f"/libraries?smart={self.smart_not_on_reader.id}&q=%D0%A1%D0%BE%D0%BB%D1%8F%D1%80%D0%B8%D1%81",
        )
        self.assertEqual(st3, 200)
        html_q = raw3.decode("utf-8")
        self.assertIn("Солярис", html_q)
        self.assertNotIn("Основание", html_q)

        # 4. Несуществующая умная полка -> 404
        st404, _hdr404, _raw404 = _dispatch_http(self.srv, "GET", "/libraries?smart=99999")
        self.assertEqual(st404, 404)


if __name__ == "__main__":
    unittest.main()
