from datetime import date
from http.client import HTTPConnection
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import Mock

from daily_bridge import Server, notice_payload
from notice_receiver import DeliveryRejected, PATH, Receiver, notice_handler


class NoticeTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "receipts.sqlite"
        self.sender = Mock()
        self.receiver = Receiver(self.path, "test", self.sender)
        self.payload = notice_payload(date(2026, 12, 13), "test_notice", None, None, "test", "test_notice")
        self.key = self.payload["idempotency_key"]

    def test_http_auth_event_and_persistent_duplicate(self):
        server = Server(("127.0.0.1", 0), notice_handler(self.receiver))
        thread = Thread(target=server.serve_forever)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

        def send(payload, headers):
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
            try:
                connection.request("POST", PATH, json.dumps(payload), {"Idempotency-Key": self.key, **headers})
                response = connection.getresponse()
                return response.status, json.loads(response.read())
            finally:
                connection.close()

        auth = {"Authorization": "Bearer test"}
        self.assertEqual(send(self.payload, {})[0], 401)
        self.assertEqual(send(self.payload, {"Authorization": "Bearer invalid"})[0], 401)
        self.assertEqual(send({**self.payload, "event": "noop"}, auth)[0], 400)
        self.assertEqual(send(self.payload, {**auth, "Idempotency-Key": "invalid"})[0], 400)
        self.sender.assert_not_called()
        self.assertEqual(send(self.payload, auth),
                         (200, {"accepted": True, "duplicate": False, "idempotency_key": self.key}))
        restored = Receiver(self.path, "test", self.sender)
        self.assertEqual(restored.deliver(self.key, self.payload),
                         (200, {"accepted": True, "duplicate": True, "idempotency_key": self.key}))
        self.sender.assert_called_once_with(self.payload)

    def test_explicit_rejection_allows_retry(self):
        self.sender.side_effect = [DeliveryRejected(), None]
        self.assertEqual(self.receiver.deliver(self.key, self.payload)[0], 422)
        self.assertEqual(self.receiver.deliver(self.key, self.payload)[0], 200)
        self.assertEqual(self.sender.call_count, 2)

    def test_uncertain_delivery_blocks_later_send(self):
        self.sender.side_effect = TimeoutError()
        self.assertEqual(self.receiver.deliver(self.key, self.payload)[0], 503)
        restored = Receiver(self.path, "test", self.sender)
        self.assertEqual(restored.deliver(self.key, self.payload)[0], 503)
        self.sender.assert_called_once()
