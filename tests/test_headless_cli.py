"""Тесты Headless CLI (versto_cli.py) и отсутствия жёсткой зависимости headless-ядра от PyQt6."""

import ast
import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import versto_cli
from core.version import __version__

# Единственный Qt-слой внутри core/ — пакет core/workers/
_QT_ONLY_CORE_MODULES: set[str] = set()


class TestCoreHeadlessDecoupling(unittest.TestCase):
    def test_no_unguarded_top_level_pyqt6_imports_in_headless_core_and_cli(self):
        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        files_to_check = [os.path.join(repo_root, "versto_cli.py")]
        core_dir = os.path.join(repo_root, "core")
        for cur_dir, _subdirs, fnames in os.walk(core_dir):
            for fn in sorted(fnames):
                if not fn.endswith(".py"):
                    continue
                rel = os.path.relpath(os.path.join(cur_dir, fn), core_dir).replace(os.sep, "/")
                if rel in _QT_ONLY_CORE_MODULES or rel.startswith("workers/"):
                    continue
                files_to_check.append(os.path.join(cur_dir, fn))

        offenders = []
        for fp in files_to_check:
            with open(fp, encoding="utf-8") as fh:
                tree = ast.parse(fh.read(), filename=fp)
            # Проверяем только верхнеуровневые Import/ImportFrom вне try/except
            for node in tree.body:
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name.startswith("PyQt6"):
                            offenders.append(os.path.relpath(fp, repo_root))
                elif isinstance(node, ast.ImportFrom):
                    if (node.module or "").startswith("PyQt6"):
                        offenders.append(os.path.relpath(fp, repo_root))

        self.assertEqual(offenders, [], f"Unguarded top-level PyQt6 imports in headless modules: {offenders}")

    def test_fbc_cli_imports_in_subprocess_with_pyqt6_blocked(self):
        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        code = (
            "import sys; sys.modules['PyQt6'] = None; sys.modules['PyQt6.QtCore'] = None; "
            "import versto_cli, core.ai, core.feeds, core.i18n, core.watch_folder, core.lan_server; "
            "print(versto_cli.__version__)"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=repo_root,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, f"stderr: {proc.stderr}")
        self.assertEqual(proc.stdout.strip(), __version__)


