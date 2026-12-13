"""Run only against the disposable gate 3-3B1 schemas inside Docker."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import os
from pathlib import Path
import signal
import unittest
from unittest.mock import patch

import pymysql

import daily_run
from daily_store import MySQLDailyStore
from test_daily import FakeServices, ORIGINAL, OUT


CATALOG = "gate33b1_catalog_tmp"
WORKS = "gate33b1_works_tmp"
FR = date(2026, 12, 13)


@contextmanager
def store():
    password = Path("/run/gate-test/mysql.password").read_text().strip()
    with pymysql.connect(host="mysql_server", user="wikisource_gate33b1_test", password=password,
                         charset="utf8mb4", ssl_ca="/run/gate-test/mysql-ca.pem",
                         ssl_verify_cert=True, connect_timeout=5, read_timeout=25) as connection:
        yield MySQLDailyStore(connection, catalog_schema=CATALOG, works_schema=WORKS)


def seed(db, source_id, revision=1):
    with db.transaction() as cur:
        db.execute(cur, """
            INSERT INTO classical_catalog.foreign_candidate
              (source,source_language,source_id,revision,original_title,author_name,body_form,
               original_chars,original_sha256,manifest_sha256,status)
            VALUES ('wikisource-fr','fr',%s,%s,'Fixture','Fixture','prose',60,%s,%s,'ready')
        """, (str(source_id), str(revision), b"a" * 32, b"b" * 32))
        return cur.lastrowid


def at_day(day):
    return datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc)


def verify_original(*_):
    return {"canonical_url": "https://example.invalid/fixture"}, ORIGINAL


class MySQLIntegration(unittest.TestCase):
    def stage(self, db, day, target):
        owner, stage = db.claim(day, at_day(day).replace(tzinfo=None))
        self.assertIsNone(stage)
        _, candidate = db.load(day, owner)
        db.advance(day, owner, stage="register")
        db.register(day, owner, candidate, verify_original()[0])
        if target == "translating":
            db.advance(day, owner, stage="translating", attempt=1)
            return
        db.advance(day, owner, stage="validate", attempt=1)
        db.publish(day, owner, OUT)
        if target == "index":
            return
        db.start_index(day, owner)
        if target == "indexing":
            return
        db.advance(day, owner, stage="search")
        if target == "notifying":
            db.advance(day, owner, stage="notifying", index_pending=0)

    def test_01_parallel_allocation_and_duplicates(self):
        with store() as db:
            cid = seed(db, 775472)
            self.assertEqual(db.preview(FR)["candidate_id"], cid)
            for offset in (1, 2):
                self.assertEqual(db.preview(FR + timedelta(days=offset))["stage"], "noop")

        def claim(_):
            with store() as db:
                return db.claim(FR, at_day(FR).replace(tzinfo=None))

        with ThreadPoolExecutor(max_workers=4) as pool:
            claims = list(pool.map(claim, range(4)))
        owners = [owner for owner, _ in claims if owner is not None]
        self.assertEqual(len(owners), 1)
        with store() as db:
            owner = owners[0]
            _, candidate = db.load(FR, owner)
            db.advance(FR, owner, stage="register")
            db.register(FR, owner, candidate, verify_original()[0])
            seed(db, 775472, revision=2)
            self.assertEqual(db.preview(FR + timedelta(days=3))["stage"], "noop")
            db.advance(FR, owner, release=True)

    def test_02_process_exit_compensation_and_explicit_resumes(self):
        for number, target in enumerate(("translating", "index", "indexing", "search", "notifying"), 1):
            with self.subTest(target=target):
                day = FR + timedelta(days=number * 3)
                with store() as db:
                    seed(db, 775472 + number)
                pid = os.fork()
                if pid == 0:
                    try:
                        with store() as db:
                            self.stage(db, day, target)
                            os.kill(os.getpid(), signal.SIGKILL)
                    except BaseException:
                        os._exit(78)
                _, status = os.waitpid(pid, 0)
                self.assertEqual(os.waitstatus_to_exitcode(status), -signal.SIGKILL)
                with store() as db:
                    before = db.status(day)
                    self.assertEqual(before["stage"], target)
                    wid = before["work_id"]
                    self.assertEqual(db.recover_interrupted(at_day(day).replace(tzinfo=None), startup=True), 1)
                    self.assertEqual(db.recover_interrupted(at_day(day).replace(tzinfo=None), startup=True), 0)
                    if target == "translating":
                        self.assertEqual(db.status(day)["stage"], "translate_unknown")
                        continue
                    services = FakeServices()
                    services.work_id = wid
                    if target == "notifying":
                        self.assertIsNotNone(db.published_summary(wid))
                        self.assertEqual(db.status(day)["last_error"], "notification_unknown")
                        self.assertEqual(daily_run.run_day(db, services, None, day=day, resume="notify"),
                                         "notification_unknown")
                        self.assertTrue(db.reconcile_notification(day, delivered=False))
                        self.assertEqual(daily_run.run_day(db, services, None, day=day, resume="notify"), "complete")
                        self.assertEqual((services.index_count, services.notify_count), (0, 1))
                    else:
                        self.assertIsNone(db.published_summary(wid))
                        recovered = db.status(day)
                        self.assertEqual((recovered["stage"], recovered["index_pending"]), ("index", 1))
                        self.assertEqual(daily_run.run_day(db, services, None, day=day), "index")
                        self.assertEqual(daily_run.run_day(db, services, None, day=day, resume="index"), "complete")
                        self.assertEqual((services.index_count, services.notify_count), (1, 1))
                    self.assertEqual(services.runner_count, 0)
                    self.assertEqual(db.status(day)["attempt"], 1)
                    self.assertIsNotNone(db.published_summary(wid))

    def test_03_notify_only_after_definite_failure(self):
        day = FR + timedelta(days=21)
        with store() as db, patch.object(daily_run, "verified_original", verify_original):
            seed(db, 776000)
            services = FakeServices()
            services.fail_notify = True
            self.assertEqual(daily_run.run_day(db, services, None, day=day, now=at_day(day)), "notify")
            services.fail_notify = False
            self.assertEqual(daily_run.run_day(db, services, None, day=day, resume="notify"), "complete")
            self.assertEqual((services.runner_count, services.index_count, services.notify_count), (1, 1, 2))


if __name__ == "__main__":
    unittest.main(verbosity=2)
