"""Контрактные тесты BLK-4 для критичных модулей без прямого охвата в tests/."""

from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from types import SimpleNamespace

from core.online_libraries.models import (
    FILENAME_MODE_ORIGINAL,
    LibrarySourceConfig,
    RemoteBook,
)
from core.online_libraries.path_templates import (
    build_book_target_path,
    extract_filename_from_content_disposition,
    extract_filename_from_url,
    render_book_relative_path,
    resolve_non_colliding_path,
    resolve_source_storage_dir,
    validate_path_template,
)
from core.reader_sync.markdown_export import (
    MARKER_END,
    MARKER_START,
    MarkdownExportOptions,
    build_safe_markdown_filename,
    export_all_highlights_to_folder,
    export_book_highlights_to_file,
    merge_markdown_with_existing,
    render_book_highlights_markdown,
)
from core.updater_assets import (
    create_windows_portable_update_script,
    is_allowed_update_host,
    is_newer_version,
    is_safe_http_url,
    is_version_below,
    normalize_update_platform_arch,
    parse_rebrand_info,
    select_update_asset,
    verify_file_sha256,
)


class _FakeUserState:
    def __init__(self, highlights, items=None):
        self._highlights = highlights
        self._items = items or {}

    def get_highlights(self, _book_key=None):
        return list(self._highlights)

    def get_item(self, *, book_key):
        return self._items.get(book_key)


def _hl(
    book_key="bk1",
    quote_text="",
    note_text="",
    chapter="",
    kind="highlight",
    progress_pct=None,
    location="",
    created_at="2026-12-20T10:00:00Z",
    deleted=False,
):
    return SimpleNamespace(
        book_key=book_key,
        quote_text=quote_text,
        note_text=note_text,
        chapter=chapter,
        kind=kind,
        progress_pct=progress_pct,
        location=location,
        created_at=created_at,
        deleted=deleted,
    )


