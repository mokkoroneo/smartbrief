import contextlib
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest.mock import patch

import daily_run
from daily_store import DailyStore
from daily_validation import validate_translation, verified_original

FR = date(2026, 12, 13)
NOW = datetime(2026, 12, 12, 21, tzinfo=timezone.utc)
ORIGINAL = "La cloche sonne.\n\nLe voyage se termine.\n"
OUT = {
    "japanese_title": "旅の終わり",
    "summary_300": "旅人は鐘の音を頼りに道を進む。" * 12,
    "summary_hq": "\n\n".join(f"【第{i}章】\n\n" + "旅人は鐘の音を頼りに道を進む。" * 12 for i in range(4)),
    "catchphrase": "鐘の響きが旅の終わりを告げる",
    "insight": ("旅人にとって鐘の響きには特別な意味がある。" * 4 + "\n\n"
                + "旅の終わりは帰る場所の意味を改めて知らせる。" * 4),
    "translated_text": "鐘が鳴る。\n\n旅が終わる。",
}


def raw(data):
    return json.dumps(data, ensure_ascii=False).encode("utf-8")


class FakeServices:
    def __init__(self):
        self.runner_responses = [("OK", raw(OUT))]
        self.runner_count = self.index_count = self.notify_count = 0
        self.queries = []
        self.idle = True
        self.fail_index = self.miss_search = self.fail_notify = False
        self.fail_title = False

    def translate(self, work_id, prompt, *, timeout):
        assert timeout >= 1950 and "La cloche sonne" in prompt
        self.runner_count += 1
        response = self.runner_responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    def runner_idle(self):
        return self.idle

    def index_one(self, work_id):
        self.work_id = work_id
        self.index_count += 1
        if self.fail_index:
            raise ConnectionError()

    def meaning_query(self, work_id):
        return "物語の意味を表す照会"

    def search_top_ten(self, query):
        self.queries.append(query)
        if self.fail_title and query == OUT["japanese_title"]:
            raise ConnectionError()
        return list(range(20, 30)) + [self.work_id] if self.miss_search else [self.work_id]

    def notify(self, day, candidate, work_id):
        self.notify_count += 1
        if self.fail_notify:
            raise ConnectionError()


class DailyTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.services = FakeServices()
        self.db = self.connect()
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE classical_catalog.foreign_candidate (
                candidate_id INTEGER PRIMARY KEY, source TEXT, source_language TEXT, source_id TEXT,
                revision TEXT, original_title TEXT, body_form TEXT, status TEXT, work_id INTEGER UNIQUE,
                author_name TEXT DEFAULT 'Synthetic',
                UNIQUE(source,source_language,source_id,revision));
            CREATE TABLE classical_catalog.foreign_daily_slot (
                slot_date TEXT PRIMARY KEY, priority_language TEXT, stage TEXT, candidate_id INTEGER UNIQUE,
                work_id INTEGER UNIQUE, lease_owner BLOB, lease_until TEXT, attempt INTEGER DEFAULT 0,
                index_pending INTEGER DEFAULT 0, last_error TEXT, notification TEXT DEFAULT 'pending',
                runner_output BLOB, FOREIGN KEY(candidate_id) REFERENCES foreign_candidate(candidate_id));
            CREATE TABLE classical_catalog.work_source (
                source TEXT,source_language TEXT,source_id TEXT,work_id INTEGER,canonical_url TEXT,revision TEXT,
                UNIQUE(source,source_language,source_id));
            CREATE TABLE aozora_db.works (
                work_id INTEGER PRIMARY KEY,title TEXT,original_title TEXT,author_name TEXT,aozora_url TEXT,
                category TEXT,is_hq INTEGER,summary_short TEXT,summary_long TEXT,catchphrase TEXT,insight TEXT,body_text TEXT);
            CREATE TABLE aozora_db.work_listing_state (
                work_id INTEGER PRIMARY KEY,listing_policy TEXT,skip_summary_queue INTEGER,
                primary_group_id INTEGER,edition_group_id INTEGER,series_group_id INTEGER);
            INSERT INTO classical_catalog.foreign_candidate VALUES
                (1,'wikisource-fr','fr','1','1','Synthetic','prose','ready',NULL,'Synthetic');
        """)
        reader = patch.object(daily_run, "verified_original", return_value=(
            {"canonical_url": "https://fr.wikisource.org/wiki/Synthetic", "author": "Synthetic"}, ORIGINAL))
        self.archive = reader.start()
        self.addCleanup(reader.stop)

    def connect(self):
        db = sqlite3.connect(self.root / "control", isolation_level=None, timeout=10)
        db.execute("ATTACH DATABASE ? AS classical_catalog", (str(self.root / "catalog"),))
        db.execute("ATTACH DATABASE ? AS aozora_db", (str(self.root / "works-db"),))
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def run_slot(self, day=None, *, resume=False):
        return daily_run.run_day(DailyStore(self.db, sqlite=True), self.services, self.root,
                                 day=day, now=NOW, resume=resume)

    def slot(self):
        return self.db.execute("""
            SELECT stage,attempt,index_pending,notification,last_error
            FROM classical_catalog.foreign_daily_slot WHERE slot_date='2026-12-13'
        """).fetchone()

    def visibility(self):
        return self.db.execute("SELECT listing_policy FROM aozora_db.work_listing_state").fetchone()[0]

    def test_01_french_ready(self):
        self.services.fail_title = True
        with self.assertLogs("daily_run", level="INFO") as logs:
            self.assertEqual(self.run_slot(), "complete")
        self.assertTrue(any("reference_title_rank" in line and "unavailable" in line for line in logs.output))
        self.assertEqual(self.slot(), ("complete", 1, 0, "sent", None))
        self.assertEqual(self.visibility(), "show_in_list")
        self.assertEqual(self.services.queries, ["物語の意味を表す照会",
                                                 OUT["japanese_title"] + " " + OUT["summary_300"],
                                                 OUT["japanese_title"]])

    def test_publication_adds_badge_after_catchphrase_length_validation(self):
        phrase = "鐘" * 45
        self.services.runner_responses = [("OK", raw({**OUT, "catchphrase": phrase}))]
        self.assertEqual(self.run_slot(), "complete")
        self.assertEqual(self.db.execute("SELECT catchphrase FROM aozora_db.works").fetchone(),
                         ("【完訳】 " + phrase,))

    def test_publication_preserves_existing_full_translation_badge(self):
        phrase = "【完訳】 " + OUT["catchphrase"]
        self.services.runner_responses = [("OK", raw({**OUT, "catchphrase": phrase}))]
        self.assertEqual(self.run_slot(), "complete")
        self.assertEqual(self.db.execute("SELECT catchphrase FROM aozora_db.works").fetchone(), (phrase,))

    def test_02_german_noop(self):
        self.assertEqual(self.run_slot(date(2026, 12, 14)), "noop")
        self.assertEqual(self.db.execute("SELECT priority_language FROM classical_catalog.foreign_daily_slot").fetchone(), ("de",))
        self.assertEqual(self.services.runner_count, 0)

    def test_03_russian_noop(self):
        self.assertEqual(self.run_slot(date(2026, 12, 15)), "noop")
        self.assertEqual(self.db.execute("SELECT priority_language FROM classical_catalog.foreign_daily_slot").fetchone(), ("ru",))
        self.assertEqual(self.services.runner_count, 0)

    def test_04_duplicate_candidate_and_concurrent_dispatch(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("""
                INSERT INTO classical_catalog.foreign_candidate
                SELECT 99,source,source_language,source_id,revision,original_title,body_form,status,work_id,author_name
                FROM classical_catalog.foreign_candidate WHERE candidate_id=1
            """)
        self.db.executescript("""
            UPDATE classical_catalog.foreign_candidate SET candidate_id=3 WHERE candidate_id=1;
            INSERT INTO classical_catalog.foreign_candidate VALUES
                (1,'wikisource-fr','fr','67143','1','Complete','prose','complete',67143,'Synthetic'),
                (2,'wikisource-fr','fr','67143','2','Registered, other revision','prose','ready',NULL,'Synthetic');
            INSERT INTO classical_catalog.work_source VALUES ('wikisource-fr','fr','67143',67143,'fixture','1');
        """)
        entered, release = Event(), Event()
        first_translate = self.services.translate

        def pause(*args, **kwargs):
            entered.set()
            if not release.wait(10):
                raise TimeoutError()
            return first_translate(*args, **kwargs)

        self.services.translate = pause

        def worker():
            with contextlib.closing(self.connect()) as db:
                return daily_run.run_day(DailyStore(db, sqlite=True), self.services, self.root, now=NOW)

        with ThreadPoolExecutor() as pool:
            task = pool.submit(worker)
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(self.run_slot(), "translating")
                self.assertEqual(self.run_slot(date(2026, 12, 16)), "noop")
            finally:
                release.set()
            self.assertEqual(task.result(), "complete")
        self.assertEqual(self.run_slot(), "complete")
        self.assertEqual(self.services.runner_count, 1)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM aozora_db.works").fetchone(), (1,))
        self.assertEqual(self.db.execute("SELECT candidate_id FROM classical_catalog.foreign_daily_slot WHERE candidate_id IS NOT NULL").fetchone(), (3,))

    def test_05_archive_hashes_stop_before_registration(self):
        self.archive.side_effect = ValueError("manifest_sha_mismatch")
        self.assertEqual(self.run_slot(), "failed")
        self.assertEqual(self.slot()[-1], "archive_verification")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM aozora_db.works").fetchone(), (0,))
        candidate = dict(source="wikisource-fr", source_language="fr", source_id="1", revision="1",
                         manifest_sha256=b"0" * 32, original_sha256=b"0" * 32, original_chars=len(ORIGINAL))
        manifest = self.root / "works/wikisource-fr/1/1/manifest.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_bytes(b"{}\n")
        with self.assertRaisesRegex(ValueError, "manifest_sha_mismatch"):
            verified_original(self.root, candidate)
        candidate["manifest_sha256"] = sha256(manifest.read_bytes()).digest()
        with (patch("daily_validation.replay_inputs", return_value=(
                {"source_language": "fr", "original": {}}, [])),
              patch("daily_validation.extract", return_value=(ORIGINAL.encode(), {})),
              patch("daily_validation.verify_original")):
            with self.assertRaisesRegex(ValueError, "original_sha_mismatch"):
                verified_original(self.root, candidate)

    def test_06_missing_heading_stops_before_publication(self):
        self.services.runner_responses = [("OK", raw(OUT | {"summary_hq": "旅の長い要約。" * 100}))]
        self.assertEqual(self.run_slot(), "failed")
        self.assertEqual(self.slot()[-1], "translation_validation")
        self.assertEqual(self.visibility(), "hide_alt_edition")
        self.assertEqual(self.services.index_count, 0)

    def test_07_runner_timeout_resumes_once(self):
        self.services.runner_responses.insert(0, ("CODEX_TIMEOUT", b""))
        self.assertEqual(self.run_slot(), "complete")
        self.assertEqual(self.slot()[1], 2)
        self.assertEqual(self.services.runner_count, 2)

    def test_07_runner_timeout_limit(self):
        self.services.runner_responses = [("CODEX_TIMEOUT", b"")] * 2
        self.assertEqual(self.run_slot(), "failed")
        self.assertEqual(self.slot()[-1], "runner_timeout_limit")
        self.assertEqual(self.run_slot(), "failed")
        self.assertEqual(self.services.runner_count, 2)

    def test_07_runner_unknown_and_busy(self):
        self.services.runner_responses = [("RUNNER_BUSY", b""), ("QUOTA_LIMITED", b""), TimeoutError()]
        for code in ("RUNNER_BUSY", "QUOTA_LIMITED"):
            self.assertEqual(self.run_slot(), "translate")
            self.assertEqual(self.slot()[1], 0)
            self.assertEqual(self.slot()[-1], code)
        self.assertEqual(self.run_slot(), "translate_unknown")
        self.assertEqual(self.run_slot(resume=True), "translate_unknown")
        self.assertEqual(self.services.runner_count, 3)

    def test_07_runner_timeout_requires_observed_idle(self):
        self.services.runner_responses = [("CODEX_TIMEOUT", b"")]
        self.services.idle = False
        self.assertEqual(self.run_slot(), "translate_unknown")
        self.assertEqual(self.slot()[-1], "runner_idle_unconfirmed")
        self.assertEqual(self.services.runner_count, 1)

    def test_08_index_and_search_failures_hide_and_keep_translation(self):
        self.services.fail_index = True
        self.assertEqual(self.run_slot(), "index")
        self.assertEqual(self.slot(), ("index", 1, 1, "pending", "index_failed"))
        self.assertEqual(self.visibility(), "hide_alt_edition")
        self.assertEqual(self.run_slot(), "index")
        self.assertEqual(self.services.index_count, 1)
        self.services.fail_index = False
        self.services.miss_search = True
        self.assertEqual(self.run_slot(resume=True), "index")
        self.assertEqual(self.slot()[-1], "search_failed")
        self.assertEqual(self.visibility(), "hide_alt_edition")
        self.assertEqual(self.db.execute("SELECT body_text FROM aozora_db.works").fetchone(), (OUT["translated_text"],))
        self.services.miss_search = False
        self.assertEqual(self.run_slot(resume=True), "complete")
        self.assertEqual(self.services.runner_count, 1)
        self.assertEqual(self.services.index_count, 3)

    def test_09_notification_failure_resumes_only_notification(self):
        self.services.fail_notify = True
        self.assertEqual(self.run_slot(), "notify")
        self.assertEqual(self.slot(), ("notify", 1, 0, "failed", "notification_failed"))
        self.assertEqual(self.visibility(), "show_in_list")
        self.services.fail_notify = False
        self.assertEqual(self.run_slot(resume=True), "complete")
        self.assertEqual((self.services.runner_count, self.services.index_count, self.services.notify_count), (1, 1, 2))


class ValidationTests(unittest.TestCase):
    def test_invalid_translation_values(self):
        for change, error in [
            ({"summary_300": "短すぎる"}, "length:summary_300"),
            ({"summary_hq": "内容だけ。" * 160}, "summary_hq_headings"),
            ({"catchphrase": "短い"}, "length:catchphrase"),
            ({"insight": OUT["insight"].replace("\n\n", "")}, "insight_paragraphs"),
            ({"japanese_title": " "}, "empty_or_nonstring"),
            ({"translated_text": "鐘が鳴る。\n\nLe voyage se termine."}, "untranslated_text"),
            ({"translated_text": "鐘が鳴る。 Le voyage se termine.\n\n旅が終わる。"}, "untranslated_text"),
            ({"translated_text": "鐘が鳴る。\n\n旅が終わる。cloche"}, "untranslated_text"),
            ({"translated_text": "鐘が鳴る。\n\n旅が終わる。 Заря"}, "untranslated_text"),
            ({"translated_text": "鐘が鳴る。\x00\n\n旅が終わる。"}, "invalid_character"),
            ({"translated_text": "鐘が鳴る。\ufffd\n\n旅が終わる。"}, "invalid_character"),
            ({"translated_text": "鐘が鳴る。\n\n旅が終わる。Ã©"}, "invalid_character"),
            ({"translated_text": "鐘が鳴る。旅が終わる。"}, "translated_paragraphs"),
        ]:
            with self.subTest(change=tuple(change), error=error), self.assertRaisesRegex(ValueError, error):
                validate_translation(raw(OUT | change), ORIGINAL, "prose")
        with self.assertRaisesRegex(ValueError, "duplicate_key"):
            validate_translation(b'{"japanese_title":"a","japanese_title":"b"}', ORIGINAL, "prose")

    def test_verse_preserves_lines_per_stanza_and_prose_allows_reflow(self):
        original = "La cloche\nElle sonne\n\nLa fin\n"
        validate_translation(raw(OUT), original, "prose")
        with self.assertRaisesRegex(ValueError, "translated_stanza_lines"):
            validate_translation(raw(OUT), original, "verse")
        validate_translation(raw(OUT | {"translated_text": "鐘が\n鳴る。\n\n旅が終わる。"}), original, "verse")
