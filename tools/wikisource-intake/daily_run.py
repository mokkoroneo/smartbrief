"""Orchestrate one JST slot using explicitly supplied internal service adapters."""

from datetime import datetime, timezone
import logging

from daily_store import JST
from daily_validation import blocks, sections, translation_prompt, validate_translation, verified_original

RUNNER_WAIT_SECONDS = 1950
MAX_RUNNER_OUTPUT = 2_000_000
LOGGER = logging.getLogger(__name__)


def run_day(store, services, archive_root, *, day=None, now=None, resume=False):
    """Run an eligible slot. A live adapter must enforce the internal service contracts."""
    started = now or datetime.now(timezone.utc)
    day = day or started.astimezone(JST).date()
    owner, stage = store.claim(day, started.astimezone(timezone.utc).replace(tzinfo=None),
                               resume_stage=resume if isinstance(resume, str) else None)
    if owner is None:
        return stage

    def advance(**fields):
        store.advance(day, owner, **fields)

    def stop(error):
        advance(stage="failed", last_error=error, status="failed", release=True)
        return "failed"

    while True:
        slot, candidate = store.load(day, owner)
        stage = slot["stage"]
        wid = slot["work_id"]
        if slot["last_error"] == "notification_unknown":
            advance(release=True)
            return "notification_unknown"
        if slot["last_error"] in {"index_failed", "search_failed", "notification_failed"} and not resume:
            advance(release=True)
            return stage
        if stage in {"archive", "register", "translate", "validate"}:
            try:
                manifest, original = verified_original(archive_root, candidate)
            except (ValueError, OSError, KeyError, TypeError):
                return stop("archive_verification")
        if stage == "archive":
            advance(stage="register")
        elif stage == "register":
            try:
                store.register(day, owner, candidate, manifest)
            except Exception:
                # A lost COMMIT acknowledgement may leave registration committed.
                # Re-read the durable stage before recording a terminal failure.
                saved, _ = store.load(day, owner)
                if saved["stage"] != "register":
                    raise
                return stop("registration_failed")
        elif stage == "translate":
            today = (now or datetime.now(timezone.utc)).astimezone(JST).date()
            if day != today:
                advance(last_error="runner_slot_day_closed", release=True)
                return "translate"
            prompt = translation_prompt(original, candidate["source_language"], candidate["body_form"])
            attempt = slot["attempt"] + 1
            if attempt > 2:
                return stop("runner_timeout_limit")
            if attempt == 2:
                try:
                    idle = services.runner_idle()
                except Exception:
                    idle = False
                if idle is not True:
                    advance(stage="translate_unknown", last_error="runner_idle_unconfirmed", release=True)
                    return "translate_unknown"
            advance(stage="translating", attempt=attempt, last_error=None)
            try:
                code, raw = services.translate(wid, prompt, timeout=RUNNER_WAIT_SECONDS)
            except Exception:
                advance(stage="translate_unknown", last_error="runner_result_unknown", release=True)
                return "translate_unknown"
            if code in {"QUOTA_LIMITED", "RUNNER_BUSY"}:
                advance(stage="translate", attempt=attempt - 1, last_error=code, release=True)
                return "translate"
            if code == "CODEX_TIMEOUT":
                if attempt == 2:
                    return stop("runner_timeout_limit")
                advance(stage="translate", last_error="runner_timeout_confirmed")
                continue
            if code != "OK" or type(raw) is not bytes or len(raw) > MAX_RUNNER_OUTPUT:
                return stop("runner_response_invalid")
            advance(stage="validate", runner_output=raw)
        elif stage == "validate":
            try:
                data = validate_translation(bytes(slot["runner_output"]).decode("utf-8"), original,
                                            candidate["body_form"])
            except (ValueError, TypeError) as error:
                detail = "invalid_json"
                if type(error) is ValueError:
                    detail = str(error)  # Validation errors use fixed codes and key names.
                LOGGER.info("translation_rejected work_id=%d code=%s", wid, detail)
                return stop("translation_validation")
            LOGGER.info(
                "translation_validated work_id=%d lengths=%s headings=%d insight_paragraphs=%d stanza_lines=%s",
                wid, {key: len(value) for key, value in sorted(data.items())}, len(sections(data["summary_hq"])),
                len(blocks(data["insight"])), [len(block.splitlines()) for block in blocks(data["translated_text"])],
            )
            try:
                store.publish(day, owner, data)
            except Exception:
                saved, _ = store.load(day, owner)
                if saved["stage"] != "validate":
                    raise
                return stop("publication_failed")
        elif stage == "index":
            work = store.start_index(day, owner)
            error = "index_failed"
            try:
                services.index_one(wid)
                advance(stage="search")
                error = "search_failed"
                meaning = services.meaning_query(wid).strip()
                index_input = f'{work["title"]} {work["summary_short"]}'
                if not meaning or meaning in {work["title"], index_input}:
                    raise ValueError("meaning_query_not_distinct")
                queries = (("meaning", meaning), ("title_and_summary", index_input))
                for label, query in queries:
                    results = services.search_top_ten(query)[:10]
                    if wid not in results:
                        LOGGER.info("required_search work_id=%d query=%s outside_top_10", wid, label)
                        raise ValueError("required_search_miss")
                    LOGGER.info("required_search work_id=%d query=%s rank=%d", wid, label, results.index(wid) + 1)
            except Exception:
                store.hide_after_index_error(day, owner, error)
                return "index"
            advance(stage="notify", index_pending=0, last_error=None, notification="pending")
            try:
                results = services.search_top_ten(work["title"])[:10]
                rank = results.index(wid) + 1 if wid in results else "outside_top_10"
                LOGGER.info("reference_title_rank work_id=%d rank=%s", wid, rank)
            except Exception:
                LOGGER.info("reference_title_rank work_id=%d unavailable", wid)
        elif stage == "notify":
            advance(stage="notifying")
            try:
                services.notify(day, candidate, wid)
            except NotificationUnknown:
                advance(stage="notify", notification="failed", last_error="notification_unknown", release=True)
                return "notification_unknown"
            except Exception:
                advance(stage="notify", notification="failed", last_error="notification_failed", release=True)
                return "notify"
            advance(stage="complete", notification="sent", last_error=None, status="complete", release=True)
            return "complete"
        else:
            raise RuntimeError("unexpected_daily_stage")


class NotificationUnknown(Exception):
    """Delivery may already have happened; require operator reconciliation."""
