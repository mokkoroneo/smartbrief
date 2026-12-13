"""HTTP boundary for the Wikisource day ledger. Responses contain metadata only."""

from contextlib import contextmanager
from datetime import date, datetime, timezone
from hmac import compare_digest
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import re
import threading

from daily_run import MAX_RUNNER_OUTPUT, NotificationUnknown, run_day
from daily_store import JST, MySQLDailyStore


def secret(name):
    value = Path(os.environ[name + "_FILE"]).read_text(encoding="utf-8").strip()
    if not value or not value.isascii() or any(ch.isspace() for ch in value):
        raise ValueError("invalid secret file")
    return value


def http_json(host, port, path, *, headers, body=None, timeout=10):
    connection = HTTPConnection(host, port, timeout=timeout)
    try:
        if body is None:
            connection.request("GET", path, headers=headers)
        else:
            connection.request("POST", path, json.dumps(body, ensure_ascii=False).encode("utf-8"),
                               {**headers, "Content-Type": "application/json"})
        response = connection.getresponse()
        data = response.read(MAX_RUNNER_OUTPUT * 3 + 1)
        if len(data) > MAX_RUNNER_OUTPUT * 3:
            raise ValueError("oversized upstream response")
        return response.status, json.loads(data) if data and data.startswith(b"{") else None
    finally:
        connection.close()


def meaning_query(summary):
    """Select the substantive opening sentences from the published short summary."""
    paragraphs = re.sub(r"\s+", " ", summary).strip()
    units = re.findall(r"[^。！？]+[。！？]?", paragraphs)
    return "".join(units[:2]).strip()[:400]


def notice_payload(day, event, candidate_id, work_id, stage, state_code=None, *, title=None):
    payload = {"event": event, "idempotency_key": f"wikisource-daily:{day.isoformat()}:{event}",
               "slot_date": day.isoformat(), "candidate_id": candidate_id, "work_id": work_id,
               "stage": stage, "state_code": state_code}
    if title is not None:
        payload["title"] = title
    return payload


class InternalServices:
    def __init__(self, store, runner_token, search_token, notice=None, *, request=http_json):
        self.store = store
        self.runner_header = {"X-Runner-Token": runner_token}
        self.search_header = {"Authorization": "Bearer " + search_token}
        self.notice = notice
        self.request = request

    def runner_health(self):
        status, body = self.request("host.docker.internal", 18765, "/health", headers=self.runner_header)
        return status, bool(status == 200 and body and body.get("status") == "ready"
                            and body.get("cooldown", {}).get("active") is False
                            and body.get("busy", False) is False)

    def runner_idle(self):
        # The existing single-threaded HTTPServer serves this GET between jobs.
        return self.runner_health()[1]

    def translate(self, work_id, prompt, *, timeout):
        status, body = self.request("host.docker.internal", 18765, "/translate", headers=self.runner_header,
                                    body={"work_id": work_id, "course": "wikisource_daily",
                                          "prompt_ver": "wikisource_daily_v1", "prompt_text": prompt},
                                    timeout=timeout)
        if type(body) is not dict:
            raise ValueError("runner outcome unknown")
        if status == 200 and body.get("ok") is True and body.get("work_id") == work_id:
            text = body.get("text")
            if isinstance(text, str):
                return "OK", text.encode("utf-8")
            return "INVALID", None
        code = (body.get("error") or {}).get("code")
        if body.get("consume_attempt") is False:
            if code == "RUNNER_BUSY":
                return "RUNNER_BUSY", None
            if body.get("quota_limited") is True or code == "QUOTA_LIMITED":
                return "QUOTA_LIMITED", None
        if code == "CODEX_TIMEOUT" and body.get("work_id") == work_id:
            return "CODEX_TIMEOUT", None
        if status >= 500 and code != "CODEX_FAILED":
            raise ValueError("runner outcome unknown")
        return "INVALID", None

    def index_one(self, work_id):
        status, _ = self.request("search_api_go", 8082, "/internal/index-work", headers=self.search_header,
                                 body={"work_id": work_id}, timeout=185)
        if status != 204:
            raise RuntimeError("index failed")

    def search_top_ten(self, query):
        status, body = self.request("search_api_go", 8082, "/internal/vector-search", headers=self.search_header,
                                    body={"query": query}, timeout=125)
        if status != 200 or type(body) is not dict:
            raise RuntimeError("search failed")
        return [hit["work_id"] for hit in body["results"]][:10]

    def meaning_query(self, work_id):
        work = self.store.published_summary(work_id)
        return meaning_query(work["summary_short"]) if work else ""

    def notify(self, day, candidate, work_id):
        work = self.store.published_summary(work_id)
        if not work:
            raise RuntimeError("published work unavailable")
        self.deliver(notice_payload(day, "publication_complete", candidate["candidate_id"], work_id, "complete",
                                    "publication_complete", title=work["title"]))

    def deliver(self, payload):
        if self.notice is None:
            raise RuntimeError("notice receiver unavailable")
        try:
            status, result = self.request("wikisource-notice", 8080, "/v1/wikisource/notice",
                                          headers={"Authorization": "Bearer " + self.notice,
                                                   "Idempotency-Key": payload["idempotency_key"]},
                                          body=payload, timeout=20)
        except Exception:
            raise NotificationUnknown() from None
        if (status == 200 and type(result) is dict and result.get("accepted") is True
                and result.get("idempotency_key") == payload["idempotency_key"]
                and type(result.get("duplicate")) is bool):
            return
        if status in {400, 401, 403, 404, 422}:
            raise RuntimeError("notice rejected")
        raise NotificationUnknown()


