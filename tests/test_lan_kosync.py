"""Прямые unit-тесты обработчика KOReader KOSync (core/lan_kosync_handler.py)."""

from __future__ import annotations

import io
import json
import unittest
from http import HTTPStatus
from unittest.mock import MagicMock

from core.lan_kosync_handler import (
    MAX_KOSYNC_BODY_BYTES,
    _check_kosync_credentials,
    _LanKosyncHandlerMixin,
    _md5_hex,
)


class _FakeOwner:
    def __init__(self, *, auth_mode="none", username="u", password="secret", kosync_enabled=True):
        self.auth_mode = auth_mode
        self.username = username
        self.password = password
        self.kosync_enabled = kosync_enabled
        self.user_state_store = MagicMock()
        self.rate_limit_sec = 0
        self.failure_retry_after = 0
        self.cleared_ips: list[str] = []
        self.failed_ips: list[str] = []
        self.transfers: list[dict] = []
        self.basic_auth_ok = False

    def _check_basic_auth(self, _hdr: str) -> bool:
        return self.basic_auth_ok

    def _is_auth_rate_limited(self, _ip: str) -> int:
        return self.rate_limit_sec

    def _record_auth_failure(self, ip: str) -> int:
        self.failed_ips.append(ip)
        return self.failure_retry_after

    def _clear_auth_failures(self, ip: str) -> None:
        self.cleared_ips.append(ip)

    def _emit_transfer(self, **kwargs) -> None:
        self.transfers.append(kwargs)


class _FakeKosyncHandler(_LanKosyncHandlerMixin):
    def __init__(self, owner: _FakeOwner, *, headers: dict | None = None, body: bytes | None = None):
        self._owner_obj = owner
        self.headers = dict(headers or {})
        if body is not None and "Content-Length" not in self.headers:
            self.headers["Content-Length"] = str(len(body))
        self.rfile = io.BytesIO(body or b"")
        self.client_address = ("192.168.1.42", 54321)
        self.responses: list[tuple[int, dict, dict | None, bool]] = []

    def _owner(self):
        return self._owner_obj

    def _send_bytes(self, status, raw, _content_type, *, extra_headers=None, head_only=False):
        payload = json.loads(raw.decode("utf-8"))
        self.responses.append((int(status), payload, extra_headers, head_only))


