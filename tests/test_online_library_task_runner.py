"""Unit tests for OnlineLibraryTaskRunner and OnlineLibraryControllerMixin facade."""

from __future__ import annotations

import os
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from core.online_libraries import (
    AUTH_NONE,
    PROVIDER_OPDS,
    LibrarySourceConfig,
    OnlineLibraryCredentials,
    RemoteBook,
)
from ui.controllers.online_library_controller import (
    ONLINE_CATALOG_DB_FILENAME,
    ONLINE_RAIL_WIDTH_COLLAPSED,
    ONLINE_RAIL_WIDTH_EXPANDED,
    OnlineLibraryControllerMixin,
    OnlineLibraryDownloadWorker,
    OnlineLibrarySyncWorker,
    OnlineLibraryTaskRunner,
    OnlineLibraryViewMixin,
)


class _FakeSignal:
    def __init__(self) -> None:
        self._callbacks: list = []

    def connect(self, cb) -> None:
        self._callbacks.append(cb)

    def emit(self, *args) -> None:
        for cb in list(self._callbacks):
            cb(*args)


class _FakeSyncWorker:
    def __init__(self, source, credentials, parent=None) -> None:
        self.source = source
        self.credentials = credentials
        self.parent = parent
        self.progress = _FakeSignal()
        self.finished_ok = _FakeSignal()
        self.finished_error = _FakeSignal()
        self.finished = _FakeSignal()
        self._running = False
        self._cancelled = False
        self.started = False
        self.deleted = False

    def isRunning(self) -> bool:
        return self._running

    def cancel(self) -> None:
        self._cancelled = True

    def is_cancelled(self) -> bool:
        return self._cancelled

    def deleteLater(self) -> None:
        self.deleted = True

    def start(self) -> None:
        self.started = True
        self._running = True


class _FakeDownloadWorker:
    def __init__(
        self,
        *,
        source,
        credentials,
        db_path,
        storage_root,
        books,
        filename_tokens=None,
        parent=None,
    ) -> None:
        self.source = source
        self.credentials = credentials
        self.db_path = db_path
        self.storage_root = storage_root
        self.books = list(books)
        self.filename_tokens = filename_tokens
        self.parent = parent
        self.progress = _FakeSignal()
        self.finished_ok = _FakeSignal()
        self.finished_error = _FakeSignal()
        self.finished = _FakeSignal()
        self._running = False
        self._cancelled = False
        self.started = False
        self.deleted = False

    def isRunning(self) -> bool:
        return self._running

    def cancel(self) -> None:
        self._cancelled = True

    def deleteLater(self) -> None:
        self.deleted = True

    def start(self) -> None:
        self.started = True
        self._running = True


