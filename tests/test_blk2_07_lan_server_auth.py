"""Регрессионные тесты для BLK2-07: энтропия LAN-токена, дефолт auth_mode=token и FIFO/TTL rate-limit."""

from __future__ import annotations

import unittest

from core.lan_server import AUTH_RATE_LIMIT_MAX_FAILS, LanDeliveryServer


class TestBlk207LanServerSecurity(unittest.TestCase):
    def test_default_auth_mode_is_token_and_token_has_128_bit_entropy(self):
        srv = LanDeliveryServer()
        self.assertEqual(srv.auth_mode, "token")
        self.assertGreaterEqual(len(srv.token), 22)
        self.assertTrue(srv.url_prefix().startswith("/s/"))

    def test_explicit_auth_mode_none_preserved(self):
        srv = LanDeliveryServer(auth_mode="none")
        self.assertEqual(srv.auth_mode, "none")
        self.assertEqual(srv.url_prefix(), "")

    def test_300_distinct_ips_do_not_clear_rate_limit_or_active_failures(self):
        srv = LanDeliveryServer()
        attacker = "192.168.1.99"
        for _ in range(AUTH_RATE_LIMIT_MAX_FAILS):
            srv._record_auth_failure(attacker)
        self.assertGreater(srv._is_auth_rate_limited(attacker), 0)

        # Заполняем 300 разных IP — блокировка attacker не должна сбрасываться
        for i in range(300):
            srv._record_auth_failure(f"10.0.{i // 250}.{i % 250}")

        self.assertGreater(srv._is_auth_rate_limited(attacker), 0)
        self.assertLessEqual(len(srv._auth_failures), 256)

    def test_partial_failures_eviction_keeps_recent_entries(self):
        srv = LanDeliveryServer()
        for i in range(260):
            srv._record_auth_failure(f"10.1.{i // 250}.{i % 250}")
        # Самый последний IP остался, размер словаря ограничен 256
        self.assertIn("10.1.1.9", srv._auth_failures)
        self.assertLessEqual(len(srv._auth_failures), 256)


if __name__ == "__main__":
    unittest.main()
