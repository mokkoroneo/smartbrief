"""Replay fixed works using only the content-addressed archive."""

import os
from pathlib import Path
import unittest

from archive import replay_inputs, verify_original, work_path
from cli import extract
from mediawiki import sha256
from migrate_archive import FIXED


ARCHIVE_ROOT = os.getenv("WIKISOURCE_ARCHIVE_ROOT")


@unittest.skipUnless(ARCHIVE_ROOT, "set WIKISOURCE_ARCHIVE_ROOT to replay the archive")
class RegressionTest(unittest.TestCase):
    def replay(self, language):
        source_id, revision, chars, digest = FIXED[language]
        root = Path(ARCHIVE_ROOT)
        relative = work_path(f"wikisource-{language}", source_id, revision)
        pins, inputs = replay_inputs(root, relative)
        raw, evidence = extract(pins, *inputs)
        self.assertEqual((len(raw.decode("utf-8")), sha256(raw)), (chars, digest))
        self.assertEqual((evidence["unicode_scalars"], evidence["sha256"]), (chars, digest))
        verify_original(root, pins["original"], raw)

    def test_67140_fr(self):
        self.replay("fr")

    def test_67141_de(self):
        self.replay("de")

    def test_67142_ru(self):
        self.replay("ru")
