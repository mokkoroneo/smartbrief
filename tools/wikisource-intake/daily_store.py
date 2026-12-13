"""Daily transaction ledger. Connections must be dedicated to one execution."""

from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import re
from uuid import uuid4

JST = timezone(timedelta(hours=9))
ROTATION_START = date(2026, 12, 13)
LEASE = timedelta(seconds=7500)
IN_FLIGHT = {"translating", "translate_unknown", "indexing", "search", "notifying"}
TERMINAL = {"noop", "complete", "failed"}


def priority(day):
    return ("fr", "de", "ru")[(day - ROTATION_START).days % 3]


class DailyStore:
    def __init__(self, connection, *, sqlite=False):
        self.connection = connection
        self.sqlite = sqlite
        self.lock = "" if sqlite else " FOR UPDATE"

    @contextmanager
    def transaction(self, *, read_only=False):
        cursor = self.connection.cursor()
        try:
            if self.sqlite:
                cursor.execute("BEGIN" if read_only else "BEGIN IMMEDIATE")
            else:
                cursor.execute("START TRANSACTION READ ONLY" if read_only else "START TRANSACTION")
            yield cursor
            self.connection.commit()
        except BaseException:
            self.connection.rollback()
            raise
        finally:
            cursor.close()

    def execute(self, cursor, sql, args=()):
        if self.sqlite:
            sql = sql.replace("%s", "?")
            args = tuple(value.isoformat() if isinstance(value, date) else value for value in args)
        cursor.execute(sql, args)

    def one(self, cursor, sql, args=()):
        self.execute(cursor, sql, args)
        row = cursor.fetchone()
        return None if row is None else dict(zip((c[0] for c in cursor.description), row))

    def locked_slot(self, cursor, day):
        return self.one(cursor, """
            SELECT * FROM classical_catalog.foreign_daily_slot
            WHERE slot_date=%s
        """ + self.lock, (day,))

    def eligible_candidate(self, cur, language, *, locked):
        query = """
            SELECT c.candidate_id FROM classical_catalog.foreign_candidate c
            WHERE c.source_language COLLATE utf8mb4_unicode_ci=%s
              AND c.status='ready' AND c.work_id IS NULL
              AND NOT EXISTS (
                SELECT 1 FROM classical_catalog.work_source s
                WHERE s.source COLLATE utf8mb4_unicode_ci=c.source COLLATE utf8mb4_unicode_ci
                  AND s.source_language COLLATE utf8mb4_unicode_ci=c.source_language COLLATE utf8mb4_unicode_ci
                  AND s.source_id COLLATE utf8mb4_unicode_ci=c.source_id COLLATE utf8mb4_unicode_ci
              )
            ORDER BY c.candidate_id LIMIT 1
        """
        if self.sqlite:
            query = query.replace(" COLLATE utf8mb4_unicode_ci", "")
        return self.one(cur, query + (self.lock if locked else ""), (language,))

    def preview(self, day):
        language = priority(day)
        with self.transaction(read_only=True) as cur:
            chosen = self.eligible_candidate(cur, language, locked=False)
        return {"slot_date": day.isoformat(), "language": language,
                "stage": "candidate_ready" if chosen else "noop",
                "candidate_id": chosen["candidate_id"] if chosen else None}

    def status(self, day):
        with self.transaction(read_only=True) as cur:
            row = self.one(cur, """
                SELECT priority_language AS language,stage,candidate_id,work_id,attempt,
                       index_pending,notification,last_error
                FROM classical_catalog.foreign_daily_slot WHERE slot_date=%s
            """, (day,))
        return {"slot_date": day.isoformat(), **(row or {})}

    def published_summary(self, work_id):
        with self.transaction(read_only=True) as cur:
            return self.one(cur, """
                SELECT w.title,w.summary_short FROM aozora_db.works w
                JOIN aozora_db.work_listing_state l USING (work_id)
                WHERE w.work_id=%s AND w.category='TRANSLATION' AND w.is_hq=1
                  AND w.body_text_len>0 AND l.listing_policy='show_in_list'
            """, (work_id,))

    def claim(self, day, now, *, resume_stage=None):
        owner = uuid4().bytes
        with self.transaction() as cur:
            if resume_stage is None:
                conflict = ("ON CONFLICT(slot_date) DO NOTHING" if self.sqlite
                            else "ON DUPLICATE KEY UPDATE slot_date=foreign_daily_slot.slot_date")
                self.execute(cur, """
                    INSERT INTO classical_catalog.foreign_daily_slot (slot_date,priority_language,stage)
                    VALUES (%s,%s,'allocate')
                """ + conflict, (day, priority(day)))
            slot = self.locked_slot(cur, day)
            if slot is None or (resume_stage is not None and slot["stage"] != resume_stage):
                return None, "resume_stage_mismatch"
            until = slot["lease_until"]
            if isinstance(until, str):
                until = datetime.fromisoformat(until)
            if slot["stage"] in IN_FLIGHT | TERMINAL or (until and until > now):
                return None, slot["stage"]
            if slot["stage"] == "allocate":
                candidate = self.eligible_candidate(cur, slot["priority_language"], locked=True)
                if candidate is None:
                    self.update_slot(cur, day, stage="noop")
                    return None, "noop"
                cid = candidate["candidate_id"]
                self.execute(cur, """
                    UPDATE classical_catalog.foreign_candidate SET status='assigned'
                    WHERE candidate_id=%s AND status='ready' AND work_id IS NULL
                """, (cid,))
                if cur.rowcount != 1:
                    raise RuntimeError("assignment_lost")
                self.update_slot(cur, day, stage="archive", candidate_id=cid)
            self.update_slot(cur, day, lease_owner=owner, lease_until=now + LEASE)
            return owner, None

    def update_slot(self, cur, day, **fields):
        # The field names come from Python call sites, never from workflow input.
        assignments = ", ".join(f"{name}=%s" for name in fields)
        self.execute(cur, f"""
            UPDATE classical_catalog.foreign_daily_slot SET {assignments} WHERE slot_date=%s
        """, (*fields.values(), day))

    @contextmanager
    def owned(self, day, owner):
        with self.transaction() as cur:
            slot = self.locked_slot(cur, day)
            if slot["lease_owner"] != owner:
                raise RuntimeError("lease_lost")
            yield cur, slot

    def load(self, day, owner):
        with self.owned(day, owner) as (cur, slot):
            candidate = self.one(cur, """
                SELECT * FROM classical_catalog.foreign_candidate WHERE candidate_id=%s
            """, (slot["candidate_id"],))
            return slot, candidate

    def advance(self, day, owner, *, release=False, status=None, **fields):
        with self.owned(day, owner) as (cur, slot):
            if release:
                fields.update(lease_owner=None, lease_until=None)
            if status:
                self.execute(cur, """
                    UPDATE classical_catalog.foreign_candidate SET status=%s WHERE candidate_id=%s
                """, (status, slot["candidate_id"]))
            self.update_slot(cur, day, **fields)

    def register(self, day, owner, candidate, manifest):
        identity = tuple(candidate[k] for k in ("source", "source_language", "source_id"))
        title = candidate["original_title"]
        url = manifest["canonical_url"]
        with self.owned(day, owner) as (cur, slot):
            if slot["stage"] != "register" or slot["work_id"] is not None:
                raise RuntimeError("registration_state")
            self.execute(cur, """
                INSERT INTO aozora_db.works (title,original_title,author_name,aozora_url,category,is_hq)
                VALUES (%s,%s,%s,%s,'TRANSLATION',NULL)
            """, (title, title, candidate["author_name"], url))
            wid = cur.lastrowid
            # work_source's unique identity also protects against a concurrent registration outside this workflow.
            self.execute(cur, """
                INSERT INTO classical_catalog.work_source
                (source,source_language,source_id,work_id,canonical_url,revision) VALUES (%s,%s,%s,%s,%s,%s)
            """, (*identity, wid, url, candidate["revision"]))
            self.execute(cur, """
                INSERT INTO aozora_db.work_listing_state (work_id,listing_policy,skip_summary_queue)
                VALUES (%s,'hide_alt_edition',1)
            """, (wid,))
            self.execute(cur, """
                UPDATE classical_catalog.foreign_candidate SET work_id=%s WHERE candidate_id=%s
            """, (wid, candidate["candidate_id"]))
            self.update_slot(cur, day, stage="translate", work_id=wid)

    def publish(self, day, owner, data):
        with self.owned(day, owner) as (cur, slot):
            if slot["stage"] != "validate":
                raise RuntimeError("publish_state")
            catchphrase = data["catchphrase"]
            if not catchphrase.startswith("【完訳】"):
                catchphrase = "【完訳】 " + catchphrase
            self.execute(cur, """
                UPDATE aozora_db.works
                SET title=%s,summary_short=%s,summary_long=%s,catchphrase=%s,insight=%s,body_text=%s,is_hq=1
                WHERE work_id=%s AND category='TRANSLATION' AND is_hq IS NULL
            """, (data["japanese_title"], data["summary_300"], data["summary_hq"], catchphrase,
                  data["insight"], data["translated_text"], slot["work_id"]))
            if cur.rowcount != 1:
                raise RuntimeError("publish_target")
            self.set_visibility(cur, slot["work_id"], "show_in_list")
            self.update_slot(cur, day, stage="index", index_pending=1, runner_output=None)

    def set_visibility(self, cur, wid, policy):
        previous = "hide_alt_edition" if policy == "show_in_list" else "show_in_list"
        self.execute(cur, """
            UPDATE aozora_db.work_listing_state SET listing_policy=%s
            WHERE work_id=%s AND listing_policy=%s AND skip_summary_queue=1
              AND primary_group_id IS NULL AND edition_group_id IS NULL AND series_group_id IS NULL
        """, (policy, wid, previous))
        if cur.rowcount != 1:
            raise RuntimeError("listing_target")

    def start_index(self, day, owner):
        with self.owned(day, owner) as (cur, slot):
            wid = slot["work_id"]
            if slot["stage"] != "index" or not slot["index_pending"]:
                raise RuntimeError("index_state")
            if slot["last_error"] in {"index_failed", "search_failed"}:
                self.set_visibility(cur, wid, "show_in_list")
            work = self.one(cur, """
                SELECT title,summary_short FROM aozora_db.works
                WHERE work_id=%s AND category='TRANSLATION' AND is_hq=1
            """, (wid,))
            if not work or not work["summary_short"]:
                raise RuntimeError("index_target")
            self.update_slot(cur, day, stage="indexing", last_error=None)
            return work

    def hide_after_index_error(self, day, owner, error):
        with self.owned(day, owner) as (cur, slot):
            self.set_visibility(cur, slot["work_id"], "hide_alt_edition")
            self.update_slot(cur, day, stage="index", index_pending=1, last_error=error,
                             lease_owner=None, lease_until=None)

    def recover_interrupted(self, now, *, startup=False):
        """Reconcile durable stages after the sole bridge process exits or a lease expires."""
        with self.transaction() as cur:
            self.execute(cur, """
                SELECT slot_date FROM classical_catalog.foreign_daily_slot
                WHERE lease_owner IS NOT NULL AND (%s OR lease_until <= %s)
                  AND stage IN ('translating','index','indexing','search','notifying')
                ORDER BY slot_date
            """ + self.lock, (startup, now))
            days = [row[0] for row in cur.fetchall()]
            for day in days:
                slot = self.locked_slot(cur, day)
                fields = {"lease_owner": None, "lease_until": None}
                if slot["stage"] == "translating":
                    fields.update(stage="translate_unknown", last_error="runner_result_unknown")
                elif slot["stage"] == "notifying":
                    fields.update(stage="notify", notification="failed", last_error="notification_unknown")
                else:
                    listing = self.one(cur, """
                        SELECT listing_policy FROM aozora_db.work_listing_state WHERE work_id=%s
                    """ + self.lock, (slot["work_id"],))
                    if not listing or listing["listing_policy"] not in {"show_in_list", "hide_alt_edition"}:
                        raise RuntimeError("listing_target")
                    if listing["listing_policy"] == "show_in_list":
                        self.set_visibility(cur, slot["work_id"], "hide_alt_edition")
                    error = "search_failed" if slot["stage"] == "search" else "index_failed"
                    fields.update(stage="index", index_pending=1, last_error=error)
                self.update_slot(cur, day, **fields)
            return len(days)

    def reconcile_notification(self, day, *, delivered):
        with self.transaction() as cur:
            slot = self.locked_slot(cur, day)
            if not slot or slot["stage"] != "notify" or slot["last_error"] != "notification_unknown":
                return False
            if slot["lease_owner"] is not None:
                return False
            if delivered:
                self.execute(cur, """
                    UPDATE classical_catalog.foreign_candidate SET status='complete'
                    WHERE candidate_id=%s
                """, (slot["candidate_id"],))
                self.update_slot(cur, day, stage="complete", notification="sent", last_error=None)
            else:
                self.update_slot(cur, day, last_error="notification_failed")
            return True

    def reserve_intervention(self, day, *, explicit=False):
        owner = uuid4().bytes
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        with self.transaction() as cur:
            slot = self.locked_slot(cur, day)
            if not slot:
                return None
            until = slot["lease_until"]
            if isinstance(until, str):
                until = datetime.fromisoformat(until)
            if until and until > now:
                return None
            if slot["stage"] not in {"failed", "translate_unknown", "index"}:
                return None
            if explicit:
                if slot["notification"] != "failed":
                    return None
            elif slot["notification"] != "pending":
                return None
            # Keep a failed reservation after a crash. An explicit retry reuses the delivery key.
            self.update_slot(cur, day, notification="failed", lease_owner=owner,
                             lease_until=now + timedelta(minutes=1))
            return owner, slot

    def finish_intervention(self, day, owner, *, delivered):
        with self.owned(day, owner) as (cur, _):
            self.update_slot(cur, day, notification="sent" if delivered else "failed",
                             lease_owner=None, lease_until=None)


class MySQLDailyStore(DailyStore):
    """Use a DB-API MySQL connection and optionally map qualified names for isolated tests."""

    def __init__(self, connection, *, catalog_schema="classical_catalog", works_schema="aozora_db"):
        super().__init__(connection)
        if not all(re.fullmatch(r"[a-z][a-z0-9_]{0,63}", name)
                   for name in (catalog_schema, works_schema)):
            raise ValueError("invalid schema name")
        self.schemas = {"classical_catalog": catalog_schema, "aozora_db": works_schema}

    def execute(self, cursor, sql, args=()):
        for name, target in self.schemas.items():
            sql = sql.replace(name + ".", f"`{target}`.")
        super().execute(cursor, sql, args)
