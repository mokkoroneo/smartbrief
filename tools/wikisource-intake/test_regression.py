"""Replay fixed works using only the content-addressed archive."""

import os
from pathlib import Path
import unittest

from archive import read_object, replay_inputs, verify_original, work_path
from cli import extract
from daily_validation import blocks, verified_original
from mediawiki import sha256
from migrate_archive import FIXED


ARCHIVE_ROOT = os.getenv("WIKISOURCE_ARCHIVE_ROOT")
BATCH_ROOT = os.getenv("WIKISOURCE_BATCH_ROOT")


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


@unittest.skipUnless(BATCH_ROOT, "set WIKISOURCE_BATCH_ROOT to replay the accepted 20261219 batch")
class AcceptedBatchTest(unittest.TestCase):
    def replay(self, language, pageid, revid, chars, paragraphs, manifest_hash, original_hash):
        candidate = dict(source="wikisource-" + language, source_language=language,
                         source_id=pageid, revision=revid, original_chars=chars,
                         manifest_sha256=bytes.fromhex(manifest_hash), original_sha256=bytes.fromhex(original_hash))
        manifest, text = verified_original(Path(BATCH_ROOT), candidate)
        self.assertEqual(text.encode(), read_object(Path(BATCH_ROOT), manifest["original"]))
        self.assertEqual((len(text), len(blocks(text)), sha256(text.encode())), (chars, paragraphs, original_hash))

    def test_le_papa_de_simon(self):
        self.replay("fr", 3780, 15049318, 17621, 105,
                    "47097370a57722f6bab0234e99e55977991a5748086d1a3a7e2144c7c997e3a8",
                    "06d26230556d41165740310be1b2d39f749445a95a2cd1142d7d353b1c8b3709")

    def test_au_printemps(self):
        self.replay("fr", 3781, 9190720, 12774, 50,
                    "cc87e97ac43a5048f177696f3631515898e2ff4ac92dfb19910e3ec143dd958d",
                    "2078847d919eb431cb3f782511f906ed3fb4226e6c17a00da42b8fb3b6bcb0bc")

    def test_la_femme_de_paul(self):
        self.replay("fr", 3782, 15404829, 38262, 157,
                    "aacc90fdef2b8174a80be0dddd07e41cd26c12dd10a79a598357b179e5f30a7c",
                    "d8061a1c42e57b09ec00bc7bedc7085d6c662b8382663f78e609d53960378277")

    def test_die_geschichte_von_der_abgehauenen_hand(self):
        self.replay("de", 153983, 2365383, 30062, 19,
                    "3f23d987de0ec8775557bacd04d9c18ec38fb9133022b18d1c3c01f8b48d8a6a",
                    "82dbd953f3031e811111363df53b6230b59adcf3d8e566dd8ef3b3040c3a92ae")
