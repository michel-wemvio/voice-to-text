"""The log must not grow without limit (Audit 14.10.2026)."""
import os
import tempfile
import unittest

import voicerecord as vr


class LogRotationTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.log = os.path.join(self.dir.name, "voicerecord.log")

    def _write(self, path, size):
        with open(path, "w", encoding="utf-8") as f:
            f.write("x" * size)

    def test_small_log_stays_in_place(self):
        self._write(self.log, 100)
        vr._rotate_log(self.log, max_bytes=1000)
        self.assertEqual(os.path.getsize(self.log), 100)
        self.assertFalse(os.path.exists(self.log + ".1"))

    def test_big_log_moves_to_first_backup(self):
        self._write(self.log, 1001)
        vr._rotate_log(self.log, max_bytes=1000)
        self.assertFalse(os.path.exists(self.log))
        self.assertEqual(os.path.getsize(self.log + ".1"), 1001)

    def test_never_more_than_keep_backups(self):
        for i, size in ((1, 11), (2, 22), (3, 33)):
            self._write(f"{self.log}.{i}", size)
        self._write(self.log, 1001)
        vr._rotate_log(self.log, max_bytes=1000, keep=3)
        self.assertEqual(os.path.getsize(self.log + ".1"), 1001)
        self.assertEqual(os.path.getsize(self.log + ".2"), 11)
        self.assertEqual(os.path.getsize(self.log + ".3"), 22)
        self.assertFalse(os.path.exists(self.log + ".4"))

    def test_missing_log_is_fine(self):
        vr._rotate_log(self.log, max_bytes=1000)
        self.assertFalse(os.path.exists(self.log + ".1"))


if __name__ == "__main__":
    unittest.main()