class Bridge:
    def __init__(self, store, *, token, runner_token, search_token, archive_root, live=False, notice=None):
        self.store = store
        self.token = token.encode("ascii")
        self.runner_token = runner_token
        self.search_token = search_token
        self.archive_root = archive_root
        self.live = live
        self.notice = notice
        self.live_lock = threading.Lock()

    def handle(self, path, inputs):
        day = date.fromisoformat(inputs.get("slot_date", datetime.now(JST).date().isoformat()))
        if not inputs.keys() <= {"slot_date", "dry_run", "phase", "confirmed_delivery"}:
            raise ValueError("unexpected request fields")
        if path == "/v1/wikisource/runner-health":
            status, ready = InternalServices(None, self.runner_token, self.search_token).runner_health()
            return 200 if status == 200 else 502, {"stage": "runner_health", "status": status, "ready": ready}
        with self.store() as store:
            if path == "/v1/wikisource/daily" and inputs.get("dry_run") is True:
                return 200, store.preview(day)
            if not self.live:
                return 409, {"stage": "live_execution_disabled"}
            if not self.live_lock.acquire(blocking=False):
                return 409, {"stage": "busy"}
            try:
                return self.execute_live(store, path, day, inputs)
            except Exception:
                store.recover_interrupted(datetime.now(timezone.utc).replace(tzinfo=None), startup=True)
                raise
            finally:
                self.live_lock.release()

    def execute_live(self, store, path, day, inputs):
        services = InternalServices(store, self.runner_token, self.search_token, self.notice)
        resume = False
        if path == "/v1/wikisource/daily":
            if day != datetime.now(JST).date():
                return 409, {"stage": "slot_day_closed"}
        elif path == "/v1/wikisource/resume":
            resume = inputs.get("phase")
            if resume not in {"index", "notify"}:
                raise ValueError("invalid resume phase")
            if resume == "notify":
                stage = store.status(day).get("stage")
                if stage in {"failed", "translate_unknown", "index"}:
                    self.intervention(store, services, day, explicit=True)
                    return 200, store.status(day)
                confirmed = inputs.get("confirmed_delivery")
                if confirmed is not None:
                    if type(confirmed) is not bool or not store.reconcile_notification(day, delivered=confirmed):
                        return 409, {"stage": "notification_reconciliation_mismatch"}
                    if confirmed:
                        return 200, store.status(day)
        else:
            return 404, {"stage": "unknown_route"}
        stage = run_day(store, services, self.archive_root, day=day, resume=resume)
        if stage == "resume_stage_mismatch":
            return 409, {"stage": stage}
        if stage in {"failed", "translate_unknown", "index"}:
            self.intervention(store, services, day)
        return 200, store.status(day)

    @staticmethod
    def intervention(store, services, day, *, explicit=False):
        reservation = store.reserve_intervention(day, explicit=explicit)
        if reservation is None:
            return
        owner, slot = reservation
        delivered = False
        try:
            services.deliver(notice_payload(day, "intervention_required", slot["candidate_id"], slot["work_id"],
                                            slot["stage"], slot["last_error"]))
            delivered = True
        except (RuntimeError, NotificationUnknown):
            pass
        finally:
            store.finish_intervention(day, owner, delivered=delivered)