class TestOnlineLibraryTaskRunner(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def _sample_source(self) -> LibrarySourceConfig:
        return LibrarySourceConfig(
            source_id="opds_demo",
            provider_type=PROVIDER_OPDS,
            name="Demo OPDS",
            url="https://demo.example.test/opds",
            auth_type=AUTH_NONE,
        )

    def test_facade_reexports_and_inheritance(self) -> None:
        self.assertTrue(issubclass(OnlineLibraryControllerMixin, OnlineLibraryViewMixin))
        self.assertEqual(ONLINE_CATALOG_DB_FILENAME, "online_libraries_cache.sqlite")
        self.assertGreater(ONLINE_RAIL_WIDTH_EXPANDED, ONLINE_RAIL_WIDTH_COLLAPSED)
        self.assertIsNotNone(OnlineLibrarySyncWorker)
        self.assertIsNotNone(OnlineLibraryDownloadWorker)
        self.assertIsNotNone(OnlineLibraryTaskRunner)

    def test_sync_lifecycle_reentrancy_cancel_and_closing_guard(self) -> None:
        host = SimpleNamespace(_closing=False, _online_lib_sync_worker=None, _online_lib_dl_worker=None)
        created: list[_FakeSyncWorker] = []

        def _factory(src, creds, parent=None):
            w = _FakeSyncWorker(src, creds, parent=parent)
            created.append(w)
            return w

        runner = OnlineLibraryTaskRunner(host, sync_worker_factory=_factory)
        src = self._sample_source()
        creds = OnlineLibraryCredentials(
            saver_fn=lambda _a, _v: True,
            loader_fn=lambda _a: "",
            availability_fn=lambda: True,
        )

        done_calls: list[tuple] = []
        err_calls: list[str] = []
        prog_calls: list[tuple] = []

        started = runner.start_sync(
            src,
            creds,
            on_progress=lambda c, t, m: prog_calls.append((c, t, m)),
            on_done=lambda sid, books, res, cancelled: done_calls.append((sid, books, res, cancelled)),
            on_error=lambda e: err_calls.append(e),
        )
        self.assertTrue(started)
        self.assertTrue(runner.is_busy())
        self.assertIs(host._online_lib_sync_worker, created[0])

        # Reentrancy blocked while running
        self.assertFalse(
            runner.start_sync(
                src,
                creds,
                on_progress=lambda *_: None,
                on_done=lambda *_: None,
                on_error=lambda *_: None,
            )
        )

        created[0].progress.emit(2, 10, "page 1")
        self.assertEqual(prog_calls, [(2, 10, "page 1")])

        runner.cancel_active()
        self.assertTrue(created[0].is_cancelled())

        created[0]._running = False
        created[0].finished_ok.emit([], SimpleNamespace(ok=True))
        created[0].finished.emit()
        self.assertIsNone(host._online_lib_sync_worker)
        self.assertFalse(runner.is_busy())
        self.assertTrue(created[0].deleted)
        self.assertEqual(len(done_calls), 1)
        self.assertEqual(done_calls[0][0], "opds_demo")
        self.assertTrue(done_calls[0][3])  # was_cancelled=True
        self.assertEqual(err_calls, [])

        # Closing guard prevents new start and suppresses late callbacks
        host._closing = True
        self.assertFalse(
            runner.start_sync(
                src,
                creds,
                on_progress=lambda *_: None,
                on_done=lambda *_: None,
                on_error=lambda *_: None,
            )
        )

    def test_download_lifecycle_and_error_handling(self) -> None:
        host = SimpleNamespace(_closing=False, _online_lib_sync_worker=None, _online_lib_dl_worker=None)
        created: list[_FakeDownloadWorker] = []

        def _factory(**kwargs):
            w = _FakeDownloadWorker(**kwargs)
            created.append(w)
            return w

        runner = OnlineLibraryTaskRunner(host, download_worker_factory=_factory)
        src = self._sample_source()
        creds = OnlineLibraryCredentials(
            saver_fn=lambda _a, _v: True,
            loader_fn=lambda _a: "",
            availability_fn=lambda: True,
        )
        book = RemoteBook(source_id="opds_demo", remote_id="b1", title="Book 1")

        # Empty book list is rejected
        self.assertFalse(
            runner.start_download(
                src,
                creds,
                db_path="/tmp/db.sqlite",
                storage_root="/tmp",
                books=[],
                filename_tokens=None,
                on_progress=lambda *_: None,
                on_done=lambda *_: None,
                on_error=lambda *_: None,
            )
        )

        errors: list[str] = []
        ok = runner.start_download(
            src,
            creds,
            db_path="/tmp/db.sqlite",
            storage_root="/tmp",
            books=[book],
            filename_tokens=None,
            on_progress=lambda *_: None,
            on_done=lambda *_: None,
            on_error=lambda err: errors.append(err),
        )
        self.assertTrue(ok)
        self.assertTrue(runner.is_busy())

        created[0]._running = False
        created[0].finished_error.emit("network timeout")
        created[0].finished.emit()
        self.assertIsNone(host._online_lib_dl_worker)
        self.assertEqual(errors, ["network timeout"])
        self.assertTrue(created[0].deleted)

    def test_remote_book_preview_fetches_details_persists_sqlite_and_caches_cover(self) -> None:
        import json
        import tempfile
        from unittest.mock import patch

        from core.online_libraries import (
            AUTH_WEB_SESSION,
            PROVIDER_LITRES,
            OnlineLibraryCatalogIndex,
        )
        from ui.controllers.online_library_task_runner import (
            _REMOTE_COVER_CACHE,
            _load_remote_book_preview,
        )

        _REMOTE_COVER_CACHE.clear()
        src = LibrarySourceConfig(
            source_id="litres_demo",
            provider_type=PROVIDER_LITRES,
            name="Литрес",
            url="https://www.lr.test",
            auth_type=AUTH_WEB_SESSION,
        )
        creds = OnlineLibraryCredentials(
            saver_fn=lambda _a, _v: True,
            loader_fn=lambda _a: "",
            availability_fn=lambda: True,
        )
        light_book = RemoteBook(
            source_id="litres_demo",
            remote_id="29641575",
            title="Багряная империя",
            authors=("Алекс Маршалл",),
            cover_url="https://www.lr.test/pub/c/cover/29641575.jpg",
        )
        jpeg_bytes = b"\xff\xd8\xff\xe0" + b"\x00" * 32
        details_calls = 0
        cover_calls = 0

        class _StubProvider:
            def fetch_book_details(self, b: RemoteBook) -> RemoteBook:
                nonlocal details_calls
                details_calls += 1
                return RemoteBook(
                    source_id=b.source_id,
                    remote_id=b.remote_id,
                    title=b.title,
                    authors=b.authors,
                    series="Багряная империя",
                    series_index="2",
                    genres=("Зарубежное фэнтези",),
                    annotation="Аннотация из API.",
                    cover_url=b.cover_url,
                    extra_json=json.dumps({"details_fetched": True}, ensure_ascii=False),
                )

            def fetch_cover_bytes(self, _url: str) -> bytes:
                nonlocal cover_calls
                cover_calls += 1
                return jpeg_bytes

        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "online_cache.sqlite")
            idx = OnlineLibraryCatalogIndex(db_path)
            idx.upsert_books("litres_demo", [light_book])

            with patch(
                "ui.controllers.online_library_task_runner.create_provider",
                return_value=_StubProvider(),
            ):
                updated1, details1 = _load_remote_book_preview(
                    light_book,
                    source=src,
                    credentials=creds,
                    db_path=db_path,
                )
                # Повторный запрос для уже обогащённой книги берёт обложку из LRU-кеша и не ходит в сеть
                updated2, details2 = _load_remote_book_preview(
                    updated1,
                    source=src,
                    credentials=creds,
                    db_path=db_path,
                )

            self.assertEqual(details_calls, 1)
            self.assertEqual(cover_calls, 1)
            self.assertEqual(updated1.annotation, "Аннотация из API.")
            self.assertEqual(updated1.genres, ("зарубежное фэнтези",))
            self.assertEqual(details1.get("cover_bytes"), jpeg_bytes)
            self.assertEqual(details2.get("cover_bytes"), jpeg_bytes)
            self.assertEqual(updated2.annotation, "Аннотация из API.")
            self.assertEqual(updated2.series, "Багряная империя")

            persisted = idx.get_book("litres_demo", "29641575")
            self.assertIsNotNone(persisted)
            self.assertEqual(persisted.annotation, "Аннотация из API.")
            self.assertEqual(persisted.genres, ("зарубежное фэнтези",))
            self.assertTrue(json.loads(persisted.extra_json).get("details_fetched"))


if __name__ == "__main__":
    unittest.main()
