"""Corruption recovery tests for Store._load and Store construction.

These tests verify that Store handles corrupt, empty, truncated, and missing
persistence files without data loss or false validation.

Do NOT modify M5 History, ADB, diagnostic logic, or the JSON schema.
Do NOT silently improve recovery behavior beyond the approved scope.
"""
import json
import os
import tempfile
import unittest
from pathlib import Path

from core.store import Store


class StoreCorruptionTests(unittest.TestCase):
    """Tests for recovery from malformed, empty, truncated, and missing files.

    After Store.__init__ with a missing/empty/malformed state.json, the in-memory
    state is ``{\"devices\": {}, \"schema\": 2}`` because _migrate_state adds the
    ``devices`` and ``schema`` keys and persists. This is the existing contract.
    """

    def test_missing_state_file_starts_with_empty_devices(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            st = Store(base)
            self.assertEqual(st.state, {"devices": {}, "schema": 2})
            # _migrate_state persists the empty schema when the file was missing, so the file
            # is created during init. The important property is that the in-memory state is
            # clean, not that the file was absent after init.
            self.assertTrue((base / "state.json").exists())

    def test_empty_state_file_starts_with_empty_devices(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            (base / "state.json").write_text("", encoding="utf-8")
            st = Store(base)
            self.assertEqual(st.state, {"devices": {}, "schema": 2})

    def test_malformed_json_state_file_starts_with_empty_devices(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            (base / "state.json").write_text("{not json", encoding="utf-8")
            st = Store(base)
            self.assertEqual(st.state, {"devices": {}, "schema": 2})

    def test_truncated_json_state_file_starts_with_empty_devices(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            (base / "state.json").write_text('{"devices": {"A": {"originals":', encoding="utf-8")
            st = Store(base)
            self.assertEqual(st.state, {"devices": {}, "schema": 2})

    def test_valid_state_file_loads_correctly(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            valid = {"devices": {"A": {"originals": {"anim_window": {"global/x": "1.0"}}}}, "schema": 2}
            (base / "state.json").write_text(json.dumps(valid, indent=2), encoding="utf-8")
            st = Store(base)
            self.assertEqual(st.state["devices"]["A"]["originals"]["anim_window"]["global/x"], "1.0")
            self.assertEqual(st.state["schema"], 2)
            # No rewrite happened — the file should be unchanged
            self.assertEqual(json.loads((base / "state.json").read_text(encoding="utf-8")), valid)

    def test_malformed_state_file_does_not_false_report_as_valid(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            (base / "state.json").write_text("{not json", encoding="utf-8")
            st = Store(base)
            # state has devices and schema (from migration), but NOT the malformed content
            self.assertIn("devices", st.state)
            self.assertIn("schema", st.state)
            self.assertNotIn("originals", st.state)
            self.assertNotIn("apps", st.state)
            self.assertNotIn("legacy_unscoped", st.state)

    def test_malformed_state_file_persists_written_schema(self):
        """A corrupt state.json is replaced with the migrated schema on disk."""
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            (base / "state.json").write_text("{not json", encoding="utf-8")
            st = Store(base)
            # The file is rewritten by _migrate_state's save()
            written = json.loads((base / "state.json").read_text(encoding="utf-8"))
            self.assertEqual(written, {"devices": {}, "schema": 2})

    def test_valid_state_file_not_rewritten_by_migration_when_schema_matches(self):
        """A valid state.json with schema 2 is NOT rewritten by Store init."""
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            original = {"devices": {"A": {"originals": {"anim_window": {"global/x": "1.5"}}}}, "schema": 2}
            state_path = base / "state.json"
            state_path.write_text(json.dumps(original, indent=2), encoding="utf-8")
            original_bytes = state_path.read_bytes()
            st = Store(base)
            # The file should be byte-identical (no rewrite)
            self.assertEqual(state_path.read_bytes(), original_bytes,
                             "Store init must not rewrite a valid state file with matching schema")

    def test_config_json_corruption_recovery(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            (base / "config.json").write_text("{bad}", encoding="utf-8")
            st = Store(base)
            self.assertEqual(st.cfg, {})
            # config.json is NOT rewritten (no migration for config)
            self.assertTrue((base / "config.json").exists())
            self.assertEqual((base / "config.json").read_text(encoding="utf-8"), "{bad}")

    def test_results_json_corruption_recovery(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            (base / "results.json").write_text("[]", encoding="utf-8")
            st = Store(base)
            self.assertEqual(st.get_results(), [])
            # results.json is NOT rewritten (no migration for results)
            self.assertTrue((base / "results.json").exists())
            self.assertEqual((base / "results.json").read_text(encoding="utf-8"), "[]")

    def test_state_with_legacy_schema_migration(self):
        """A state.json with legacy schema (originals/apps at root) is migrated to quarantine."""
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            legacy = {"originals": {"anim_window": {"global/x": "9.9"}}, "apps": {"com.x": "allow"}}
            (base / "state.json").write_text(json.dumps(legacy), encoding="utf-8")
            st = Store(base)
            # Originals/apps should be moved to legacy_unscoped, not devices
            self.assertNotIn("originals", st.state)
            self.assertNotIn("apps", st.state)
            self.assertTrue(st.has_legacy())
            self.assertNotIn("A", st.state.get("devices", {}))
            # The legacy data is preserved in quarantine
            self.assertEqual(st.state["legacy_unscoped"]["originals"]["anim_window"]["global/x"], "9.9")
            self.assertEqual(st.state["legacy_unscoped"]["apps"]["com.x"], "allow")
            # schema is updated
            self.assertEqual(st.state["schema"], 2)

    def test_state_with_legacy_schema_migration_persists(self):
        """After migration, the migrated state is written back to disk."""
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            legacy = {"originals": {"anim_window": {"global/x": "9.9"}}, "apps": {"com.x": "allow"}}
            (base / "state.json").write_text(json.dumps(legacy), encoding="utf-8")
            st = Store(base)
            # Re-read the file to verify migration persisted
            reloaded = json.loads((base / "state.json").read_text(encoding="utf-8"))
            self.assertIn("legacy_unscoped", reloaded)
            self.assertNotIn("originals", reloaded)
            self.assertNotIn("apps", reloaded)
            self.assertEqual(reloaded["schema"], 2)

    def test_rollback_originals_preserved_in_valid_state(self):
        """A valid state.json with rollback originals is loaded intact."""
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            state = {
                "devices": {
                    "A": {
                        "originals": {"anim_window": {"global/x": "1.5"}},
                        "apps": {}
                    }
                },
                "schema": 2
            }
            (base / "state.json").write_text(json.dumps(state, indent=2), encoding="utf-8")
            st = Store(base)
            self.assertEqual(st.device_state("A")["originals"]["anim_window"]["global/x"], "1.5")

    def test_empty_serial_rejected_by_device_state(self):
        """Store.device_state rejects falsy serials per the existing contract."""
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            st = Store(base)
            with self.assertRaises(ValueError):
                st.device_state("")
            with self.assertRaises(ValueError):
                st.device_state(None)

    def test_device_state_creates_nested_structure(self):
        """device_state ensures originals and apps sub-dicts exist."""
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            st = Store(base)
            ds = st.device_state("NEW_DEVICE")
            self.assertIn("originals", ds)
            self.assertIn("apps", ds)
            self.assertEqual(ds["originals"], {})
            self.assertEqual(ds["apps"], {})
            # The in-memory state now has the new device
            self.assertIn("NEW_DEVICE", st.state["devices"])

    def test_migrate_state_idempotent_on_reload(self):
        """Re-loading a migrated state does not double-migrate."""
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            legacy = {"originals": {"anim_window": {"global/x": "9.9"}}, "apps": {"com.x": "allow"}}
            (base / "state.json").write_text(json.dumps(legacy), encoding="utf-8")
            # First load: migration happens
            st1 = Store(base)
            self.assertTrue(st1.has_legacy())
            # Second load: no double migration
            st2 = Store(base)
            self.assertTrue(st2.has_legacy())
            self.assertEqual(st2.state["legacy_unscoped"]["originals"]["anim_window"]["global/x"], "9.9")
            # The file should have schema 2 and legacy_unscoped, not originals/apps
            reloaded = json.loads((base / "state.json").read_text(encoding="utf-8"))
            self.assertIn("legacy_unscoped", reloaded)
            self.assertNotIn("originals", reloaded)
            self.assertNotIn("apps", reloaded)

    def test_set_result_works_after_corrupt_load(self):
        """After loading from a corrupt state, set_result can still write results.json."""
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            (base / "state.json").write_text("{bad}", encoding="utf-8")
            st = Store(base)
            st.set_result("health", {"score": 80})
            results = st.get_results()
            self.assertIn("health", results)
            self.assertEqual(results["health"]["data"]["score"], 80)
