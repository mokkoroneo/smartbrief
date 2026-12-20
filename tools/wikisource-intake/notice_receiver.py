"""Internal Wikisource notice endpoint and durable Discord delivery ledger."""

from contextlib import closing
from datetime import date
import json
import logging
import os
from pathlib import Path
import re
import socket
import sqlite3
import ssl
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPSHandler, HTTPRedirectHandler, ProxyHandler, Request, build_opener

from daily_bridge import Server, handler_for, secret
from daily_validation import clean_text, unique_object

LOGGER = logging.getLogger(__name__)
DISCORD_USER_AGENT = "DiscordBot (https://localhost, 1.0)"
PATH = "/v1/wikisource/notice"
REQUIRED = {"event", "slot_date", "idempotency_key", "candidate_id", "work_id", "stage", "state_code"}
INTERVENTION_STAGES = {"failed", "translate_unknown", "index"}
INTERVENTION_CODES = {
    "archive_verification", "registration_failed", "runner_timeout_limit", "runner_idle_unconfirmed",
    "runner_result_unknown", "runner_response_invalid", "translation_validation", "publication_failed",
    "index_failed", "search_failed",
}


def notice_key(payload, header):
    if type(payload) is not dict or payload.keys() not in (REQUIRED, REQUIRED | {"title"}):
        raise ValueError("invalid fields")
    event = payload["event"]
    day = date.fromisoformat(payload["slot_date"])
    key = f"wikisource-daily:{day.isoformat()}:{event}"
    if day.isoformat() != payload["slot_date"] or payload["idempotency_key"] != key or header != key:
        raise ValueError("invalid key")
    candidate, work = payload["candidate_id"], payload["work_id"]
    stage, code = payload["stage"], payload["state_code"]
    for value in (candidate, work):
        if value is not None and (type(value) is not int or value <= 0):
            raise ValueError("invalid ID")
    if event == "publication_complete":
        title = payload.get("title")
        if (candidate is None or work is None or stage != "complete" or code != event
                or type(title) is not str or not 0 < len(title.strip()) <= 255
                or "\n" in title or not clean_text(title)):
            raise ValueError("invalid publication metadata")
    elif event == "intervention_required":
        if ("title" in payload or candidate is None or stage not in INTERVENTION_STAGES
                or code not in INTERVENTION_CODES):
            raise ValueError("invalid intervention metadata")
    elif event == "test_notice":
        if "title" in payload or candidate is not None or work is not None or stage != "test" or code != event:
            raise ValueError("invalid test metadata")
    else:
        raise ValueError("unsupported event")
    return key


class DeliveryRejected(Exception):
    """The request could not be sent or Discord explicitly rejected it."""


class RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Discord:
    def __init__(self, url):
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or parsed.netloc != "discord.com"
                or not re.fullmatch(r"/api/webhooks/[0-9]+/[A-Za-z0-9_-]+", parsed.path)
                or parsed.query or parsed.fragment):
            raise ValueError("invalid Discord destination")
        self.url = "https://discord.com" + parsed.path + "?wait=true"
        tls = ssl.create_default_context(cafile="/etc/ssl/certs/ca-certificates.crt")
        self.opener = build_opener(ProxyHandler({}), HTTPSHandler(context=tls), RejectRedirects())

    def __call__(self, payload):
        lines = [f'Wikisource {payload["slot_date"]}',
                 f'candidate_id={payload["candidate_id"]} work_id={payload["work_id"]}',
                 f'stage={payload["stage"]} state_code={payload["state_code"]}']
        if "title" in payload:
            lines.extend([payload["title"], f'https://smartbrief.jp/book/{payload["work_id"]}'])
        body = json.dumps({"content": "\n".join(lines), "allowed_mentions": {"parse": []}}).encode("utf-8")
        headers = {"Content-Type": "application/json", "User-Agent": DISCORD_USER_AGENT}
        request = Request(self.url, data=body, headers=headers, method="POST")
        try:
            with self.opener.open(request, timeout=10) as response:
                # Only the status is needed. Never read the response body.
                status = response.status
        except HTTPError as error:
            with closing(error):
                status = error.code
        except URLError as error:
            reason = error.reason
            if isinstance(reason, socket.gaierror):
                category = "dns"
            elif isinstance(reason, ConnectionRefusedError):
                category = "connection_refused"
            elif isinstance(reason, ssl.SSLCertVerificationError):
                category = "tls_verification"
            elif isinstance(reason, TimeoutError):
                category = "timeout"
            else:
                category = "transport_unknown"
            LOGGER.warning("discord_delivery_failed http_status=none category=%s", category)
            if category in {"dns", "connection_refused", "tls_verification"}:
                raise DeliveryRejected() from None
            raise RuntimeError("uncertain Discord result") from None
        except TimeoutError:
            LOGGER.warning("discord_delivery_failed http_status=none category=timeout")
            raise
        except Exception:
            LOGGER.warning("discord_delivery_failed http_status=none category=transport_unknown")
            raise
        if status in {400, 401, 403, 404, 429}:
            LOGGER.warning("discord_delivery_failed http_status=%d category=http_rejected", status)
            raise DeliveryRejected()
        if status != 200:
            LOGGER.warning("discord_delivery_failed http_status=%d category=http_unexpected", status)
            raise RuntimeError("uncertain Discord result")


