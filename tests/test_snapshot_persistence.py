"""Snapshot persistence failure tests.

These tests verify that incomplete snapshot data is not falsely treated as
valid, and that existing snapshots remain intact when operations fail.

Do NOT redesign snapshot persistence.
"""
import json
import tempfile
import unittest
from pathlib import Path

from core.engine import Engine
from core.store import Store
from core.tweaks import TWEAK_BY_ID
from tests.test_core import FakeAdb


class FakeStoreForSnapshot:
    """A store-like object that records snapshot writes for inspection."""

    def __init__(self, d):
        self.dir = Path(d)
        (self.dir / "snapshots").mkdir(parents=True, exist_ok=True)
        (self.dir / "reports").mkdir(parents=True, exist_ok=True)
        self.state = {"devices": {}, "schema": 2}
        self.h = []

    def save(self):
        pass

    def add_history(self, *a, **k):
        self.h.append(a)

    def read_history(self, n=300):
        return []

    def device_state(self, serial):
        d = self.state["devices"].setdefault(serial, {})
        d.setdefault("originals", {})
        d.setdefault("apps", {})
        return d


class SnapshotFailureTests(unittest.TestCase):
    """Tests for snapshot persistence under failure conditions."""

    def test_partial_snapshot_file_is_ignored_by_latest_snapshot(self):
        """A snapshot file that contains incomplete JSON is ignored."""
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            (base / "snapshots").mkdir()
            partial = base / "snapshots" / "partial.json"
            partial.write_text('{"time": 123, "serial": "A", "values": {', encoding="utf-8")
            st = FakeStoreForSnapshot(t)
            adb = FakeAdb()
            adb.serial = "A"
            e = Engine(adb, st)
            snap = e.latest_snapshot()
            self.assertIsNone(snap, "partial snapshot file must be ignored")

    def test_valid_snapshot_is_read_correctly(self):
        """A valid snapshot file is read and returns the correct path."""
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            (base / "snapshots").mkdir()
            valid = {
                "time": 1234567890,
                "serial": "A",
                "values": {"global/window_animation_scale": "1.0"},
                "apps": {}
            }
            snap_path = base / "snapshots" / "snap.json"
            snap_path.write_text(json.dumps(valid, indent=2), encoding="utf-8")
            st = FakeStoreForSnapshot(t)
            adb = FakeAdb()
            adb.serial = "A"
            e = Engine(adb, st)
            snap = e.latest_snapshot()
            self.assertIsNotNone(snap)
            self.assertEqual(snap.name, "snap.json")

    def test_snapshot_file_with_bad_serial_is_skipped(self):
        """A snapshot file whose serial doesn't match is skipped by latest_snapshot."""
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            (base / "snapshots").mkdir()
            wrong_serial = {
                "time": 1234567890,
                "serial": "B",  # different from the engine's serial
                "values": {},
                "apps": {}
            }
            snap_path = base / "snapshots" / "snap_b.json"
            snap_path.write_text(json.dumps(wrong_serial), encoding="utf-8")
            st = FakeStoreForSnapshot(t)
            adb = FakeAdb()
            adb.serial = "A"
            e = Engine(adb, st)
            snap = e.latest_snapshot()
            self.assertIsNone(snap, "snapshot with wrong serial must be skipped")

    def test_corrupt_snapshot_file_does_not_crash_latest_snapshot(self):
        """A file that raises on read (e.g., permission error, bad JSON) is handled gracefully.

        latest_snapshot wraps json.loads in try/except, so any file that cannot be
        parsed is skipped. We verify this by writing a file with non-JSON content.
        """
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            (base / "snapshots").mkdir()
            bad_path = base / "snapshots" / "bad.json"
            bad_path.write_text("this is not json", encoding="utf-8")
            st = FakeStoreForSnapshot(t)
            adb = FakeAdb()
            adb.serial = "A"
            e = Engine(adb, st)
            # latest_snapshot should skip the bad file and return None
            snap = e.latest_snapshot()
            self.assertIsNone(snap, "snapshot that cannot be parsed must be skipped")

    def test_multiple_snapshots_returns_newest_matching_serial(self):
        """latest_snapshot returns the newest snapshot matching the engine's serial."""
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            (base / "snapshots").mkdir()
            # Create snapshots with different timestamps
            old = {
                "time": 1000000000,
                "serial": "A",
                "values": {"global/anim": "1.0"},
                "apps": {}
            }
            new = {
                "time": 2000000000,
                "serial": "A",
                "values": {"global/anim": "0.5"},
                "apps": {}
            }
            old_path = base / "snapshots" / "20200101_000000_A_manual.json"
            new_path = base / "snapshots" / "20260101_000000_A_manual.json"
            old_path.write_text(json.dumps(old), encoding="utf-8")
            new_path.write_text(json.dumps(new), encoding="utf-8")
            st = FakeStoreForSnapshot(t)
            adb = FakeAdb()
            adb.serial = "A"
            e = Engine(adb, st)
            snap = e.latest_snapshot()
            self.assertIsNotNone(snap)
            loaded = json.loads(snap.read_text(encoding="utf-8"))
            self.assertEqual(loaded["time"], 2000000000)

    def test_snapshot_operation_does_not_affect_existing_file(self):
        """Taking a snapshot does not modify an existing snapshot file."""
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            (base / "snapshots").mkdir()
            existing = {
                "time": 1000000000,
                "serial": "A",
                "values": {"global/anim": "1.0"},
                "apps": {}
            }
            existing_path = base / "snapshots" / "existing.json"
            existing_path.write_text(json.dumps(existing), encoding="utf-8")
            existing_bytes = existing_path.read_bytes()
            st = FakeStoreForSnapshot(t)
            adb = FakeAdb()
            adb.serial = "A"
            adb.db["global/window_animation_scale"] = "1.0"
            e = Engine(adb, st)
            # Take a new snapshot
            new_path = e.snapshot(label="new")
            self.assertTrue(Path(new_path).exists())
            # The existing file should be unchanged
            self.assertEqual(existing_path.read_bytes(), existing_bytes)
            self.assertEqual(json.loads(existing_path.read_text(encoding="utf-8")), existing)

    def test_snapshot_writes_valid_json(self):
        """A successfully written snapshot file contains valid JSON with expected keys."""
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            (base / "snapshots").mkdir()
            st = FakeStoreForSnapshot(t)
            adb = FakeAdb()
            adb.serial = "A"
            adb.db["global/window_animation_scale"] = "1.0"
            e = Engine(adb, st)
            path = e.snapshot(label="test")
            loaded = json.loads(Path(path).read_text(encoding="utf-8"))
            self.assertIn("time", loaded)
            self.assertIn("serial", loaded)
            self.assertEqual(loaded["serial"], "A")
            self.assertIn("values", loaded)
            self.assertIn("apps", loaded)

    def test_restore_snapshot_with_partial_file_raises(self):
        """restore_snapshot with a partial/corrupt file raises JSONDecodeError (current behavior).

        This is the existing contract: restore_snapshot does not catch JSON errors.
        latest_snapshot, by contrast, does catch them (see that method).
        """
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            (base / "snapshots").mkdir()
            partial = base / "snapshots" / "partial.json"
            partial.write_text('{"time": 123, "serial": "A", "values": {', encoding="utf-8")
            st = FakeStoreForSnapshot(t)
            adb = FakeAdb()
            adb.serial = "A"
            e = Engine(adb, st)
            with self.assertRaises(json.JSONDecodeError):
                e.restore_snapshot(str(partial))
