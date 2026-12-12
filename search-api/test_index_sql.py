"""Exercise the catalog queries against a disposable in-memory row set."""

from pathlib import Path
import re
import sqlite3
import unittest


def catalog_query(name):
    source = Path(__file__).with_name("catalog.go").read_text(encoding="utf-8")
    constants = dict(re.findall(r"(?m)^const (\w+) = ((?:[^\n`]*`[^`]*`)*[^\n`]*)", source))

    def expand(key):
        tokens = re.split(r"`([^`]*)`", constants[key])
        sql = []
        for i, token in enumerate(tokens):
            if i % 2:
                sql.append(token)
            else:
                sql.extend(expand(name) for name in re.findall(r"\b\w+\b", token))
        return "".join(sql)

    return expand(name)


class IndexSQLTest(unittest.TestCase):
    def setUp(self):
        self.catalog = sqlite3.connect(":memory:")
        self.addCleanup(self.catalog.close)
        self.catalog.create_function("REGEXP_REPLACE", 3,
                                     lambda value, pattern, replacement: value)
        self.catalog.executescript("""
            CREATE TABLE works (
              work_id INTEGER PRIMARY KEY, title TEXT, author_name TEXT, category TEXT,
              full_text TEXT, full_text_len INTEGER, body_text TEXT, body_text_len INTEGER,
              is_hq INTEGER, summary_short TEXT, summary_300 TEXT
            );
            CREATE TABLE work_listing_state (
              work_id INTEGER PRIMARY KEY, listing_policy TEXT, series_group_id INTEGER, edition_group_id INTEGER
            );
            CREATE TABLE work_groups (group_id INTEGER, canonical_work_id INTEGER, summary_300_source_work_id INTEGER);
        """)
        self.single = catalog_query("indexSingleWorkSQL")
        self.bulk = catalog_query("indexWorksSQL")

    def work(self, id=67142, category="TRANSLATION", policy="show_in_list", hq=1, summary="公開要約",
             body_len=3, full_text=None, full_len=None):
        self.catalog.execute("INSERT INTO works VALUES (?,?,?,?,?,?,?,?,?,?,NULL)",
                             (id, "邦題", "著者", category, full_text, full_len, "訳文", body_len, hq, summary))
        if policy is not None:
            self.catalog.execute("INSERT INTO work_listing_state VALUES (?,?,NULL,NULL)", (id, policy))

    def test_null_original_is_eligible_only_for_single_id_translation(self):
        self.work()
        row, = self.catalog.execute(self.single, (100, 67142))
        self.assertEqual(row, (67142, "邦題", "著者", "公開要約", "", "show_in_list", 67142, 1))
        self.assertEqual(self.catalog.execute(self.bulk, (100, 0)).fetchall(), [])

    def test_ineligible_translations(self):
        for index, inputs in enumerate([
            {"policy": "hide_alt_edition"}, {"policy": None}, {"policy": "under_series_parent"},
            {"hq": None}, {"hq": 0}, {"summary": None}, {"summary": "  "},
            {"body_len": 0}, {"body_len": None},
        ], 1):
            with self.subTest(inputs=inputs):
                self.work(id=index, **inputs)
                self.assertEqual(self.catalog.execute(self.single, (100, index)).fetchall(), [])
        self.work(id=100)
        self.assertEqual(self.catalog.execute(self.single, (100, 101)).fetchall(), [])

    def test_legacy_eligibility_for_bulk_and_single_id(self):
        self.work(1, category=None, policy=None, full_text="原文", full_len=101)
        self.work(2, category="Gutenberg", policy="under_series_parent", full_text="原文", full_len=101)
        self.work(3, category="Gutenberg", policy="hide_alt_edition", full_text="原文", full_len=101)
        self.work(4, category="Gutenberg", full_text="原文", full_len=100)
        self.work(5, full_text="原文", full_len=101)
        self.work(6, full_text="原文", full_len=101, hq=None)
        self.assertEqual([row[0] for row in self.catalog.execute(self.bulk, (100, 0))], [1, 2, 5])
        for id in range(1, 7):
            self.assertEqual(bool(self.catalog.execute(self.single, (100, id)).fetchall()), id in {1, 2, 5})


if __name__ == "__main__":
    unittest.main()
