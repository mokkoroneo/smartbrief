from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from archive import archive_path, object_ref, publish, read_object, work_path
from mediawiki import Rejected


class ArchiveTest(unittest.TestCase):
    def test_immutable_publish_and_reuse(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for relative in (object_ref(b"fixed")["path"], work_path("wikisource-fr", 1, 2)):
                self.assertTrue(publish(root, relative, b"fixed"))
                original = root / relative
                before = original.stat().st_mtime_ns
                self.assertFalse(publish(root, relative, b"fixed"))
                with self.assertRaisesRegex(Rejected, "archive_conflict"):
                    publish(root, relative, b"changed")
                self.assertEqual(original.read_bytes(), b"fixed")
                self.assertEqual(original.stat().st_mtime_ns, before)
            self.assertEqual(list(root.rglob(".pending-*")), [])

    def test_object_integrity_and_path_validation(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            ref = object_ref(b"fixed")
            publish(root, ref["path"], b"fixed")
            self.assertEqual(read_object(root, ref), b"fixed")
            with self.assertRaisesRegex(Rejected, "archive_object_integrity"):
                read_object(root, ref | {"bytes": 10})
            with self.assertRaisesRegex(Rejected, "archive_object_path"):
                read_object(root, ref | {"path": "../source.txt"})
            for relative in ("../manifest.json", ".. /manifest.json", "C:/manifest.json",
                             "/manifest.json", "works\\manifest.json"):
                with self.subTest(relative=relative), self.assertRaisesRegex(Rejected, "archive_path"):
                    archive_path(root, relative)