class TestMarkdownExportContract(unittest.TestCase):
    def test_build_safe_markdown_filename(self):
        self.assertEqual(build_safe_markdown_filename('A/B:C*D?"<>|', "Author"), "Author — A B C D.md")
        self.assertEqual(build_safe_markdown_filename("CON"), "CON_.md")
        self.assertEqual(build_safe_markdown_filename("NUL"), "NUL_.md")
        self.assertTrue(build_safe_markdown_filename("", "", book_key="k1").startswith("book_"))
        self.assertEqual(build_safe_markdown_filename("", ""), "untitled_book.md")
        long_name = build_safe_markdown_filename("X" * 200, max_stem_len=32)
        self.assertLessEqual(len(os.path.splitext(long_name)[0]), 32)

    def test_render_obsidian_and_plain_modes(self):
        hls = [
            _hl(quote_text="Quote one", note_text="Note one", chapter="Ch 1", progress_pct=12),
            _hl(kind="bookmark", chapter="Ch 1", progress_pct=20),
            _hl(quote_text="Deleted quote", deleted=True),
        ]
        md = render_book_highlights_markdown(
            hls,
            title="Dune",
            author="Frank Herbert",
            status="reading",
            rating=5,
            progress_pct=25,
            book_key="lib:1",
            synced_at="2026-12-20T10:00:00Z",
        )
        self.assertIn(MARKER_START, md)
        self.assertIn(MARKER_END, md)
        self.assertIn("> [!quote]", md)
        self.assertIn("> [!bookmark]", md)
        self.assertIn("highlights_count: 2", md)
        self.assertNotIn("Deleted quote", md)

        plain = render_book_highlights_markdown(
            hls,
            title="Dune",
            options=MarkdownExportOptions(style="plain", include_bookmarks=False, include_frontmatter=False),
        )
        self.assertNotIn("---\n", plain)
        self.assertNotIn("[!bookmark]", plain)
        self.assertNotIn("[!quote]", plain)
        self.assertIn("> Quote one", plain)

    def test_merge_preserves_user_notes_and_custom_frontmatter(self):
        existing = (
            "---\n"
            'title: "Dune"\n'
            'custom_tag: "keep-me"\n'
            'status: "want"\n'
            "highlights_count: 1\n"
            'synced_at: "2026-12-01T00:00:00Z"\n'
            "---\n\n"
            "My intro notes above.\n\n"
            f"{MARKER_START}\n"
            "Old highlight\n"
            f"{MARKER_END}\n\n"
            "My closing notes below.\n"
        )
        rendered = render_book_highlights_markdown(
            [_hl(quote_text="New highlight")],
            title="Dune",
            status="finished",
            rating=5,
            progress_pct=100,
            synced_at="2026-12-20T00:00:00Z",
        )
        merged = merge_markdown_with_existing(existing, rendered)
        self.assertIn('custom_tag: "keep-me"', merged)
        self.assertIn('status: "finished"', merged)
        self.assertIn("rating: 5", merged)
        self.assertIn("My intro notes above.", merged)
        self.assertIn("My closing notes below.", merged)
        self.assertIn("New highlight", merged)
        self.assertNotIn("Old highlight", merged)

        # Если маркеров нет — новый блок аккуратно дописывается в конец
        no_markers = "Personal thoughts only."
        appended = merge_markdown_with_existing(no_markers, rendered)
        self.assertTrue(appended.startswith("Personal thoughts only."))
        self.assertIn(MARKER_START, appended)
        self.assertIn("New highlight", appended)

    def test_export_file_and_folder_idempotency(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "note.md")
            hls = [_hl(quote_text="First quote")]
            changed1 = export_book_highlights_to_file(
                hls, target, title="Book", synced_at="2026-12-20T10:00:00Z"
            )
            self.assertTrue(changed1)

            # Добавляем пользовательскую заметку вне маркеров
            with open(target, encoding="utf-8") as fh:
                content = fh.read()
            with open(target, "w", encoding="utf-8") as fh:
                fh.write(content + "\nUser note after end.\n")

            # Повторный экспорт с другим synced_at должен быть идемпотентен
            changed2 = export_book_highlights_to_file(
                hls, target, title="Book", synced_at="2026-12-21T10:00:00Z"
            )
            self.assertFalse(changed2)

            # Новая цитата обновляет файл, но не затирает пользовательскую заметку
            changed3 = export_book_highlights_to_file(
                [*hls, _hl(quote_text="Second quote")],
                target,
                title="Book",
                synced_at="2026-12-22T10:00:00Z",
            )
            self.assertTrue(changed3)
            with open(target, encoding="utf-8") as fh:
                final_txt = fh.read()
            self.assertIn("Second quote", final_txt)
            self.assertIn("User note after end.", final_txt)

            # Пакетный экспорт с коллизией имён
            state = _FakeUserState(
                [_hl(book_key="k1", quote_text="Q1"), _hl(book_key="k2", quote_text="Q2")]
            )
            meta_fn = lambda keys: {k: {"title": "Same Title", "author": "Author"} for k in keys}  # noqa: E731
            out_dir = os.path.join(tmp, "vault")
            res1 = export_all_highlights_to_folder(state, out_dir, metadata_resolver=meta_fn)
            self.assertEqual(res1.books_exported, 2)
            self.assertEqual(len(res1.files_written), 2)
            self.assertEqual(res1.files_skipped, 0)

            res2 = export_all_highlights_to_folder(state, out_dir, metadata_resolver=meta_fn)
            self.assertEqual(len(res2.files_written), 0)
            self.assertEqual(res2.files_skipped, 2)


