from datetime import date
import unittest
from unittest.mock import Mock

from daily_bridge import InternalServices, meaning_query, notice_payload
from daily_run import NotificationUnknown


class InternalServiceTests(unittest.TestCase):
    def test_runner_responses_distinguish_ambiguous_delivery(self):
        request = Mock()
        services = InternalServices(None, "test", "test", request=request)
        for status, body, expected in (
            (200, {"ok": True, "work_id": 7, "text": "translation"}, ("OK", b"translation")),
            (200, {"error": {"code": "RUNNER_BUSY"}, "consume_attempt": False}, ("RUNNER_BUSY", None)),
            (403, {"quota_limited": True, "consume_attempt": False}, ("QUOTA_LIMITED", None)),
            (504, {"work_id": 7, "error": {"code": "CODEX_TIMEOUT"}}, ("CODEX_TIMEOUT", None)),
        ):
            request.return_value = status, body
            self.assertEqual(services.translate(7, "prompt", timeout=1950), expected)
        request.return_value = 504, None
        with self.assertRaises(ValueError):
            services.translate(7, "prompt", timeout=1950)
        request.side_effect = ConnectionError
        with self.assertRaises(ConnectionError):
            services.translate(7, "prompt", timeout=1950)

    def test_duplicate_notification_and_ambiguous_receipt(self):
        delivered = set()

        def receiver(host, port, path, *, headers, body, timeout):
            key = headers["Idempotency-Key"]
            self.assertEqual(key, body["idempotency_key"])
            delivered.add(key)
            return 200, {"accepted": True, "idempotency_key": key, "duplicate": False}

        services = InternalServices(None, "test", "test", "test", request=receiver)
        day = date(2026, 12, 13)
        success = notice_payload(day, "publication_complete", 3, 7, "complete")
        anomaly = notice_payload(day, "intervention_required", 3, 7, "index", "index_failed")
        for payload in (success, success, anomaly, anomaly):
            services.deliver(payload)
        self.assertEqual(len(delivered), 2)
        services.request = Mock(return_value=(202, None))
        with self.assertRaises(NotificationUnknown):
            services.deliver(success)
        services.request = Mock(return_value=(401, None))
        with self.assertRaises(RuntimeError):
            services.deliver(success)

    def test_meaning_query_uses_public_summary(self):
        self.assertEqual(meaning_query("鐘が鳴る。\n\n旅人は道を進む。三文目。"), "鐘が鳴る。 旅人は道を進む。")