class Receiver:
    def __init__(self, path, token, send):
        self.path = path
        self.token = token.encode("ascii")
        self.send = send
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS receipt (
                key TEXT PRIMARY KEY,
                state TEXT NOT NULL CHECK(state IN ('sending', 'sent', 'rejected'))
            )""")

    def deliver(self, key, payload):
        with closing(sqlite3.connect(self.path)) as db, db:
            claim = db.execute("""INSERT INTO receipt VALUES (?, 'sending')
                ON CONFLICT(key) DO UPDATE SET state = 'sending' WHERE state = 'rejected'""", (key,))
            if claim.rowcount == 0:
                state, = db.execute("SELECT state FROM receipt WHERE key = ?", (key,)).fetchone()
                if state != "sent":
                    return 503, {"accepted": False, "state": "delivery_unknown"}
                return 200, {"accepted": True, "duplicate": True, "idempotency_key": key}
        try:
            self.send(payload)
        except DeliveryRejected:
            self.finish(key, "rejected")
            return 422, {"accepted": False, "state": "delivery_rejected"}
        except Exception:
            # Leave the durable claim in place after an ambiguous response or interruption.
            return 503, {"accepted": False, "state": "delivery_unknown"}
        self.finish(key, "sent")
        return 200, {"accepted": True, "duplicate": False, "idempotency_key": key}

    def finish(self, key, state):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE receipt SET state = ? WHERE key = ?", (state, key))


def notice_handler(receiver):
    class Handler(handler_for(receiver)):
        def do_POST(self):
            if not self.authenticated():
                return
            if self.path != PATH:
                self.respond(404, {"accepted": False})
                return
            try:
                size = int(self.headers.get("Content-Length", ""))
                if not 0 < size <= 4096 or self.headers.get("Transfer-Encoding"):
                    raise ValueError("invalid request size")
                payload = json.loads(self.rfile.read(size), object_pairs_hook=unique_object)
                keys = self.headers.get_all("Idempotency-Key", [])
                key = notice_key(payload, keys[0] if len(keys) == 1 else None)
            except (TypeError, ValueError):
                self.respond(400, {"accepted": False})
                return
            try:
                status, result = receiver.deliver(key, payload)
            except Exception:
                status, result = 503, {"accepted": False, "state": "delivery_unknown"}
            self.respond(status, result)

    return Handler


def main():
    os.umask(0o077)
    discord = Discord(secret("WIKISOURCE_DISCORD_URL"))
    receiver = Receiver(Path("/notice-state/receipts.sqlite"), secret("WIKISOURCE_NOTICE_TOKEN"), discord)
    Server(("10.10.0.242", 8080), notice_handler(receiver)).serve_forever()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit("Wikisource notice receiver startup failed") from None
