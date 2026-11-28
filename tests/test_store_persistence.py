"""Persistence atomicity and durability tests for Store._dump.

These tests use real temporary directories and inspect actual filesystem state.
Mocks are used only to inject specific failure points (write error, fsync error,
replace error) at the exact locations _dump touches.

Do NOT modify M5 History, ADB, diagnostic logic, or the JSON schema.
"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.store import Store


def _make_dest(path: Path, data):
    """Write *data* as JSON to *path* so we have a known-good baseline."""
    path.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


class StoreDumpAtomicityTests(unittest.TestCase):
    """Tests for the atomicity and failure semantics of ``Store._dump``.

    Each test creates a known-good destination file, then injects a failure at a
    specific point in ``_dump`` and verifies that the destination is left intact
    and that any temporary artifacts are cleaned up where that is safe.
    """

    def test_successful_write_produces_valid_json(self):
        with tempfile.TemporaryDirectory() as t:
            dest = Path(t) / "state.json"
            data = {"devices": {"A": {"originals": {"anim_window": {"global/anim": "1.5"}}}}}
            Store._dump(dest, data)
            self.assertEqual(_read_json(dest), data)
            self.assertTrue(dest.exists())

    def test_successful_write_leaves_no_tmp(self):
        with tempfile.TemporaryDirectory() as t:
            dest = Path(t) / "state.json"
            Store._dump(dest, {"x": 1})
            tmp = dest.with_suffix(dest.suffix + ".tmp")
            self.assertFalse(tmp.exists(), "orphaned tmp would be harmless but is not expected")

    def test_successful_write_updates_the_destination(self):
        with tempfile.TemporaryDirectory() as t:
            dest = Path(t) / "state.json"
            _make_dest(dest, {"devices": {}})
            Store._dump(dest, {"devices": {"A": {}}})
            self.assertEqual(_read_json(dest), {"devices": {"A": {}}})

    def test_existing_dest_intact_and_tmp_cleaned_when_write_fails(self):
        """os.write raises after os.open succeeded: destination untouched, tmp unlinked."""
        with tempfile.TemporaryDirectory() as t:
            dest = Path(t) / "state.json"
            baseline = {"devices": {"A": {"originals": {"anim_window": {"global/x": "1.0"}}}}}
            _make_dest(dest, baseline)
            with mock.patch("core.store.os.write", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    Store._dump(dest, {"devices": {"B": {}}})
            self.assertEqual(_read_json(dest), baseline)
            self.assertFalse(dest.with_suffix(dest.suffix + ".tmp").exists(),
                             "tmp must be cleaned when write fails after open")

    def test_existing_dest_intact_and_tmp_cleaned_when_fsync_fails(self):
        """os.fsync raises after os.write succeeded: destination untouched, tmp unlinked."""
        with tempfile.TemporaryDirectory() as t:
            dest = Path(t) / "state.json"
            baseline = {"devices": {"A": {"originals": {"anim_window": {"global/x": "1.0"}}}}}
            _make_dest(dest, baseline)
            with mock.patch("core.store.os.fsync", side_effect=OSError("fsync failed")):
                with self.assertRaises(OSError):
                    Store._dump(dest, {"devices": {"B": {}}})
            self.assertEqual(_read_json(dest), baseline)
            self.assertFalse(dest.with_suffix(dest.suffix + ".tmp").exists(),
                             "tmp must be cleaned when fsync fails after write")

    def test_existing_dest_intact_and_tmp_cleaned_when_replace_fails(self):
        """os.replace (used by Path.replace) raises after close: destination untouched, tmp unlinked."""
        with tempfile.TemporaryDirectory() as t:
            dest = Path(t) / "state.json"
            baseline = {"devices": {"A": {"originals": {"anim_window": {"global/x": "1.0"}}}}}
            _make_dest(dest, baseline)
            with mock.patch("core.store.os.replace", side_effect=OSError("rename failed")):
                with self.assertRaises(OSError):
                    Store._dump(dest, {"devices": {"B": {}}})
            self.assertEqual(_read_json(dest), baseline)
            self.assertFalse(dest.with_suffix(dest.suffix + ".tmp").exists(),
                             "tmp must be cleaned when replace itself fails")

    def test_existing_dest_intact_when_open_fails(self):
        """os.open raises before any tmp is created: destination untouched, nothing to clean."""
        with tempfile.TemporaryDirectory() as t:
            dest = Path(t) / "state.json"
            baseline = {"devices": {"A": {"originals": {}}}}
            _make_dest(dest, baseline)
            with mock.patch("core.store.os.open", side_effect=OSError("open failed")):
                with self.assertRaises(OSError):
                    Store._dump(dest, {"devices": {"B": {}}})
            self.assertEqual(_read_json(dest), baseline)
            self.assertFalse(dest.with_suffix(dest.suffix + ".tmp").exists(),
                             "no tmp should exist when open itself fails")


class StoreDumpDurabilityTests(unittest.TestCase):
    """Light durability checks that do not require a crash simulator."""

    def test_after_dump_the_destination_is_readable_as_json(self):
        with tempfile.TemporaryDirectory() as t:
            dest = Path(t) / "config.json"
            Store._dump(dest, {"adb_path": r"C:\\platform-tools\\adb.exe", "theme": "dark"})
            self.assertEqual(_read_json(dest)["adb_path"], r"C:\\platform-tools\\adb.exe")

    def test_after_dump_the_tmp_is_gone(self):
        with tempfile.TemporaryDirectory() as t:
            dest = Path(t) / "results.json"
            Store._dump(dest, {"last": {"time": "2026-11-28 10:00:00", "data": "ok"}})
            tmp = dest.with_suffix(dest.suffix + ".tmp")
            self.assertFalse(tmp.exists())

    def test_dump_is_idempotent(self):
        with tempfile.TemporaryDirectory() as t:
            dest = Path(t) / "state.json"
            data = {"devices": {"A": {"originals": {"t1": {"k": "v"}}}}}
            Store._dump(dest, data)
            first = dest.stat().st_mtime
            Store._dump(dest, data)
            second = dest.stat().st_mtime
            self.assertEqual(_read_json(dest), data)
            self.assertGreaterEqual(second, first)
