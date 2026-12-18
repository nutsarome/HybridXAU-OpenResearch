"""Exercise handoff writers only on disposable copies."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts.handoff import MARKER, append_entry


class HandoffTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "AI_HANDOFF.md"
        self.original = f"# บริบทเดิม\n\n{MARKER}\n\nงานก่อนหน้า\n".encode("utf-8")
        self.path.write_bytes(self.original)

    def test_concurrent_append_preserves_utf8_and_history(self):
        def write(i):
            return append_entry(
                self.path, "UPDATE", f"AI-{i}", f"งาน {i}", "ทดสอบ\nผ่าน", f"ถัดไป {i}"
            )

        with ThreadPoolExecutor(max_workers=2) as workers:
            headings = list(workers.map(write, range(4)))
        self.assertTrue(self.path.read_bytes().startswith(self.original))
        saved = self.path.read_text(encoding="utf-8")
        for i, title in enumerate(headings):
            self.assertIn("+07:00", title)
            self.assertEqual(saved.count(title), 1)
            self.assertIn(
                f"{title}\n\n- งาน — งาน {i}\n- หลักฐาน — ทดสอบ ผ่าน\n- ต่อไป — ถัดไป {i}\n",
                saved,
            )

    def test_invalid_entry_preserves_file(self):
        for stage, agent in [("DELETE", "AI"), ("DONE", " ")]:
            with self.assertRaises(ValueError):
                append_entry(self.path, stage, agent, "work", "checks", "next")
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_missing_log_cannot_be_silently_replaced(self):
        self.path.write_text("other file", encoding="utf8")
        with self.assertRaises(ValueError):
            append_entry(self.path, "START", "AI", "work", "checks", "next")
        self.assertEqual(self.path.read_bytes(), b"other file")
