"""History resilience tests for Store.add_history / read_history (history.jsonl).

These tests use real temporary files and verify the append-only, self-healing
behavior of history.jsonl, including truncated final lines and malformed records.

Do NOT rewrite history into a different storage system.
Do NOT implement atomic full-file history replacement.
"""
import json
import tempfile
import unittest
from pathlib import Path

from core.store import Store


class HistoryResilienceTests(unittest.TestCase):
    """Tests for the resilience of the append-only history.jsonl file."""

    def _write_lines(self, hist_path: Path, lines):
        """Write *lines* (list of JSON-serializable dicts) as JSONL to *hist_path*."""
        with open(hist_path, "w", encoding="utf-8") as f:
            for rec in lines:
                f.write(json.dumps(rec) + "\n")

    def test_multiple_valid_entries_are_readable(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            hist = base / "history.jsonl"
            s = Store(base)
            s.hist_file = hist
            entries = [
                {"time": "2026-11-28 10:00:00", "serial": "A", "action": "apply", "target": "t1", "old": "{}", "new": "{\"x\":1}", "ok": True, "detail": ""},
                {"time": "2026-11-28 10:01:00", "serial": "A", "action": "revert", "target": "t1", "old": "{\"x\":1}", "new": "{}", "ok": True, "detail": ""},
                {"time": "2026-11-28 10:02:00", "serial": "B", "action": "apply", "target": "t2", "old": "{}", "new": "{\"y\":2}", "ok": True, "detail": ""},
            ]
            self._write_lines(hist, entries)
            recs = s.read_history()
            self.assertEqual(len(recs), 3)
            # read_history returns newest first
            self.assertEqual(recs[0]["action"], "apply")
            self.assertEqual(recs[0]["serial"], "B")

    def test_truncated_final_entry_does_not_invalidate_preceding_entries(self):
        """A truncated final line (simulating crash mid-append) is skipped; prior entries survive."""
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            hist = base / "history.jsonl"
            s = Store(base)
            s.hist_file = hist
            entries = [
                {"time": "2026-11-28 10:00:00", "serial": "A", "action": "a0", "target": "t", "old": "", "new": "", "ok": True, "detail": ""},
                {"time": "2026-11-28 10:01:00", "serial": "A", "action": "a1", "target": "t", "old": "", "new": "", "ok": True, "detail": ""},
                {"time": "2026-11-28 10:02:00", "serial": "A", "action": "a2", "target": "t", "old": "", "new": "", "ok": True, "detail": ""},
                {"time": "2026-11-28 10:03:00", "serial": "A", "action": "a3", "target": "t", "old": "", "new": "", "ok": True, "detail": ""},
            ]
            self._write_lines(hist, entries)
            # Now truncate the final line to simulate a crash mid-append
            raw = hist.read_text(encoding="utf-8")
            lines = raw.splitlines()
            # Overwrite the file with all complete lines plus a truncated final line
            truncated = "\n".join(lines[:-1] + ['{"time": "2026-11-28 10:04:00", "serial": "A", "action": "a4{'])
            hist.write_text(truncated, encoding="utf-8")
            recs = s.read_history()
            # The 4 complete entries should survive; the truncated final line is skipped
            # 3 complete entries survive; the truncated 4th line is skipped
            self.assertEqual(len(recs), 3, "truncated final line must not invalidate preceding entries")
            self.assertEqual(recs[0]["action"], "a2")  # newest valid entry
            self.assertEqual(recs[-1]["action"], "a0")  # oldest valid entry

    def test_multiple_truncated_final_lines_only_last_is_truncated(self):
        """Only the final line is affected by a mid-append crash; earlier complete lines survive."""
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            hist = base / "history.jsonl"
            s = Store(base)
            s.hist_file = hist
            entries = [
                {"time": "2026-11-28 10:00:00", "serial": "A", "action": "a0", "target": "t", "old": "", "new": "", "ok": True, "detail": ""},
                {"time": "2026-11-28 10:01:00", "serial": "A", "action": "a1", "target": "t", "old": "", "new": "", "ok": True, "detail": ""},
            ]
            self._write_lines(hist, entries)
            # Simulate: the file has 2 complete lines, and a 3rd line that was being written
            # when the crash happened — only the last 10 chars of the 3rd line are present
            raw = hist.read_text(encoding="utf-8")
            complete = raw  # 2 complete lines
            partial_third = '{"time": "2026-11-28 10:02:00", "serial": "A", "act'
            hist.write_text(complete + partial_third, encoding="utf-8")
            recs = s.read_history()
            self.assertEqual(len(recs), 2)
            self.assertEqual(recs[0]["action"], "a1")
            self.assertEqual(recs[1]["action"], "a0")

    def test_empty_history_file_returns_empty_list(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            hist = base / "history.jsonl"
            s = Store(base)
            s.hist_file = hist
            hist.write_text("", encoding="utf-8")
            recs = s.read_history()
            self.assertEqual(recs, [])

    def test_missing_history_file_returns_empty_list(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            hist = base / "history.jsonl"
            s = Store(base)
            s.hist_file = hist
            # No file written
            recs = s.read_history()
            self.assertEqual(recs, [])

    def test_malformed_line_in_middle_is_skipped(self):
        """A malformed line between valid lines is skipped; valid lines before and after survive."""
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            hist = base / "history.jsonl"
            s = Store(base)
            s.hist_file = hist
            with open(hist, "w", encoding="utf-8") as f:
                f.write(json.dumps({"time": "2026-11-28 10:00:00", "serial": "A", "action": "before", "target": "t", "old": "", "new": "", "ok": True, "detail": ""}) + "\n")
                f.write("{not json\n")
                f.write(json.dumps({"time": "2026-11-28 10:02:00", "serial": "A", "action": "after", "target": "t", "old": "", "new": "", "ok": True, "detail": ""}) + "\n")
            recs = s.read_history()
            self.assertEqual(len(recs), 2)
            actions = [r["action"] for r in recs]
            self.assertIn("before", actions)
            self.assertIn("after", actions)

    def test_history_serial_filter_works(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            hist = base / "history.jsonl"
            s = Store(base)
            s.hist_file = hist
            entries = [
                {"time": "2026-11-28 10:00:00", "serial": "A", "action": "apply", "target": "t", "old": "", "new": "", "ok": True, "detail": ""},
                {"time": "2026-11-28 10:01:00", "serial": "B", "action": "apply", "target": "t", "old": "", "new": "", "ok": True, "detail": ""},
                {"time": "2026-11-28 10:02:00", "serial": "A", "action": "revert", "target": "t", "old": "", "new": "", "ok": True, "detail": ""},
            ]
            self._write_lines(hist, entries)
            recs_a = s.read_history(serial="A")
            self.assertEqual(len(recs_a), 2)
            self.assertTrue(all(r["serial"] == "A" for r in recs_a))
            recs_b = s.read_history(serial="B")
            self.assertEqual(len(recs_b), 1)
            self.assertEqual(recs_b[0]["serial"], "B")

    def test_add_history_appends_one_line(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            s = Store(base)
            s.add_history("apply", "t1", "{}", "{\"x\":1}", True, "", serial="A")
            s.add_history("revert", "t1", "{\"x\":1}", "{}", True, "", serial="A")
            lines = s.hist_file.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 2)
            rec0 = json.loads(lines[0])
            self.assertEqual(rec0["action"], "apply")
            self.assertEqual(rec0["serial"], "A")
            rec1 = json.loads(lines[1])
            self.assertEqual(rec1["action"], "revert")

    def test_existing_history_preserved_after_add(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            s = Store(base)
            # Pre-populate history
            s.add_history("old_action", "t0", "", "", True, "", serial="A")
            before = s.read_history()
            self.assertEqual(len(before), 1)
            # Add more history
            s.add_history("new_action", "t1", "{}", "{}", True, "", serial="A")
            after = s.read_history()
            self.assertEqual(len(after), 2)
            # The old entry is still there
            self.assertEqual(before[0]["action"], "old_action")
            self.assertEqual(after[1]["action"], "old_action")

    def test_concurrent_write_assumption_is_single_process(self):
        """Document the current single-process assumption: no cross-process locking.

        The test itself does not test cross-process behavior (that would require
        multiple processes). It verifies that within a single process, sequential
        add_history calls produce valid JSONL without interleaving.
        """
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            s = Store(base)
            # Write many entries sequentially (simulating single-process concurrent access
            # would require threading, which is beyond this test's scope)
            for i in range(10):
                s.add_history(f"action{i}", f"t{i}", "", "", True, "", serial="A")
            lines = s.hist_file.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 10)
            # Every line must be valid JSON
            for line in lines:
                rec = json.loads(line)
                self.assertIn("time", rec)
                self.assertIn("serial", rec)
            # All entries have the same serial (single-process, single-store)
            recs = s.read_history()
            self.assertTrue(all(r["serial"] == "A" for r in recs))


class HistoryAppendBehaviorTests(unittest.TestCase):
    """Tests documenting the exact append behavior of history.jsonl."""

    def test_each_add_history_writes_one_line_with_trailing_newline(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            s = Store(base)
            s.add_history("test", "target", "old", "new", True)
            raw = s.hist_file.read_text(encoding="utf-8")
            # Should end with exactly one newline
            self.assertTrue(raw.endswith("\n"))
            self.assertEqual(raw.count("\n"), 1)
            rec = json.loads(raw.strip())
            self.assertEqual(rec["action"], "test")

    def test_multiple_add_history_calls_produce_separate_lines(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            s = Store(base)
            for i in range(5):
                s.add_history(f"a{i}", f"t{i}", "", "", True)
            raw = s.hist_file.read_text(encoding="utf-8")
            lines = raw.splitlines()
            self.assertEqual(len(lines), 5)
            # Each line is a complete JSON object
            for line in lines:
                obj = json.loads(line)
                self.assertIsInstance(obj, dict)