def handler_for(bridge):
    class Handler(BaseHTTPRequestHandler):
        timeout = 10

        def log_message(self, *_):
            pass

        def respond(self, status, body):
            data = json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def authenticated(self):
            supplied = (self.headers.get("Authorization") or "").encode("utf-8")
            if compare_digest(supplied, b"Bearer " + bridge.token):
                return True
            self.respond(401, {"stage": "unauthorized"})
            return False

        def do_GET(self):
            if self.authenticated():
                self.respond(200 if self.path == "/health" else 404,
                             {"stage": "ready" if self.path == "/health" else "unknown_route"})

        def do_POST(self):
            if not self.authenticated():
                return
            if self.path not in {"/v1/wikisource/daily", "/v1/wikisource/resume", "/v1/wikisource/runner-health"}:
                self.respond(404, {"stage": "unknown_route"})
                return
            try:
                size = int(self.headers.get("Content-Length", ""))
                if not 0 < size <= 2048:
                    raise ValueError("invalid request size")
                inputs = json.loads(self.rfile.read(size))
                if type(inputs) is not dict:
                    raise ValueError("invalid request object")
                status, body = bridge.handle(self.path, inputs)
            except (TypeError, ValueError):
                status, body = 400, {"stage": "invalid_request"}
            except Exception:
                status, body = 503, {"stage": "bridge_unavailable"}
            self.respond(status, body)

    return Handler


class Server(ThreadingHTTPServer):
    def handle_error(self, *_):
        # Drop request/traces that could contain headers or data from an upstream service.
        pass


def main():
    import pymysql

    db_password = secret("WIKISOURCE_DB_PASSWORD")
    db_host = os.getenv("WIKISOURCE_DB_HOST", "mysql_server")

    @contextmanager
    def store():
        with pymysql.connect(host=db_host, user="wikisource_daily", password=db_password, charset="utf8mb4",
                             connect_timeout=5, read_timeout=30, write_timeout=30,
                             ssl_ca=os.environ["WIKISOURCE_DB_CA_FILE"], ssl_verify_cert=True,
                             ssl_verify_identity=False) as connection:
            yield MySQLDailyStore(connection)

    notice = secret("WIKISOURCE_NOTICE_TOKEN") if os.getenv("WIKISOURCE_NOTICE_TOKEN_FILE") else None
    live = os.getenv("WIKISOURCE_LIVE_ENABLED") == "1"
    if live and notice is None:
        raise ValueError("live execution requires a notice receiver")
    bridge = Bridge(store, token=secret("WIKISOURCE_BRIDGE_TOKEN"), runner_token=secret("WIKISOURCE_RUNNER_TOKEN"),
                    search_token=secret("WIKISOURCE_SEARCH_TOKEN"), archive_root=Path("/archive"), live=live,
                    notice=notice)
    if live:
        with store() as db:
            db.recover_interrupted(datetime.now(timezone.utc).replace(tzinfo=None), startup=True)
    logging.basicConfig(level=logging.INFO)
    Server(("10.10.0.241", 8080), handler_for(bridge)).serve_forever()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit("Wikisource bridge startup failed") from None