class TestPathTemplatesContract(unittest.TestCase):
    def _book(self, **kwargs):
        defaults = {
            "source_id": "src_1",
            "remote_id": "id_42",
            "title": "Dune",
            "authors": ("Frank Herbert",),
            "series": "Dune Chronicles",
            "series_index": "1",
            "year": "1965",
        }
        defaults.update(kwargs)
        return RemoteBook(**defaults)

    def test_validate_path_template_safety(self):
        self.assertEqual(validate_path_template("{author}/{series}/{title}"), (True, ""))
        self.assertFalse(validate_path_template("")[0])
        self.assertFalse(validate_path_template("/etc/{title}")[0])
        self.assertFalse(validate_path_template("C:\\books\\{title}")[0])
        self.assertFalse(validate_path_template("../{title}")[0])
        self.assertFalse(validate_path_template("{author}/..secret/{title}")[0])
        self.assertFalse(validate_path_template("{unknown_key}/{title}")[0])
        self.assertFalse(validate_path_template("{author/{title}")[0])

    def test_extract_filename_helpers(self):
        self.assertEqual(
            extract_filename_from_content_disposition("attachment; filename*=UTF-8''%D0%9A%D0%BD%D0%B8%D0%B3%D0%B0.fb2"),
            "Книга.fb2",
        )
        self.assertEqual(
            extract_filename_from_content_disposition('attachment; filename="../../evil.epub"'),
            "evil.epub",
        )
        self.assertEqual(extract_filename_from_content_disposition('filename=".."'), "")
        base = "https" + "://" + "example.invalid"
        self.assertEqual(extract_filename_from_url(base + "/books/my%20book.fb2.zip"), "my book.fb2.zip")
        self.assertEqual(extract_filename_from_url(base + "/api/download"), "")

    def test_render_build_and_collision_resolution(self):
        no_author_book = self._book(authors=(), series="")
        subs, stem, ext = render_book_relative_path(
            no_author_book,
            "fb2.zip",
            path_template="{author}/{series}/{serno} - {title}",
        )
        self.assertEqual(subs, ["Unknown Author"])
        self.assertEqual(stem, "01 - Dune")
        self.assertEqual(ext, ".fb2.zip")

        orig_subs, orig_stem, _ = render_book_relative_path(
            self._book(),
            "epub",
            filename_mode=FILENAME_MODE_ORIGINAL,
            original_filename="../../OrigName.epub",
        )
        self.assertEqual(orig_subs, [])
        self.assertEqual(orig_stem, "OrigName")

        with tempfile.TemporaryDirectory() as tmp:
            reserved = self._book(authors=("Author",), series="", title="CON")
            path_win = build_book_target_path(
                reserved,
                tmp,
                "fb2",
                path_template="{author}/{title}",
                platform_name="win32",
                max_path=120,
            )
            self.assertTrue(path_win.startswith(os.path.abspath(tmp)))
            self.assertLessEqual(len(path_win), 120)

            os.makedirs(os.path.dirname(path_win), exist_ok=True)
            with open(path_win, "wb") as fh:
                fh.write(b"x")
            next_p = resolve_non_colliding_path(path_win, tmp, platform_name="win32", max_path=120)
            self.assertNotEqual(next_p, path_win)
            self.assertIn(" (2)", os.path.basename(next_p))
            self.assertLessEqual(len(next_p), 120)

            src = LibrarySourceConfig(source_id="../bad id!", provider_type="opds", name="Test")
            resolved = resolve_source_storage_dir(src, tmp)
            self.assertTrue(resolved.startswith(os.path.abspath(tmp)))