class TestFbcCliCommands(unittest.TestCase):
    def test_version_flag(self):
        parser = versto_cli.build_parser()
        buf = io.StringIO()
        with redirect_stdout(buf), self.assertRaises(SystemExit) as ctx:
            parser.parse_args(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn(__version__, buf.getvalue())

    def test_ai_check_subcommand(self):
        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch("versto_cli.test_llm_connection", return_value=(True, "Ollama OK (1 model)")),
                patch("versto_cli.test_image_connection", return_value=(True, "ComfyUI OK")),
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = versto_cli.main(["--data-dir", tmp, "ai-check", "--target", "all"])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("[OK] LLM: Ollama OK", out)
        self.assertIn("[OK] Image AI: ComfyUI OK", out)

    def test_convert_subcommand_invokes_converter(self):
        with tempfile.TemporaryDirectory() as tmp:
            fb2_path = os.path.join(tmp, "sample.fb2")
            with open(fb2_path, "w", encoding="utf-8") as fh:
                fh.write(
                    '<?xml version="1.0" encoding="utf-8"?>'
                    '<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">'
                    "<description><title-info><book-title>CLI Test</book-title></title-info></description>"
                    "<body><section><p>Hello headless world.</p></section></body>"
                    "</FictionBook>"
                )
            fake_fbc = os.path.join(tmp, "fbc")
            with open(fake_fbc, "wb") as fh:
                fh.write(b"fake")
            out_dir = os.path.join(tmp, "out")
            expected_out = os.path.join(out_dir, "CLI Test.epub")

            with patch("versto_cli.convert_book_file", return_value=[expected_out]) as mock_conv:
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = versto_cli.main([
                        "--data-dir", tmp,
                        "--fbc", fake_fbc,
                        "convert", fb2_path,
                        "--to", "epub3",
                        "--out", out_dir,
                    ])
            self.assertEqual(rc, 0)
            mock_conv.assert_called_once()
            self.assertIn("[OK]", buf.getvalue())

    def test_watch_once_subcommand_with_no_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_fbc = os.path.join(tmp, "fbc")
            with open(fake_fbc, "wb") as fh:
                fh.write(b"fake")
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = versto_cli.main(["--data-dir", tmp, "--fbc", fake_fbc, "watch", "--once"])
            self.assertEqual(rc, 0)
            self.assertIn("Watch pass: rules=0", buf.getvalue())

    def test_load_cli_runtime_copies_config_yaml_to_base_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            rt = versto_cli.load_cli_runtime(data_dir=tmp)
            expected_cfg = os.path.join(os.path.abspath(tmp), "config.yaml")
            self.assertEqual(rt["fbc_config"], expected_cfg)
            self.assertTrue(os.path.isfile(expected_cfg))

    def test_ai_check_all_skips_unconfigured_tts(self):
        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch("versto_cli.test_llm_connection", return_value=(True, "Ollama OK")),
                patch("versto_cli.test_image_connection", return_value=(True, "ComfyUI OK")),
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = versto_cli.main(["--data-dir", tmp, "ai-check", "--target", "all"])
            self.assertEqual(rc, 0)
            self.assertIn("[SKIP] TTS:", buf.getvalue())

    def test_serve_subcommand_starts_and_stops_cleanly(self):
        class _FakeServer:
            def __init__(self, **kwargs):
                self.kwargs = kwargs
                self.auth_mode = kwargs.get("auth_mode", "token")
                self.opds_enabled = kwargs.get("opds_enabled", True)
                self.started = False
                self.stopped = False

            def start(self, bind_host="0.0.0.0", port=0, fallback_random_port=False):
                self.started = True
                self.bind_host = bind_host
                self.port = port
                return port or 8787

            def build_base_url(self, host_ip):
                return f"http://{host_ip}:8787/"

            def build_opds_url(self, host_ip):
                return f"http://{host_ip}:8787/opds"

            def stop(self):
                self.stopped = True

        created_servers = []

        def _make_server(**kwargs):
            srv = _FakeServer(**kwargs)
            created_servers.append(srv)
            return srv

        def _immediate_cancel(cancel_event):
            cancel_event.set()

        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch("core.lan_server.LanDeliveryServer", side_effect=_make_server),
                patch("core.lan_server.get_lan_ipv4_addresses", return_value=["192.168.1.50"]),
                patch("versto_cli._install_signal_handlers", side_effect=_immediate_cancel),
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = versto_cli.main([
                        "--data-dir", tmp,
                        "serve",
                        "--bind", "127.0.0.1",
                        "--port", "8899",
                        "--auth", "token",
                        "--token", "tok123",
                    ])
        self.assertEqual(rc, 0)
        self.assertEqual(len(created_servers), 1)
        srv = created_servers[0]
        self.assertTrue(srv.started)
        self.assertTrue(srv.stopped)
        self.assertEqual(srv.bind_host, "127.0.0.1")
        self.assertEqual(srv.port, 8899)
        self.assertEqual(srv.kwargs["auth_mode"], "token")
        self.assertIn("OPDS 1.2", buf.getvalue())

    def test_tts_subcommand_invokes_export_book_to_m4b(self):
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as tmp:
            fb2_path = os.path.join(tmp, "story.fb2")
            with open(fb2_path, "w", encoding="utf-8") as fh:
                fh.write(
                    '<?xml version="1.0" encoding="utf-8"?>'
                    '<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">'
                    "<description><title-info><book-title>TTS Story</book-title></title-info></description>"
                    "<body><section><title><p>Глава 1</p></title><p>Текст первой главы.</p></section></body>"
                    "</FictionBook>"
                )
            out_m4b = os.path.join(tmp, "story.m4b")
            fake_res = SimpleNamespace(
                output_path=out_m4b,
                chapters=[SimpleNamespace(title="Глава 1")],
                total_duration_ms=12345,
                has_cover=True,
            )
            with patch("core.ai.tts.export_book_to_m4b", return_value=fake_res) as mock_export:
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = versto_cli.main([
                        "--data-dir", tmp,
                        "tts", fb2_path,
                        "--out", out_m4b,
                        "--engine", "edge_tts",
                        "--chapters", "1",
                    ])
        self.assertEqual(rc, 0)
        mock_export.assert_called_once()
        kwargs = mock_export.call_args.kwargs
        self.assertEqual(kwargs["engine"], "edge_tts")
        self.assertEqual(kwargs["chapter_indices"], [1])
        self.assertIn("Audiobook saved:", buf.getvalue())

    def test_xray_subcommand_exports_fb2_and_kindle_sidecar(self):
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as tmp:
            fb2_path = os.path.join(tmp, "novel.fb2")
            with open(fb2_path, "w", encoding="utf-8") as fh:
                fh.write(
                    '<?xml version="1.0" encoding="utf-8"?>'
                    '<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">'
                    "<description><title-info><book-title>XRay Novel</book-title></title-info></description>"
                    "<body><section><p>Андрей Болконский и Пьер Безухов.</p></section></body>"
                    "</FictionBook>"
                )
            out_fb2 = os.path.join(tmp, "novel_xray.fb2")
            out_asc = os.path.join(tmp, "XRAY.entities.FBCXRAY001.asc")
            fake_glossary = SimpleNamespace(entities=[SimpleNamespace(name="Пьер")], chapters_analyzed=1, used_llm=False)
            fake_ww = SimpleNamespace(hints=[SimpleNamespace(word="эполеты")], source_lang="ru")
            with (
                patch("core.ai.xray.generate_xray_glossary", return_value=fake_glossary) as mock_gl,
                patch("core.ai.xray.generate_wordwise_hints", return_value=fake_ww) as mock_ww,
                patch("core.ai.xray.export_kindle_xray_sqlite", return_value=out_asc) as mock_asc,
                patch("core.ai.xray.inject_xray_and_wordwise_into_fb2", return_value=b"<FictionBook/>") as mock_inj,
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = versto_cli.main([
                        "--data-dir", tmp,
                        "xray", fb2_path,
                        "--no-llm",
                        "--wordwise",
                        "--out-fb2", out_fb2,
                        "--kindle-asc", out_asc,
                    ])
            self.assertEqual(rc, 0)
            mock_gl.assert_called_once()
            mock_ww.assert_called_once()
            mock_asc.assert_called_once()
            mock_inj.assert_called_once()
            self.assertTrue(os.path.isfile(out_fb2))
            out = buf.getvalue()
            self.assertIn("X-Ray: 1 entries", out)
            self.assertIn("Word Wise: 1 rare word(s)", out)
            self.assertIn("FB2 with glossary saved:", out)

    def test_update_fbc_subcommand(self):
        with tempfile.TemporaryDirectory() as tmp:
            ok_res = {
                "ok": True,
                "path": os.path.join(tmp, "fbc"),
                "version": "2.3.0",
                "downloaded": True,
                "upgraded_from": "2.1.1",
            }
            with patch("versto_cli.ensure_fbc_available", return_value=ok_res) as mock_ens:
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = versto_cli.main(["--data-dir", tmp, "update-fbc"])
            self.assertEqual(rc, 0)
            mock_ens.assert_called_once()
            self.assertIn("v2.1.1 -> v2.3.0", buf.getvalue())

            deferred_res = {
                "ok": True,
                "path": os.path.join(tmp, "fbc"),
                "version": "2.1.1",
                "downloaded": False,
                "upgrade_deferred": True,
                "upgrade_error": "offline",
            }
            with patch("versto_cli.ensure_fbc_available", return_value=deferred_res):
                rc_off = versto_cli.main(["--data-dir", tmp, "update-fbc"])
            self.assertEqual(rc_off, 1)

    def test_feeds_subcommand_requires_action_or_daemon(self):
        buf = io.StringIO()
        with patch("sys.stderr", buf):
            rc = versto_cli.main(["feeds"])
        self.assertEqual(rc, 2)
        self.assertIn("refresh", buf.getvalue())

    def test_feeds_refresh_and_run_due_and_daemon(self):
        from core.feeds.scheduler import FeedRefreshResult
        from core.user_state import UserStateStore
        from core.user_state_feeds import DigestRun

        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "user_state.db")
            store = UserStateStore(db_path)
            feed = store.create_web_feed("https://example.com/rss.xml", title="Example RSS")
            rec_due = store.create_digest_recipe(
                name="Morning Due",
                enabled=True,
                schedule_kind="manual",
                delivery_channel="none",
            )
            rec_skip = store.create_digest_recipe(
                name="Evening Skip",
                enabled=True,
                schedule_kind="manual",
                delivery_channel="none",
            )
            store.upsert_web_feed_item(
                url="https://example.com/post-1",
                title="Post 1",
                feed_id=feed.id,
                source_kind="rss",
                state="inbox",
            )
            store.close()

            # 1) refresh all
            ok_results = [FeedRefreshResult(feed_id=feed.id, title=feed.title, ok=True, new_items=2)]
            with patch("core.feeds.scheduler.refresh_all_enabled_feeds", return_value=ok_results) as mock_all:
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = versto_cli.main(["--data-dir", tmp, "feeds", "refresh"])
            self.assertEqual(rc, 0)
            mock_all.assert_called_once()
            self.assertIn("Feeds refresh: ok=1, new=2, errors=0", buf.getvalue())

            # 2) refresh --feed-id
            with patch("core.feeds.scheduler.refresh_feed", return_value=ok_results[0]) as mock_one:
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = versto_cli.main(["--data-dir", tmp, "feeds", "refresh", "--feed-id", str(feed.id)])
            self.assertEqual(rc, 0)
            mock_one.assert_called_once()

            # 3) refresh error -> exit code 1
            err_results = [FeedRefreshResult(feed_id=feed.id, title=feed.title, ok=False, error="timeout")]
            with patch("core.feeds.scheduler.refresh_all_enabled_feeds", return_value=err_results):
                err_buf = io.StringIO()
                with patch("sys.stderr", err_buf), redirect_stdout(io.StringIO()):
                    rc = versto_cli.main(["--data-dir", tmp, "feeds", "refresh"])
            self.assertEqual(rc, 1)
            self.assertIn("timeout", err_buf.getvalue())

            # 4) run-due: runs only due recipe, skips non-due
            fake_run = DigestRun(
                id=1,
                recipe_id=rec_due.id,
                title="Morning Due",
                articles_count=1,
                fb2_path=os.path.join(tmp, "digests", "morning.fb2"),
                delivery_status="created",
            )
            with (
                patch(
                    "core.feeds.scheduler.is_recipe_due",
                    side_effect=lambda rec, **kw: rec.id == rec_due.id,
                ),
                patch("core.feeds.scheduler.execute_digest_recipe", return_value=fake_run) as mock_exec,
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = versto_cli.main(["--data-dir", tmp, "feeds", "run-due", "--out", os.path.join(tmp, "digests")])
            self.assertEqual(rc, 0)
            mock_exec.assert_called_once()
            self.assertEqual(mock_exec.call_args.args[1].id, rec_due.id)
            self.assertIn("built=1, skipped=1, errors=0", buf.getvalue())

            # 5) run-due error isolation: exception on first recipe does not stop second
            with (
                patch("core.feeds.scheduler.is_recipe_due", return_value=True),
                patch(
                    "core.feeds.scheduler.execute_digest_recipe",
                    side_effect=[RuntimeError("boom"), fake_run],
                ) as mock_exec,
                patch("sys.stderr", io.StringIO()),
                redirect_stdout(io.StringIO()),
            ):
                rc = versto_cli.main(["--data-dir", tmp, "feeds", "run-due"])
            self.assertEqual(rc, 1)
            self.assertEqual(mock_exec.call_count, 2)

            # 6) daemon mode stops cleanly via cancel_event
            def _stop_immediately(cancel_event):
                cancel_event.set()

            with (
                patch("versto_cli._install_signal_handlers", side_effect=_stop_immediately),
                patch("core.feeds.scheduler.refresh_all_enabled_feeds") as mock_r,
                patch("core.feeds.scheduler.execute_digest_recipe") as mock_e,
            ):
                rc = versto_cli.main(["--data-dir", tmp, "feeds", "--daemon", "--interval", "5"])
            self.assertEqual(rc, 0)
            mock_r.assert_not_called()
            mock_e.assert_not_called()
            _ = rec_skip

    def test_feeds_run_due_passes_local_timezone_now(self):
        from datetime import datetime

        from core.user_state import UserStateStore

        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "user_state.db")
            store = UserStateStore(db_path)
            store.create_digest_recipe(
                name="Local Daily",
                enabled=True,
                schedule_kind="daily",
                schedule_config={"time": "07:30"},
                delivery_channel="none",
            )
            store.upsert_web_feed_item(
                url="urn:test:post-tz",
                title="Post TZ",
                source_kind="manual",
                state="inbox",
            )
            store.close()

            seen_now = []

            def _capture_due(_rec, *, now=None, pending_items_count=0):
                seen_now.append(now)
                return False

            with patch("core.feeds.scheduler.is_recipe_due", side_effect=_capture_due):
                with redirect_stdout(io.StringIO()):
                    rc = versto_cli.main(["--data-dir", tmp, "feeds", "run-due"])
            self.assertEqual(rc, 0)
            self.assertEqual(len(seen_now), 1)
            self.assertIsNotNone(seen_now[0].tzinfo)
            self.assertEqual(seen_now[0].utcoffset(), datetime.now().astimezone().utcoffset())


if __name__ == "__main__":
    unittest.main()