class TestLanKosyncHandler(unittest.TestCase):
    def test_check_credentials_basic_md5_plain_and_authorization(self):
        owner = _FakeOwner(auth_mode="basic", username="alice", password="pw!")
        ok_md5, user = _check_kosync_credentials(
            owner, {"x-auth-user": "alice", "x-auth-key": _md5_hex("pw!").upper()}
        )
        self.assertTrue(ok_md5)
        self.assertEqual(user, "alice")

        ok_plain, _ = _check_kosync_credentials(owner, {"X-Auth-User": "alice", "X-Auth-Key": "pw!"})
        self.assertTrue(ok_plain)

        ok_bad, _ = _check_kosync_credentials(owner, {"x-auth-user": "alice", "x-auth-key": "wrong"})
        self.assertFalse(ok_bad)

        owner.basic_auth_ok = True
        ok_hdr, user_hdr = _check_kosync_credentials(owner, {"Authorization": "Basic abc"})
        self.assertTrue(ok_hdr)
        self.assertEqual(user_hdr, "alice")

        owner_none = _FakeOwner(auth_mode="none")
        ok_none, user_none = _check_kosync_credentials(owner_none, {})
        self.assertTrue(ok_none)
        self.assertEqual(user_none, "local")

    def test_disabled_and_healthcheck_endpoints(self):
        disabled_owner = _FakeOwner(kosync_enabled=False)
        h = _FakeKosyncHandler(disabled_owner)
        h._handle_kosync_request(["healthcheck"], method="GET")
        self.assertEqual(h.responses[-1][0], HTTPStatus.NOT_FOUND)

        owner = _FakeOwner()
        h2 = _FakeKosyncHandler(owner)
        h2._handle_kosync_request(["healthcheck"], method="GET")
        self.assertEqual(h2.responses[-1][0], HTTPStatus.OK)
        self.assertEqual(h2.responses[-1][1], {"state": "OK"})

        h2._handle_kosync_request(["healthcheck"], method="POST")
        self.assertEqual(h2.responses[-1][0], HTTPStatus.METHOD_NOT_ALLOWED)

    def test_read_json_body_validation_limits(self):
        owner = _FakeOwner()
        # Missing Content-Length
        h = _FakeKosyncHandler(owner, headers={})
        data, status, _ = h._read_kosync_json_body()
        self.assertIsNone(data)
        self.assertEqual(status, HTTPStatus.LENGTH_REQUIRED)

        # Non-integer Content-Length
        h_bad = _FakeKosyncHandler(owner, headers={"Content-Length": "abc"})
        _, status, _ = h_bad._read_kosync_json_body()
        self.assertEqual(status, HTTPStatus.BAD_REQUEST)

        # Oversized body
        h_big = _FakeKosyncHandler(owner, headers={"Content-Length": str(MAX_KOSYNC_BODY_BYTES + 1)})
        _, status, _ = h_big._read_kosync_json_body()
        self.assertEqual(status, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)

        # Non-object JSON
        h_list = _FakeKosyncHandler(owner, body=b"[1, 2, 3]")
        _, status, _ = h_list._read_kosync_json_body()
        self.assertEqual(status, HTTPStatus.BAD_REQUEST)

    def test_users_create_auth_and_rate_limit(self):
        owner = _FakeOwner(auth_mode="basic", username="reader", password="p1")
        body = json.dumps({"username": "reader", "password": _md5_hex("p1")}).encode("utf-8")
        h_ok = _FakeKosyncHandler(owner, body=body)
        h_ok._handle_kosync_request(["users", "create"], method="POST")
        self.assertEqual(h_ok.responses[-1][0], HTTPStatus.CREATED)
        self.assertEqual(h_ok.responses[-1][1], {"username": "reader"})
        self.assertIn("192.168.1.42", owner.cleared_ips)

        # Bad credentials -> 401
        bad_body = json.dumps({"username": "reader", "password": "bad"}).encode("utf-8")
        h_bad = _FakeKosyncHandler(owner, body=bad_body)
        h_bad._handle_kosync_request(["users", "create"], method="POST")
        self.assertEqual(h_bad.responses[-1][0], HTTPStatus.UNAUTHORIZED)

        # Rate-limited -> 429 with Retry-After
        owner.rate_limit_sec = 45
        h_rl = _FakeKosyncHandler(owner, body=body)
        h_rl._handle_kosync_request(["users", "create"], method="POST")
        self.assertEqual(h_rl.responses[-1][0], HTTPStatus.TOO_MANY_REQUESTS)
        self.assertEqual(h_rl.responses[-1][2]["Retry-After"], "45")

    def test_users_auth_endpoint(self):
        owner = _FakeOwner(auth_mode="basic", username="reader", password="p1")
        h_ok = _FakeKosyncHandler(owner, headers={"x-auth-user": "reader", "x-auth-key": _md5_hex("p1")})
        h_ok._handle_kosync_request(["users", "auth"], method="GET")
        self.assertEqual(h_ok.responses[-1][0], HTTPStatus.OK)
        self.assertEqual(h_ok.responses[-1][1], {"authorized": "OK"})

        owner.failure_retry_after = 30
        h_rl = _FakeKosyncHandler(owner, headers={"x-auth-user": "reader", "x-auth-key": "wrong"})
        h_rl._handle_kosync_request(["users", "auth"], method="GET")
        self.assertEqual(h_rl.responses[-1][0], HTTPStatus.TOO_MANY_REQUESTS)
        self.assertEqual(h_rl.responses[-1][2]["Retry-After"], "30")

    def test_syncs_progress_put_and_get(self):
        owner = _FakeOwner(auth_mode="none")
        owner.user_state_store.upsert_kosync_progress.return_value = {"timestamp": 1700000000}
        owner.user_state_store.get_kosync_progress.return_value = {
            "document": "doc_abc-123",
            "progress": "/body/p[5]",
            "percentage": 0.425,
            "device": "Kobo",
            "timestamp": 1700000000,
        }

        payload = json.dumps({
            "document": "doc_abc-123",
            "progress": "/body/p[5]",
            "percentage": 42.5,
            "device": "Kobo",
            "device_id": "k1",
        }).encode("utf-8")
        h_put = _FakeKosyncHandler(owner, body=payload)
        h_put._handle_kosync_request(["syncs", "progress"], method="PUT")
        self.assertEqual(h_put.responses[-1][0], HTTPStatus.OK)
        self.assertEqual(h_put.responses[-1][1], {"document": "doc_abc-123", "timestamp": 1700000000})
        call_kwargs = owner.user_state_store.upsert_kosync_progress.call_args.kwargs
        self.assertAlmostEqual(call_kwargs["percentage"], 0.425, places=4)
        self.assertEqual(len(owner.transfers), 1)
        self.assertEqual(owner.transfers[0]["mode"], "kosync")

        # Invalid document id rejected
        bad_doc = json.dumps({"document": "../etc/passwd", "progress": "1"}).encode("utf-8")
        h_bad = _FakeKosyncHandler(owner, body=bad_doc)
        h_bad._handle_kosync_request(["syncs", "progress"], method="PUT")
        self.assertEqual(h_bad.responses[-1][0], HTTPStatus.BAD_REQUEST)

        # GET progress
        h_get = _FakeKosyncHandler(owner)
        h_get._handle_kosync_request(["syncs", "progress", "doc_abc-123"], method="GET")
        self.assertEqual(h_get.responses[-1][0], HTTPStatus.OK)
        self.assertEqual(h_get.responses[-1][1]["device"], "Kobo")

        # Store unavailable -> 503
        owner.user_state_store = None
        h_unavail = _FakeKosyncHandler(owner)
        h_unavail._handle_kosync_request(["syncs", "progress", "doc_abc-123"], method="GET")
        self.assertEqual(h_unavail.responses[-1][0], HTTPStatus.SERVICE_UNAVAILABLE)

        # Unknown route -> 404
        h_404 = _FakeKosyncHandler(owner)
        h_404._handle_kosync_request(["unknown"], method="GET")
        self.assertEqual(h_404.responses[-1][0], HTTPStatus.NOT_FOUND)


if __name__ == "__main__":
    unittest.main()