class TestUpdaterAssetsContract(unittest.TestCase):
    def test_url_and_host_validation(self):
        gh = "github" + ".com"
        gh_assets = "release-assets.githubusercontent" + ".com"
        https = "https" + "://"
        http = "http" + "://"

        self.assertTrue(is_safe_http_url(https + gh + "/org/repo", require_https=True))
        self.assertFalse(is_safe_http_url(http + gh + "/org/repo", require_https=True))
        self.assertFalse(is_safe_http_url("javascript" + ":alert(1)"))
        self.assertFalse(is_safe_http_url(https + gh + "/a\nb"))
        self.assertTrue(is_allowed_update_host(https + gh + "/a/b"))
        self.assertTrue(is_allowed_update_host(https + gh_assets + "/file"))
        self.assertFalse(is_allowed_update_host(https + "evil-" + gh + "/a/b"))
        self.assertFalse(is_allowed_update_host(https + "example.invalid/a/b"))

    def test_version_and_platform_helpers(self):
        self.assertEqual(normalize_update_platform_arch("darwin", "arm64"), ("macos", "arm64"))
        self.assertEqual(normalize_update_platform_arch("win32", "AMD64"), ("windows", "x64"))
        self.assertEqual(normalize_update_platform_arch("linux", "x86_64"), ("linux", "x64"))
        self.assertTrue(is_newer_version("3.10.0", 0, "3.2.0", 0))
        self.assertTrue(is_newer_version("3.1.0", 521, "3.1.0", 520))
        self.assertFalse(is_newer_version("3.1.0", 520, "3.1.0", 520))
        self.assertTrue(is_version_below("2.9.0", "3.0.0"))
        self.assertFalse(is_version_below("3.0.0", "3.0.0"))

        rebrand = parse_rebrand_info(
            {
                "schema_version": 2,
                "product": {"name": "Versto", "former_name": "FBC GUI"},
                "migration": {"rebrand": True, "show_notice_below": "3.0.0", "notice_ru": "Новый бренд"},
            },
            "2.18.0",
            current_app_name="FBC GUI",
            lang="ru",
        )
        self.assertTrue(rebrand["is_rebrand"])
        self.assertEqual(rebrand["rebrand_notice"], "Новый бренд")

    def test_sha256_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            fp = os.path.join(tmp, "asset.bin")
            data = b"versto-release-bytes"
            with open(fp, "wb") as fh:
                fh.write(data)
            digest = hashlib.sha256(data).hexdigest()
            self.assertTrue(verify_file_sha256(fp, digest))
            self.assertTrue(verify_file_sha256(fp, digest.upper()))
            self.assertFalse(verify_file_sha256(fp, "0" * 64))
            self.assertFalse(verify_file_sha256(fp, "not-a-hash"))

    def test_select_update_asset_and_windows_script_validation(self):
        release_base = "https" + "://" + "github" + ".com/org/repo/releases/download/v3.2.0"
        insecure_url = "http" + "://" + "insecure.invalid/bad.dmg"
        manifest = {
            "release_base_url": release_base,
            "assets": [
                {"filename": "Versto-3.2.0-macos-arm64.dmg", "sha256": "a" * 64},
                {"filename": "Versto-3.2.0-macos-x64.dmg", "sha256": "b" * 64},
                {"filename": "Versto-3.2.0-win-x64-setup.exe", "sha256": "c" * 64},
                {"url": insecure_url},
            ],
        }
        arm_asset = select_update_asset(manifest, sys_platform="darwin", machine="arm64")
        self.assertEqual(arm_asset["filename"], "Versto-3.2.0-macos-arm64.dmg")
        self.assertEqual(arm_asset["sha256"], "a" * 64)

        x64_asset = select_update_asset(manifest, sys_platform="darwin", machine="x86_64")
        self.assertEqual(x64_asset["filename"], "Versto-3.2.0-macos-x64.dmg")

        win_asset = select_update_asset(manifest, sys_platform="win32", machine="AMD64")
        self.assertEqual(win_asset["filename"], "Versto-3.2.0-win-x64-setup.exe")
        self.assertEqual(win_asset["kind"], "installer")

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                create_windows_portable_update_script(
                    os.path.join(tmp, 'bad"name.exe'),
                    os.path.join(tmp, "new.exe"),
                    1234,
                    script_dir=tmp,
                )
            with self.assertRaises(ValueError):
                create_windows_portable_update_script(
                    os.path.join(tmp, "cur.exe"),
                    os.path.join(tmp, "new.exe"),
                    0,
                    script_dir=tmp,
                )
            bat = create_windows_portable_update_script(
                os.path.join(tmp, "100%_app.exe"),
                os.path.join(tmp, "new.exe"),
                4321,
                script_dir=tmp,
            )
            with open(bat, encoding="utf-8") as fh:
                script = fh.read()
            self.assertIn("100%%_app.exe", script)
            self.assertIn("TARGET_PID=4321", script)


if __name__ == "__main__":
    unittest.main()
