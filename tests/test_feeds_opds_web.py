"""Оффлайн-тесты интеграции выпусков «Периодики» в OPDS и веб-полку (Этап 5)."""

from __future__ import annotations

import io
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET
from types import SimpleNamespace

from core.lan_server import LanDeliveryServer, _LanRequestHandler
from core.user_state import UserStateStore


def _dispatch_in_memory(server: LanDeliveryServer, path: str, *, method: str = "GET") -> tuple[int, dict[str, str], bytes]:
    """Выполняет HTTP-запрос через _LanRequestHandler без открытия реального TCP-сокета."""
    raw_req = f"{method} {path} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n".encode()
    buf_out = io.BytesIO()

    class _FakeSocket:
        def makefile(self, mode: str, *_args, **_kwargs):
            if "r" in mode:
                return io.BytesIO(raw_req)
            return buf_out

        def sendall(self, data: bytes) -> None:
            buf_out.write(data)

        def settimeout(self, _timeout) -> None:
            pass

        def close(self) -> None:
            pass

    fake_srv = SimpleNamespace(owner=server)
    _LanRequestHandler(_FakeSocket(), ("127.0.0.1", 54321), fake_srv)

    raw_resp = buf_out.getvalue()
    head_bytes, _, body = raw_resp.partition(b"\r\n\r\n")
    head_lines = head_bytes.decode("iso-8859-1", errors="replace").split("\r\n")
    status = int(head_lines[0].split(" ", 2)[1])
    headers: dict[str, str] = {}
    for line in head_lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    return status, headers, body


class TestFeedsOpdsAndWebShelf(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmp.name, "user_state.db")
        self.store = UserStateStore(self.db_path)

        self.digest_fb2 = os.path.join(self._tmp.name, "morning_digest.fb2")
        with open(self.digest_fb2, "wb") as fh:
            fh.write(
                b'<?xml version="1.0" encoding="utf-8"?>'
                b'<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">'
                b"<description><title-info><book-title>Morning Digest</book-title></title-info></description>"
                b"<body><section><p>Hello digest</p></section></body></FictionBook>"
            )

        self.run = self.store.record_digest_run(
            recipe_id=None,
            title="Morning Digest — 2026-12-25",
            articles_count=4,
            fb2_path=self.digest_fb2,
            delivery_status="created",
        )
        # Выпуск с несуществующим файлом не должен попадать в OPDS/веб-полку
        self.missing_run = self.store.record_digest_run(
            recipe_id=None,
            title="Deleted Digest",
            articles_count=1,
            fb2_path=os.path.join(self._tmp.name, "nonexistent.fb2"),
            delivery_status="created",
        )
        self.server = LanDeliveryServer(
            auth_mode="none",
            lan_only=True,
            user_state_store=self.store,
            opds_enabled=True,
        )

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def test_opds_root_includes_digests_and_feed_streams_fb2(self) -> None:
        st_root, _, body_root = _dispatch_in_memory(self.server, "/opds")
        self.assertEqual(st_root, 200)
        root_xml = ET.fromstring(body_root)
        hrefs = [el.attrib.get("href", "") for el in root_xml.iter() if el.tag.endswith("link")]
        self.assertIn("/opds/digests", hrefs)

        st_feed, _, body_feed = _dispatch_in_memory(self.server, "/opds/digests")
        self.assertEqual(st_feed, 200)
        feed_xml = ET.fromstring(body_feed)
        titles = [el.text for el in feed_xml.iter() if el.tag.endswith("title")]
        self.assertIn("Morning Digest — 2026-12-25", titles)
        self.assertNotIn("Deleted Digest", titles)

        dl_href = f"/opds/digests/book/{self.run.id}/fb2"
        st_dl, hdrs_dl, body_dl = _dispatch_in_memory(self.server, dl_href)
        self.assertEqual(st_dl, 200)
        self.assertIn(b"Hello digest", body_dl)
        self.assertIn("morning_digest.fb2", hdrs_dl.get("content-disposition", ""))

        # Несуществующий или удалённый выпуск -> 404
        st_404, _, _ = _dispatch_in_memory(self.server, f"/opds/digests/book/{self.missing_run.id}/fb2")
        self.assertEqual(st_404, 404)

    def test_web_shelf_digests_tab_and_download(self) -> None:
        # Главная страница очереди показывает вкладку Периодика
        st_q, _, body_q = _dispatch_in_memory(self.server, "/")
        self.assertEqual(st_q, 200)
        self.assertIn(b'href="/digests"', body_q)

        # Страница /digests отображает выпуск и кнопку скачивания
        st_d, _, body_d = _dispatch_in_memory(self.server, "/digests")
        self.assertEqual(st_d, 200)
        self.assertIn("Morning Digest — 2026-12-25".encode(), body_d)
        self.assertIn(f"/digests/book/{self.run.id}/fb2".encode(), body_d)

        # Скачивание через веб-полку
        st_dl, _, body_dl = _dispatch_in_memory(self.server, f"/digests/book/{self.run.id}/fb2")
        self.assertEqual(st_dl, 200)
        self.assertIn(b"Hello digest", body_dl)


if __name__ == "__main__":
    unittest.main()
