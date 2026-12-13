"""Daily transaction ledger. Connections must be dedicated to one execution."""

from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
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
    def transaction(self):
        cursor = self.connection.cursor()
        try:
            cursor.execute("BEGIN IMMEDIATE" if self.sqlite else "START TRANSACTION")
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

    def claim(self, day, now):
        owner = uuid4().bytes
        with self.transaction() as cur:
            conflict = ("ON CONFLICT(slot_date) DO NOTHING" if self.sqlite
                        else "ON DUPLICATE KEY UPDATE slot_date=foreign_daily_slot.slot_date")
            self.execute(cur, """
                INSERT INTO classical_catalog.foreign_daily_slot (slot_date,priority_language,stage)
                VALUES (%s,%s,'allocate')
            """ + conflict, (day, priority(day)))
            slot = self.locked_slot(cur, day)
            until = slot["lease_until"]
            if isinstance(until, str):
                until = datetime.fromisoformat(until)
            if slot["stage"] in IN_FLIGHT | TERMINAL or (until and until > now):
                return None, slot["stage"]
            if slot["stage"] == "allocate":
                candidate = self.one(cur, """
                    SELECT c.candidate_id FROM classical_catalog.foreign_candidate c
                    WHERE c.source_language=%s AND c.status='ready' AND c.work_id IS NULL
                      AND NOT EXISTS (
                        SELECT 1 FROM classical_catalog.work_source s
                        WHERE s.source=c.source AND s.source_language=c.source_language AND s.source_id=c.source_id
                      )
                    ORDER BY c.candidate_id LIMIT 1
                """ + self.lock, (slot["priority_language"],))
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
            keys = ("japanese_title", "summary_300", "summary_hq", "catchphrase", "insight", "translated_text")
            self.execute(cur, """
                UPDATE aozora_db.works
                SET title=%s,summary_short=%s,summary_long=%s,catchphrase=%s,insight=%s,body_text=%s,is_hq=1
                WHERE work_id=%s AND category='TRANSLATION' AND is_hq IS NULL
            """, (*[data[k] for k in keys], slot["work_id"]))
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
