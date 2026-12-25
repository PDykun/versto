import hashlib
import io
import os
import socket
import tempfile
import unittest
import urllib.error
import zipfile
from unittest import mock

from core import fb2cng_manager as fbc_manager


def _make_fake_fbc_script(path, output_line, exit_code=0):
    """Создаёт кроссплатформенный тестовый исполняемый скрипт (Unix shell или .bat)."""
    if os.name == "nt":
        content = f"@echo off\r\necho {output_line}\r\nexit /b {exit_code}\r\n"
    else:
        content = f"#!/bin/sh\necho '{output_line}'\nexit {exit_code}\n"
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)
    if os.name != "nt":
        os.chmod(path, 0o755)
    return path


_FAKE_PUBLIC_DNS = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (".".join(("93", "184", "216", "34")), 0))]


class _FakeHttpResponse:
    def __init__(self, data, headers=None):
        self._buf = io.BytesIO(data)
        self.headers = headers or {"Content-Length": str(len(data))}

    def read(self, n=-1):
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class TestFbcManager(unittest.TestCase):
    def test_parse_fbc_version_output(self):
        parsed = fbc_manager.parse_fbc_version_output(
            "fbc version 2.1.1 (go1.27.4) : d218bd92c7a0c0562e97d967c0dbcd39020a6584"
        )
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["version"], "2.1.1")
        self.assertEqual(parsed["go_version"], "go1.27.4")
        self.assertEqual(parsed["commit"], "d218bd92c7a0c0562e97d967c0dbcd39020a6584")

        # Посторонняя утилита с тем же именем (например FreeBASIC compiler)
        self.assertIsNone(
            fbc_manager.parse_fbc_version_output("FreeBASIC Compiler - Version 1.10.1 (2023-12-25)")
        )
        self.assertIsNone(fbc_manager.parse_fbc_version_output(""))

    def test_is_compatible_fbc_version(self):
        self.assertFalse(fbc_manager.is_compatible_fbc_version("1.74.0"))
        self.assertFalse(fbc_manager.is_compatible_fbc_version("2.0.9"))
        self.assertFalse(fbc_manager.is_compatible_fbc_version("2.1.0"))
        self.assertTrue(fbc_manager.is_compatible_fbc_version("2.1.1"))
        self.assertTrue(fbc_manager.is_compatible_fbc_version("2.2.0"))
        self.assertFalse(fbc_manager.is_compatible_fbc_version("3.0.0"))

    def test_parse_checksums_text(self):
        md5_a = "a" * 32
        sha_b = "b" * 64
        md5_c = "c" * 32
        txt = (
            f"# comment\n"
            f"{md5_a}  fbc-darwin-arm64.zip\n"
            f"{sha_b} *fbc-windows-amd64.zip\n"
            f"MD5 (fbc) = {md5_c}\n"
        )
        parsed = fbc_manager.parse_checksums_text(txt)
        self.assertEqual(parsed["fbc-darwin-arm64.zip"]["md5"], md5_a)
        self.assertEqual(parsed["fbc-windows-amd64.zip"]["sha256"], sha_b)
        self.assertEqual(parsed["fbc"]["md5"], md5_c)

    def test_select_release_asset(self):
        release = {
            "tag_name": "v2.1.1",
            "assets": [
                {"name": "checksums.txt", "browser_download_url": "https://example/checksums.txt"},
                {"name": "fbc-darwin-amd64.zip", "browser_download_url": "https://example/mac-x64.zip"},
                {"name": "fbc-darwin-arm64.zip", "browser_download_url": "https://example/mac-arm64.zip"},
                {"name": "fbc-windows-amd64.zip", "browser_download_url": "https://example/win-x64.zip"},
                {"name": "fbc-linux-amd64.tar.gz", "browser_download_url": "https://example/lin-x64.tar.gz"},
            ],
        }
        self.assertEqual(
            fbc_manager.select_release_asset(release, "darwin", "arm64")["name"],
            "fbc-darwin-arm64.zip",
        )
        self.assertEqual(
            fbc_manager.select_release_asset(release, "darwin", "amd64")["name"],
            "fbc-darwin-amd64.zip",
        )
        self.assertEqual(
            fbc_manager.select_release_asset(release, "windows", "amd64")["name"],
            "fbc-windows-amd64.zip",
        )
        # Windows ARM64 откатывается на amd64, если отдельного arm64 архива нет
        self.assertEqual(
            fbc_manager.select_release_asset(release, "windows", "arm64")["name"],
            "fbc-windows-amd64.zip",
        )
        self.assertEqual(
            fbc_manager.select_release_asset(release, "linux", "amd64")["name"],
            "fbc-linux-amd64.tar.gz",
        )

    def test_find_local_fbc_candidates_respects_path_and_deduplicates(self):
        bin_name = fbc_manager.get_fbc_binary_name()
        with tempfile.TemporaryDirectory() as td:
            dir_path = os.path.join(td, "sysbin")
            dir_user = os.path.join(td, "userdata")
            os.makedirs(dir_path)
            os.makedirs(dir_user)
            p_sys = os.path.join(dir_path, bin_name)
            p_usr = os.path.join(dir_user, bin_name)
            with open(p_sys, "wb") as f:
                f.write(b"sys")
            with open(p_usr, "wb") as f:
                f.write(b"usr")

            dir_custom = os.path.join(td, "custombin")
            os.makedirs(dir_custom)
            p_custom = os.path.join(dir_custom, bin_name)
            with open(p_custom, "wb") as f:
                f.write(b"custom")

            with mock.patch.dict(os.environ, {"PATH": dir_path}), \
                 mock.patch.object(fbc_manager.shutil, "which", return_value=p_sys):
                cands = fbc_manager.find_local_fbc_candidates(
                    user_data_dir=dir_user,
                    include_system_path=True,
                    custom_fbc_path=p_custom,
                )

            real_cands = [os.path.realpath(c) for c in cands]
            self.assertIn(os.path.realpath(p_custom), real_cands)
            self.assertIn(os.path.realpath(p_usr), real_cands)
            self.assertIn(os.path.realpath(p_sys), real_cands)
            self.assertEqual(real_cands.index(os.path.realpath(p_custom)), 0)
            self.assertEqual(real_cands.index(os.path.realpath(p_usr)), 1)
            self.assertLess(real_cands.index(os.path.realpath(p_usr)), real_cands.index(os.path.realpath(p_sys)))
            self.assertEqual(len(real_cands), len(set(real_cands)))

    def test_verify_binary_known_hash_match_and_mismatch(self):
        info_base = {
            "is_fb2cng": True,
            "compatible": True,
            "version": "2.1.1",
            "md5": "7b59c71d33402c3103bf8166c72a7f4a",
            "sha256": "500c73124cc63a827bf0fb908a9a53d3f2bbf72f3000c1ca87c656705eb9187e",
        }
        with mock.patch.object(fbc_manager, "normalize_platform_arch", return_value=("darwin", "arm64")):
            ok_res = fbc_manager.verify_binary_against_github(info_base, check_github=False)
            self.assertTrue(ok_res["verified"])
            self.assertEqual(ok_res["source"], "known_md5")

            tampered = dict(info_base, md5="0" * 32)
            bad_res = fbc_manager.verify_binary_against_github(tampered, check_github=False)
            self.assertFalse(bad_res["verified"])
            self.assertEqual(bad_res["reason"], "hash_mismatch")

    def test_verify_binary_rejects_unknown_release_404(self):
        info = {
            "is_fb2cng": True,
            "compatible": True,
            "version": "2.99.99",
            "md5": "1" * 32,
            "sha256": "2" * 64,
        }
        err_404 = urllib.error.HTTPError("https://api.github.com/test", 404, "Not Found", {}, None)
        with mock.patch.object(fbc_manager, "fetch_github_release", side_effect=err_404):
            res = fbc_manager.verify_binary_against_github(info, check_github=True)
        self.assertFalse(res["verified"])
        self.assertEqual(res["reason"], "unknown_release")

    def test_download_and_install_fbc_verifies_digest_and_extracts(self):
        if os.name == "nt":
            self.skipTest("Unix shell mock binary test")

        with tempfile.TemporaryDirectory() as td:
            bin_name = "fbc"
            fake_bin_content = (
                b"#!/bin/sh\n"
                b"echo 'fbc version 2.2.0 (go1.27.4) : deadbeef1234567890'\n"
            )

            zip_buf = io.BytesIO()
            with zipfile.ZipFile(zip_buf, "w") as zf:
                zf.writestr(bin_name, fake_bin_content)
            zip_bytes = zip_buf.getvalue()
            zip_sha256 = hashlib.sha256(zip_bytes).hexdigest()

            release_payload = {
                "tag_name": "v2.2.0",
                "assets": [
                    {
                        "name": "fbc-darwin-arm64.zip",
                        "size": len(zip_bytes),
                        "digest": f"sha256:{zip_sha256}",
                        "browser_download_url": "https://example.invalid/fbc-darwin-arm64.zip",
                    }
                ],
            }

            progress_calls = []

            with mock.patch("core.updater.socket.getaddrinfo", return_value=_FAKE_PUBLIC_DNS), \
                 mock.patch.object(fbc_manager, "DEFAULT_ALLOWED_UPDATE_HOSTS", ("example.invalid",)), \
                 mock.patch.object(fbc_manager, "normalize_platform_arch", return_value=("darwin", "arm64")), \
                 mock.patch.object(fbc_manager, "fetch_github_release", return_value=release_payload), \
                 mock.patch.object(fbc_manager.urllib.request, "urlopen", return_value=_FakeHttpResponse(zip_bytes)):
                res = fbc_manager.download_and_install_fbc(
                    td,
                    target_version="2.2.0",
                    progress_callback=lambda dl, tot, name: progress_calls.append((dl, tot, name)),
                )

            self.assertTrue(res["ok"])
            self.assertTrue(res["downloaded"])
            self.assertEqual(res["version"], "2.2.0")
            self.assertTrue(os.path.isfile(res["path"]))
            self.assertTrue(os.access(res["path"], os.X_OK))
            self.assertGreater(len(progress_calls), 0)

            # Кэш проверки записан и повторный ensure_fbc_available не перекачивает бинарник
            cache_path = os.path.join(td, fbc_manager.FBC_VERIFIED_CACHE_FILE)
            self.assertTrue(os.path.isfile(cache_path))

            with mock.patch.object(fbc_manager, "normalize_platform_arch", return_value=("darwin", "arm64")), \
                 mock.patch.object(fbc_manager, "download_and_install_fbc") as mock_dl:
                res2 = fbc_manager.ensure_fbc_available(
                    td,
                    target_version="2.2.0",
                    allow_download=True,
                    check_github=True,
                    include_system_path=False,
                )
            self.assertTrue(res2["ok"])
            self.assertFalse(res2["downloaded"])
            self.assertEqual(res2["source"], "verified_cache")
            mock_dl.assert_not_called()

    def test_download_rejects_corrupted_archive_digest(self):
        with tempfile.TemporaryDirectory() as td:
            release_payload = {
                "tag_name": "v2.2.0",
                "assets": [
                    {
                        "name": "fbc-darwin-arm64.zip",
                        "size": 10,
                        "digest": "sha256:" + ("0" * 64),
                        "browser_download_url": "https://example.invalid/fbc-darwin-arm64.zip",
                    }
                ],
            }
            with mock.patch("core.updater.socket.getaddrinfo", return_value=_FAKE_PUBLIC_DNS), \
                 mock.patch.object(fbc_manager, "DEFAULT_ALLOWED_UPDATE_HOSTS", ("example.invalid",)), \
                 mock.patch.object(fbc_manager, "normalize_platform_arch", return_value=("darwin", "arm64")), \
                 mock.patch.object(fbc_manager, "fetch_github_release", return_value=release_payload), \
                 mock.patch.object(fbc_manager.urllib.request, "urlopen", return_value=_FakeHttpResponse(b"corrupted")):
                with self.assertRaises(RuntimeError) as ctx:
                    fbc_manager.download_and_install_fbc(td, target_version="2.2.0")
            self.assertIn("SHA256 mismatch", str(ctx.exception))

    def test_ensure_fbc_available_rejects_outdated_and_triggers_download(self):
        if os.name == "nt":
            self.skipTest("Unix shell mock binary test")

        with tempfile.TemporaryDirectory() as td:
            old_fbc = os.path.join(td, "fbc")
            _make_fake_fbc_script(old_fbc, "fbc version 1.74.0 (go1.22.0) : 1111111")

            fake_dl_result = {
                "ok": True,
                "path": old_fbc,
                "version": "2.1.1",
                "md5": "7b59c71d33402c3103bf8166c72a7f4a",
                "sha256": "500c73124cc63a827bf0fb908a9a53d3f2bbf72f3000c1ca87c656705eb9187e",
                "source": "github_download",
                "downloaded": True,
                "reason": "",
                "error": "",
            }
            with mock.patch.object(fbc_manager, "download_and_install_fbc", return_value=fake_dl_result) as mock_dl:
                res = fbc_manager.ensure_fbc_available(
                    td,
                    allow_download=True,
                    check_github=False,
                    include_system_path=False,
                )
            self.assertTrue(res["ok"])
            self.assertTrue(res["downloaded"])
            self.assertEqual(res["reason"], "unverified_binary_hash")
            mock_dl.assert_called_once()

    def test_copy_stream_limited_enforces_limit(self):
        src = io.BytesIO(b"abcdefghij")
        dst = io.BytesIO()
        fbc_manager._copy_stream_limited(src, dst, max_bytes=10)
        self.assertEqual(dst.getvalue(), b"abcdefghij")

        src_big = io.BytesIO(b"0123456789X")
        dst_big = io.BytesIO()
        with self.assertRaises(RuntimeError):
            fbc_manager._copy_stream_limited(src_big, dst_big, max_bytes=10)

    def test_download_and_install_fbc_pre_cancelled(self):
        import threading

        ev = threading.Event()
        ev.set()
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(fbc_manager, "fetch_github_release") as mock_fetch:
                with self.assertRaises(fbc_manager.FbcDownloadCancelledError):
                    fbc_manager.download_and_install_fbc(td, cancel_event=ev)
            mock_fetch.assert_not_called()

    def test_verify_binary_does_not_cache_unhashed_github_release(self):
        with tempfile.TemporaryDirectory() as td:
            info = {
                "is_fb2cng": True,
                "compatible": True,
                "version": "2.99.1",
                "md5": "a" * 32,
                "sha256": "b" * 64,
            }
            release_payload = {
                "tag_name": "v2.99.1",
                "assets": [
                    {
                        "name": "fbc-darwin-arm64.zip",
                        "browser_download_url": "https://example.invalid/fbc-darwin-arm64.zip",
                    }
                ],
            }
            with mock.patch.object(fbc_manager, "normalize_platform_arch", return_value=("darwin", "arm64")), \
                 mock.patch.object(fbc_manager, "fetch_github_release", return_value=release_payload), \
                 mock.patch.object(fbc_manager, "fetch_release_checksums", return_value={}):
                res = fbc_manager.verify_binary_against_github(info, user_data_dir=td, check_github=True)
            self.assertFalse(res["verified"])
            self.assertTrue(res["unverified"])
            self.assertEqual(res["source"], "github_release_unhashed")
            self.assertFalse(os.path.exists(os.path.join(td, fbc_manager.FBC_VERIFIED_CACHE_FILE)))

    def test_download_rejects_plain_http_url(self):
        with tempfile.TemporaryDirectory() as td:
            release_payload = {
                "tag_name": "v2.2.0",
                "assets": [
                    {
                        "name": "fbc-darwin-arm64.zip",
                        "size": 10,
                        "browser_download_url": "http://example.invalid/fbc-darwin-arm64.zip",
                    }
                ],
            }
            with mock.patch.object(fbc_manager, "normalize_platform_arch", return_value=("darwin", "arm64")), \
                 mock.patch.object(fbc_manager, "fetch_github_release", return_value=release_payload):
                with self.assertRaises(RuntimeError) as ctx:
                    fbc_manager.download_and_install_fbc(td, target_version="2.2.0")
            self.assertIn("Unsupported download URL scheme", str(ctx.exception))

    def test_download_fbc_enforces_size_limit_and_handles_bad_content_length(self):
        with tempfile.TemporaryDirectory() as td:
            release_payload = {
                "tag_name": "v2.2.0",
                "assets": [
                    {
                        "name": "fbc-darwin-arm64.zip",
                        "size": 10,
                        "browser_download_url": "https://example.invalid/fbc-darwin-arm64.zip",
                    }
                ],
            }
            bad_cl_big = _FakeHttpResponse(b"0123456789X", headers={"Content-Length": "invalid"})
            with mock.patch("core.updater.socket.getaddrinfo", return_value=_FAKE_PUBLIC_DNS), \
                 mock.patch.object(fbc_manager, "DEFAULT_ALLOWED_UPDATE_HOSTS", ("example.invalid",)), \
                 mock.patch.object(fbc_manager, "MAX_ARCHIVE_BIN_BYTES", 10), \
                 mock.patch.object(fbc_manager, "normalize_platform_arch", return_value=("darwin", "arm64")), \
                 mock.patch.object(fbc_manager, "fetch_github_release", return_value=release_payload), \
                 mock.patch.object(fbc_manager.urllib.request, "urlopen", return_value=bad_cl_big):
                with self.assertRaises(RuntimeError) as ctx:
                    fbc_manager.download_and_install_fbc(td, target_version="2.2.0")
            self.assertIn("size limit", str(ctx.exception))

    def test_verify_binary_marks_unverified_on_github_rate_limit_or_offline(self):
        info = {
            "is_fb2cng": True,
            "compatible": True,
            "version": "2.99.5",
            "md5": "c" * 32,
            "sha256": "d" * 64,
        }
        err_403 = urllib.error.HTTPError("https://api.github.com/test", 403, "Rate Limit", {}, None)
        with mock.patch.object(fbc_manager, "fetch_github_release", side_effect=err_403):
            res_403 = fbc_manager.verify_binary_against_github(info, check_github=True)
        self.assertFalse(res_403["verified"])
        self.assertTrue(res_403["unverified"])
        self.assertEqual(res_403["reason"], "github_unavailable")

        with mock.patch.object(fbc_manager, "fetch_github_release", side_effect=OSError("offline")):
            res_off = fbc_manager.verify_binary_against_github(info, check_github=True)
        self.assertFalse(res_off["verified"])
        self.assertTrue(res_off["unverified"])
        self.assertEqual(res_off["reason"], "github_unavailable")

    def test_download_and_install_fbc_fails_closed_without_checksum_before_exec(self):
        with tempfile.TemporaryDirectory() as td:
            zip_buf = io.BytesIO()
            with zipfile.ZipFile(zip_buf, "w") as zf:
                zf.writestr("fbc", b"#!/bin/sh\necho fake\n")
            zip_bytes = zip_buf.getvalue()

            release_payload = {
                "tag_name": "v2.9.9",
                "assets": [
                    {
                        "name": "fbc-darwin-arm64.zip",
                        "size": len(zip_bytes),
                        "browser_download_url": "https://example.invalid/fbc-darwin-arm64.zip",
                    }
                ],
            }
            with mock.patch("core.updater.socket.getaddrinfo", return_value=_FAKE_PUBLIC_DNS), \
                 mock.patch.object(fbc_manager, "DEFAULT_ALLOWED_UPDATE_HOSTS", ("example.invalid",)), \
                 mock.patch.object(fbc_manager, "normalize_platform_arch", return_value=("darwin", "arm64")), \
                 mock.patch.object(fbc_manager, "fetch_github_release", return_value=release_payload), \
                 mock.patch.object(fbc_manager, "fetch_release_checksums", return_value={}), \
                 mock.patch.object(fbc_manager.urllib.request, "urlopen", return_value=_FakeHttpResponse(zip_bytes)), \
                 mock.patch.object(fbc_manager, "inspect_fbc_binary") as mock_inspect:
                with self.assertRaises(RuntimeError) as ctx:
                    fbc_manager.download_and_install_fbc(td, target_version="2.9.9")
            self.assertIn("Missing SHA256/MD5 checksum", str(ctx.exception))
            mock_inspect.assert_not_called()

    def test_download_and_install_fbc_rejects_known_hash_mismatch_before_exec(self):
        with tempfile.TemporaryDirectory() as td:
            zip_buf = io.BytesIO()
            with zipfile.ZipFile(zip_buf, "w") as zf:
                zf.writestr("fbc", b"tampered-binary-payload")
            zip_bytes = zip_buf.getvalue()
            zip_sha256 = hashlib.sha256(zip_bytes).hexdigest()

            release_payload = {
                "tag_name": "v2.1.1",
                "assets": [
                    {
                        "name": "fbc-darwin-arm64.zip",
                        "size": len(zip_bytes),
                        "digest": f"sha256:{zip_sha256}",
                        "browser_download_url": "https://example.invalid/fbc-darwin-arm64.zip",
                    }
                ],
            }
            with mock.patch("core.updater.socket.getaddrinfo", return_value=_FAKE_PUBLIC_DNS), \
                 mock.patch.object(fbc_manager, "DEFAULT_ALLOWED_UPDATE_HOSTS", ("example.invalid",)), \
                 mock.patch.object(fbc_manager, "normalize_platform_arch", return_value=("darwin", "arm64")), \
                 mock.patch.object(fbc_manager, "fetch_github_release", return_value=release_payload), \
                 mock.patch.object(fbc_manager.urllib.request, "urlopen", return_value=_FakeHttpResponse(zip_bytes)), \
                 mock.patch.object(fbc_manager, "inspect_fbc_binary") as mock_inspect:
                with self.assertRaises(RuntimeError) as ctx:
                    fbc_manager.download_and_install_fbc(td, target_version="2.1.1")
            self.assertIn("mismatch", str(ctx.exception).lower())
            mock_inspect.assert_not_called()

    def test_classify_fbc_version_and_source_scope(self):
        self.assertEqual(fbc_manager.classify_fbc_version("2.1.1", target_version="2.1.1"), "exact_match")
        self.assertEqual(fbc_manager.classify_fbc_version("2.2.1", target_version="2.1.1"), "newer_untested")
        self.assertEqual(
            fbc_manager.classify_fbc_version("2.1.1", target_version="2.2.0", min_version="2.1.1"),
            "older_compatible",
        )
        self.assertEqual(fbc_manager.classify_fbc_version("2.1.0", target_version="2.1.1"), "older_incompatible")
        self.assertEqual(fbc_manager.classify_fbc_version("3.0.0", target_version="2.1.1"), "older_incompatible")
        self.assertEqual(fbc_manager.classify_fbc_version("not-a-ver", target_version="2.1.1"), "invalid")

        with tempfile.TemporaryDirectory() as td:
            managed_p = os.path.join(td, "fbc")
            custom_p = os.path.join(td, "custom", "fbc")
            sys_p = os.path.join(td, "sys", "fbc")
            self.assertEqual(
                fbc_manager.get_fbc_source_scope(custom_p, user_data_dir=td, custom_fbc_path=custom_p),
                "custom",
            )
            self.assertEqual(
                fbc_manager.get_fbc_source_scope(managed_p, user_data_dir=td),
                "managed",
            )
            self.assertEqual(
                fbc_manager.get_fbc_source_scope(sys_p, user_data_dir=td),
                "system",
            )

    def test_download_and_install_fbc_404_hard_stop_without_latest_fallback(self):
        err_404 = urllib.error.HTTPError("https://api.github.com/test", 404, "Not Found", {}, None)
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(fbc_manager, "normalize_platform_arch", return_value=("darwin", "arm64")), \
                 mock.patch.object(fbc_manager, "fetch_github_release", side_effect=err_404) as mock_fetch:
                with self.assertRaises(fbc_manager.FbcPinnedReleaseMissingError) as ctx:
                    fbc_manager.download_and_install_fbc(td, target_version="2.1.1")
            self.assertEqual(ctx.exception.target_version, "2.1.1")
            mock_fetch.assert_called_once_with(version="2.1.1", timeout=mock.ANY)

    def test_download_and_install_fbc_restores_backup_on_replace_failure(self):
        if os.name == "nt":
            self.skipTest("Unix shell mock binary test")

        with tempfile.TemporaryDirectory() as td:
            existing_path = os.path.join(td, "fbc")
            with open(existing_path, "wb") as fh:
                fh.write(b"ORIGINAL_BINARY_CONTENT")

            fake_bin_content = (
                b"#!/bin/sh\n"
                b"echo 'fbc version 2.2.0 (go1.27.4) : deadbeef1234567890'\n"
            )
            zip_buf = io.BytesIO()
            with zipfile.ZipFile(zip_buf, "w") as zf:
                zf.writestr("fbc", fake_bin_content)
            zip_bytes = zip_buf.getvalue()
            zip_sha256 = hashlib.sha256(zip_bytes).hexdigest()
            release_payload = {
                "tag_name": "v2.2.0",
                "assets": [
                    {
                        "name": "fbc-darwin-arm64.zip",
                        "size": len(zip_bytes),
                        "digest": f"sha256:{zip_sha256}",
                        "browser_download_url": "https://example.invalid/fbc-darwin-arm64.zip",
                    }
                ],
            }

            with mock.patch("core.updater.socket.getaddrinfo", return_value=_FAKE_PUBLIC_DNS), \
                 mock.patch.object(fbc_manager, "DEFAULT_ALLOWED_UPDATE_HOSTS", ("example.invalid",)), \
                 mock.patch.object(fbc_manager, "normalize_platform_arch", return_value=("darwin", "arm64")), \
                 mock.patch.object(fbc_manager, "fetch_github_release", return_value=release_payload), \
                 mock.patch.object(fbc_manager.urllib.request, "urlopen", return_value=_FakeHttpResponse(zip_bytes)), \
                 mock.patch("core.fb2cng_github.atomic_replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    fbc_manager.download_and_install_fbc(td, target_version="2.2.0")

            with open(existing_path, "rb") as fh:
                self.assertEqual(fh.read(), b"ORIGINAL_BINARY_CONTENT")
            self.assertFalse(os.path.exists(existing_path + ".bak"))

    def test_ensure_fbc_available_mismatch_force_download_and_404_result(self):
        if os.name == "nt":
            self.skipTest("Unix shell mock binary test")

        with tempfile.TemporaryDirectory() as td:
            fbc_221 = os.path.join(td, "fbc")
            _make_fake_fbc_script(fbc_221, "fbc version 2.2.1 (go1.27.4) : aabbccdd")
            reg = fbc_manager.register_user_selected_fbc(fbc_221, user_data_dir=td, target_version="2.1.1")
            self.assertTrue(reg["ok"])
            self.assertTrue(reg["mismatch"])
            self.assertEqual(reg["version_status"], "newer_untested")

            # 1. Без force_download возвращается mismatch=True без перезаписи
            with mock.patch.object(fbc_manager, "download_and_install_fbc") as mock_dl:
                res = fbc_manager.ensure_fbc_available(
                    td,
                    target_version="2.1.1",
                    allow_download=True,
                    check_github=False,
                    include_system_path=False,
                )
            self.assertTrue(res["ok"])
            self.assertTrue(res["mismatch"])
            self.assertEqual(res["version"], "2.2.1")
            self.assertEqual(res["version_status"], "newer_untested")
            self.assertFalse(res["downloaded"])
            mock_dl.assert_not_called()

            # 2. С force_download=True скачивается целевая версия со статусом downloading:version_switch
            statuses = []
            fake_dl = {
                "ok": True,
                "path": fbc_221,
                "version": "2.1.1",
                "target_version": "2.1.1",
                "version_status": "exact_match",
                "mismatch": False,
                "source_scope": "managed",
                "source": "github_download",
                "downloaded": True,
                "reason": "",
                "error": "",
            }
            with mock.patch.object(fbc_manager, "download_and_install_fbc", return_value=fake_dl) as mock_dl:
                res_sw = fbc_manager.ensure_fbc_available(
                    td,
                    target_version="2.1.1",
                    allow_download=True,
                    force_download=True,
                    status_callback=statuses.append,
                )
            self.assertTrue(res_sw["ok"])
            self.assertFalse(res_sw["mismatch"])
            self.assertIn("downloading:version_switch", statuses)
            mock_dl.assert_called_once()

            # 3. При HTTP 404 (FbcPinnedReleaseMissingError) возвращается pinned_release_missing=True
            with mock.patch.object(
                fbc_manager,
                "download_and_install_fbc",
                side_effect=fbc_manager.FbcPinnedReleaseMissingError("404", target_version="2.1.1"),
            ):
                res_404 = fbc_manager.ensure_fbc_available(
                    td,
                    target_version="2.1.1",
                    allow_download=True,
                    force_download=True,
                )
            self.assertFalse(res_404["ok"])
            self.assertTrue(res_404["pinned_release_missing"])
            self.assertEqual(res_404["reason"], "pinned_release_missing")
            self.assertEqual(res_404["target_version"], "2.1.1")

    def test_resolve_local_fbc_prefers_managed_exact_match_over_system_mismatch(self):
        if os.name == "nt":
            self.skipTest("Unix shell mock binary test")

        with tempfile.TemporaryDirectory() as td:
            dir_usr = os.path.join(td, "usr")
            dir_sys = os.path.join(td, "sys")
            os.makedirs(dir_usr)
            os.makedirs(dir_sys)
            p_usr = _make_fake_fbc_script(os.path.join(dir_usr, "fbc"), "fbc version 2.1.1 (go1.27.4) : 1111111")
            p_sys = _make_fake_fbc_script(os.path.join(dir_sys, "fbc"), "fbc version 2.2.1 (go1.27.4) : 2222222")
            fbc_manager.register_user_selected_fbc(p_usr, user_data_dir=dir_usr, target_version="2.1.1")
            fbc_manager.register_user_selected_fbc(p_sys, user_data_dir=dir_usr, target_version="2.1.1")

            with mock.patch.object(fbc_manager, "normalize_platform_arch", return_value=("linux", "amd64")), \
                 mock.patch.dict(os.environ, {"PATH": dir_sys}), \
                 mock.patch.object(fbc_manager.shutil, "which", return_value=p_sys):
                found = fbc_manager.resolve_local_fbc(
                    user_data_dir=dir_usr,
                    include_system_path=True,
                    target_version="2.1.1",
                )
            self.assertIsNotNone(found)
            self.assertEqual(os.path.realpath(found["path"]), os.path.realpath(p_usr))
            self.assertFalse(found["mismatch"])
            self.assertEqual(found["source_scope"], "managed")

    def test_register_user_selected_fbc_rejects_invalid_and_incompatible(self):
        if os.name == "nt":
            self.skipTest("Unix shell mock binary test")

        with tempfile.TemporaryDirectory() as td:
            bad = _make_fake_fbc_script(os.path.join(td, "not_fbc"), "FreeBASIC Compiler 1.10.1")
            r_bad = fbc_manager.register_user_selected_fbc(bad, user_data_dir=td)
            self.assertFalse(r_bad["ok"])
            self.assertEqual(r_bad["reason"], "not_fb2cng")

            old = _make_fake_fbc_script(os.path.join(td, "old_fbc"), "fbc version 1.74.0 (go1.20) : 0000")
            r_old = fbc_manager.register_user_selected_fbc(old, user_data_dir=td)
            self.assertFalse(r_old["ok"])
            self.assertEqual(r_old["reason"], "incompatible_version")

    def test_known_hashes_include_v230_for_all_platforms(self):
        self.assertEqual(fbc_manager.FBC_TARGET_VERSION, "2.3.0")
        self.assertEqual(fbc_manager.FBC_MIN_VERSION, "2.1.1")
        for os_name, arch in (
            ("darwin", "arm64"),
            ("darwin", "amd64"),
            ("windows", "amd64"),
            ("windows", "arm64"),
            ("linux", "amd64"),
            ("linux", "arm64"),
        ):
            entry = fbc_manager.KNOWN_FBC_HASHES.get(("2.3.0", f"{os_name}-{arch}"))
            self.assertIsNotNone(entry, f"Missing 2.3.0 hash for {os_name}-{arch}")
            info = {
                "is_fb2cng": True,
                "compatible": True,
                "version": "2.3.0",
                "md5": entry["md5"],
                "sha256": entry["sha256"],
            }
            with mock.patch.object(fbc_manager, "normalize_platform_arch", return_value=(os_name, arch)):
                res = fbc_manager.verify_binary_against_github(info, check_github=False)
            self.assertTrue(res["verified"])
            self.assertEqual(res["source"], "known_md5")

    def test_ensure_fbc_available_auto_upgrades_managed_older_and_falls_back_offline(self):
        if os.name == "nt":
            self.skipTest("Unix shell mock binary test")

        with tempfile.TemporaryDirectory() as td:
            fbc_211 = os.path.join(td, "fbc")
            _make_fake_fbc_script(fbc_211, "fbc version 2.1.1 (go1.27.4) : d218bd92")
            fbc_manager.register_user_selected_fbc(fbc_211, user_data_dir=td, target_version="2.3.0")

            # 1. Онлайн: managed 2.1.1 автоматически обновляется до 2.3.0 со статусом downloading:outdated_version
            statuses = []
            fake_dl = {
                "ok": True,
                "path": fbc_211,
                "version": "2.3.0",
                "target_version": "2.3.0",
                "version_status": "exact_match",
                "mismatch": False,
                "source_scope": "managed",
                "source": "github_download",
                "downloaded": True,
                "reason": "",
                "error": "",
            }
            with mock.patch.object(fbc_manager, "normalize_platform_arch", return_value=("linux", "amd64")), \
                 mock.patch.object(fbc_manager, "download_and_install_fbc", return_value=fake_dl) as mock_dl:
                res = fbc_manager.ensure_fbc_available(
                    td,
                    target_version="2.3.0",
                    allow_download=True,
                    check_github=False,
                    include_system_path=False,
                    status_callback=statuses.append,
                )
            self.assertTrue(res["ok"])
            self.assertTrue(res["downloaded"])
            self.assertEqual(res["version"], "2.3.0")
            self.assertEqual(res["upgraded_from"], "2.1.1")
            self.assertEqual(res["reason"], "outdated_version")
            self.assertIn("downloading:outdated_version", statuses)
            mock_dl.assert_called_once()

            # 2. Оффлайн (сетевая ошибка): fallback на локальный 2.1.1 с upgrade_deferred=True
            with mock.patch.object(fbc_manager, "normalize_platform_arch", return_value=("linux", "amd64")), \
                 mock.patch.object(
                     fbc_manager,
                     "download_and_install_fbc",
                     side_effect=OSError("network unreachable"),
                 ):
                res_off = fbc_manager.ensure_fbc_available(
                    td,
                    target_version="2.3.0",
                    allow_download=True,
                    check_github=False,
                    include_system_path=False,
                )
            self.assertTrue(res_off["ok"])
            self.assertFalse(res_off["downloaded"])
            self.assertTrue(res_off["upgrade_deferred"])
            self.assertEqual(res_off["version"], "2.1.1")
            self.assertIn("network unreachable", res_off["upgrade_error"])

            # 3. Отмена загрузки пользователем: fallback на локальный 2.1.1 с upgrade_cancelled=True
            with mock.patch.object(fbc_manager, "normalize_platform_arch", return_value=("linux", "amd64")), \
                 mock.patch.object(
                     fbc_manager,
                     "download_and_install_fbc",
                     side_effect=fbc_manager.FbcDownloadCancelledError("Cancelled"),
                 ):
                res_cancel = fbc_manager.ensure_fbc_available(
                    td,
                    target_version="2.3.0",
                    allow_download=True,
                    check_github=False,
                    include_system_path=False,
                )
            self.assertTrue(res_cancel["ok"])
            self.assertTrue(res_cancel["upgrade_deferred"])
            self.assertTrue(res_cancel["upgrade_cancelled"])
            self.assertEqual(res_cancel["version"], "2.1.1")

            # 4. Пользовательский путь (custom_fbc_path): НЕ автообновляется, возвращается для диалога выбора
            custom_dir = os.path.join(td, "custom")
            os.makedirs(custom_dir)
            custom_211 = os.path.join(custom_dir, "fbc")
            _make_fake_fbc_script(custom_211, "fbc version 2.1.1 (go1.27.4) : d218bd92")
            fbc_manager.register_user_selected_fbc(custom_211, user_data_dir=td, target_version="2.3.0")
            with mock.patch.object(fbc_manager, "normalize_platform_arch", return_value=("linux", "amd64")), \
                 mock.patch.object(fbc_manager, "download_and_install_fbc") as mock_dl_custom:
                res_custom = fbc_manager.ensure_fbc_available(
                    td,
                    target_version="2.3.0",
                    allow_download=True,
                    check_github=False,
                    include_system_path=False,
                    custom_fbc_path=custom_211,
                )
            self.assertTrue(res_custom["ok"])
            self.assertTrue(res_custom["mismatch"])
            self.assertEqual(res_custom["source_scope"], "custom")
            self.assertFalse(res_custom.get("upgrade_deferred", False))
            mock_dl_custom.assert_not_called()


if __name__ == "__main__":
    unittest.main()
