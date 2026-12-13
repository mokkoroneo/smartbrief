from datetime import date
from email.message import Message
from http.client import HTTPConnection
import json
from pathlib import Path
import ssl
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import MagicMock, Mock, patch
from urllib.error import URLError
from urllib.request import HTTPSHandler

from daily_bridge import Server, notice_payload
from notice_receiver import DeliveryRejected, Discord, PATH, Receiver, notice_handler


class DiscordTests(unittest.TestCase):
    def setUp(self):
        self.url = "https://discord.com/api/webhooks/1/test"
        self.payload = notice_payload(date(2026, 12, 13), "test_notice", None, None, "test", "test_notice")
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        with patch("notice_receiver.ssl.create_default_context", return_value=self.tls) as context:
            self.discord = Discord(self.url)
        context.assert_called_once_with(cafile="/etc/ssl/certs/ca-certificates.crt")

    def test_destination_must_be_the_fixed_https_webhook(self):
        for url in (
            self.url.replace("https:", "http:"),
            self.url.replace("discord.com", "discord.com.example"),
            self.url.replace("discord.com", "discord.com:443"),
            self.url.replace("discord.com", "discord.com@other.example"),
            self.url + "?other=value",
            self.url + "#fragment",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                Discord(url)

    def test_verified_tls_request_uses_status_without_reading_body(self):
        handler = next(handler for handler in self.discord.opener.handlers if isinstance(handler, HTTPSHandler))
        self.assertIs(handler._context, self.tls)
        self.assertEqual(self.tls.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(self.tls.check_hostname)
        response = MagicMock(code=200, status=200)
        response.__enter__.return_value = response
        with patch.object(HTTPSHandler, "https_open", return_value=response) as open_https:
            self.discord(self.payload)
        request = open_https.call_args.args[0]
        self.assertEqual(request.full_url, self.url + "?wait=true")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.timeout, 10)
        self.assertEqual(json.loads(request.data)["allowed_mentions"], {"parse": []})
        response.read.assert_not_called()

    def test_redirect_is_never_followed_or_read(self):
        headers = Message()
        headers["Location"] = "https://other.example/redirect"
        for code in (301, 302, 303, 307, 308):
            with self.subTest(code=code):
                response = Mock(code=code, status=code, msg="redirect")
                response.info.return_value = headers
                with patch.object(HTTPSHandler, "https_open", return_value=response) as open_https:
                    with self.assertRaisesRegex(RuntimeError, "uncertain Discord result"):
                        self.discord(self.payload)
                open_https.assert_called_once()
                response.read.assert_not_called()

    def test_rejection_and_unknown_transport_errors_are_distinct(self):
        for status, exception in ((429, DeliveryRejected), (500, RuntimeError)):
            with self.subTest(status=status):
                response = Mock(code=status, status=status, msg="error")
                response.info.return_value = Message()
                with patch.object(HTTPSHandler, "https_open", return_value=response):
                    with self.assertRaises(exception):
                        self.discord(self.payload)
                response.read.assert_not_called()
        for reason, exception in ((ssl.SSLCertVerificationError(), DeliveryRejected), (TimeoutError(), RuntimeError)):
            with self.subTest(reason=reason), patch.object(self.discord.opener, "open", side_effect=URLError(reason)):
                with self.assertRaises(exception):
                    self.discord(self.payload)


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
