"""Diagnostic history tests: per-device isolation, ordering, comparison, trends and recurring problems."""
import errno
import json
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from core import diagnostic_history as dh
from core.diagnostics import HealthAssessment, HealthStatus
from core.diagnostics_engine import analyze, health_for
from tests.test_diagnostics_engine import DEFAULT_SETTINGS, snapshot


def diagnose(settings=None):
    result = analyze(snapshot(settings=settings))
    return result, health_for(result)


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_sessions_are_stored_per_device_and_never_mixed(self):
        result, health = diagnose()
        path_s = dh.save_session(self.base, result, health, serial="S")
        path_t = dh.save_session(self.base, result, health, serial="T")
        self.assertNotEqual(path_s.parent, path_t.parent)
        only_s = dh.list_sessions(self.base, "S")
        only_t = dh.list_sessions(self.base, "T")
        self.assertEqual(len(only_s), 1)
        self.assertEqual(len(only_t), 1)
        self.assertEqual(only_s[0]["serial"], "S")
        self.assertEqual(only_t[0]["serial"], "T")
        # a session file copied into the wrong folder is ignored on read
        foreign = path_t.read_text(encoding="utf-8")
        (path_s.parent / "session_foreign.json").write_text(foreign, encoding="utf-8")
        self.assertEqual(len(dh.list_sessions(self.base, "S")), 1)

    def test_serial_slug_is_filesystem_safe(self):
        self.assertEqual(dh.serial_slug("192.168.1.5:5555"), "192.168.1.5_5555")
        self.assertNotIn("/", dh.serial_slug("a/b\\c"))

    def test_compare_detects_new_and_resolved_findings(self):
        clean, clean_health = diagnose()
        dh.save_session(self.base, clean, clean_health, serial="S")
        settings = dict(DEFAULT_SETTINGS)
        settings["global/app_standby_enabled"] = "0"
        changed, changed_health = diagnose(settings)
        dh.save_session(self.base, changed, changed_health, serial="S")
        current, previous = dh.latest_and_previous(self.base, "S")
        diff = dh.compare(previous, current)
        self.assertTrue(diff["new"], "the disabled standby setting must appear as a new finding")
        self.assertIn("standby", " ".join(f["finding"].lower() for f in diff["new"]))
        # comparing the other way round reports it as resolved
        back = dh.compare(current, previous)
        self.assertTrue(back["resolved"])

    def test_trends_keep_measured_metric_series(self):
        for _ in range(3):
            result, health = diagnose()
            dh.save_session(self.base, result, health, serial="S")
        sessions = dh.list_sessions(self.base, "S")
        series = dh.trends(sessions)
        self.assertIn("batt_temp", series)
        self.assertEqual(len(series["batt_temp"]["points"]), 3)
        self.assertIn("score", series)

    def test_recurring_flags_problems_seen_three_times(self):
        settings = dict(DEFAULT_SETTINGS)
        settings["global/app_standby_enabled"] = "0"
        for _ in range(3):
            result, health = diagnose(settings)
            dh.save_session(self.base, result, health, serial="S")
        items = dh.recurring(dh.list_sessions(self.base, "S"), min_runs=3)
        self.assertTrue(items)
        self.assertTrue(any("standby" in it["condition"].lower() for it in items))
        self.assertTrue(all(it["runs"] >= 3 for it in items))

    def test_newest_session_is_first_and_readable(self):
        result, health = diagnose()
        dh.save_session(self.base, result, health, serial="S")
        dh.save_session(self.base, result, health, serial="S")
        sessions = dh.list_sessions(self.base, "S")
        self.assertEqual(len(sessions), 2)
        self.assertGreaterEqual(sessions[0]["saved_at"], sessions[1]["saved_at"])
        self.assertTrue(sessions[0]["_path"].endswith(".json"))


class SessionOrderingTests(unittest.TestCase):
    """Stored timestamps, not file names, decide which session is newest."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.folder = self.base / "diagnostics" / "S"

    def tearDown(self):
        self.tmp.cleanup()

    def write_session(self, name, *, saved_at="", result_at="", metrics=None,
                      findings=None, score=80):
        """One synthetic session file; timestamps are omitted when not supplied."""
        self.folder.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema": dh.SCHEMA, "serial": "S", "app_version": "test",
            "health": {"status": "GOOD", "score": score, "coverage": 80, "confidence": 70},
            "metrics": metrics or {},
            "result": {"timestamp": result_at, "findings": findings or {}},
        }
        if saved_at:
            payload["saved_at"] = saved_at
        path = self.folder / name
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def names(self):
        return [Path(s["_path"]).name for s in dh.list_sessions(self.base, "S")]

    def test_a_legacy_filename_cannot_outrank_a_newer_session(self):
        self.write_session("session_legacy.json", saved_at="2025-01-01T00:00:00+00:00")
        self.write_session("session_20260101_120000_000000.json",
                           saved_at="2026-01-01T12:00:00+00:00")
        self.assertEqual(self.names(), ["session_20260101_120000_000000.json",
                                        "session_legacy.json"])
        current, previous = dh.latest_and_previous(self.base, "S")
        self.assertEqual(current["saved_at"], "2026-01-01T12:00:00+00:00")
        self.assertEqual(previous["saved_at"], "2025-01-01T00:00:00+00:00")

    def test_names_that_contradict_their_timestamps_are_ordered_by_time(self):
        self.write_session("session_zzz_notes.json", saved_at="2026-05-01T00:00:00+00:00")
        self.write_session("session_20200101_000000_000000.json",
                           saved_at="2020-01-01T00:00:00+00:00")
        self.assertEqual(self.names(), ["session_zzz_notes.json",
                                        "session_20200101_000000_000000.json"])

    def test_utc_and_offset_timestamps_share_one_timeline(self):
        # 11:30+02:00 is 09:30Z, earlier than 10:00Z even though the text sorts later.
        self.write_session("session_20260101_100000_000000.json",
                           saved_at="2026-01-01T10:00:00+00:00")
        self.write_session("session_20260101_113000_000000.json",
                           saved_at="2026-01-01T11:30:00+02:00")
        self.assertEqual(self.names(), ["session_20260101_100000_000000.json",
                                        "session_20260101_113000_000000.json"])

    def test_a_naive_legacy_timestamp_is_read_as_local_time(self):
        self.write_session("session_naive.json", saved_at="2026-06-01 12:00:00")
        self.write_session("session_20260601_000000_000000.json",
                           saved_at="2026-06-01T00:00:00+00:00")
        # Noon local is later than midnight UTC for every real timezone offset.
        self.assertEqual(self.names(), ["session_naive.json",
                                        "session_20260601_000000_000000.json"])

    def test_missing_timestamps_use_the_file_name_then_sort_last(self):
        self.write_session("session_20260701_080000_000000.json")     # name stamp only
        self.write_session("session_mystery.json")                    # nothing usable
        self.assertEqual(self.names(), ["session_20260701_080000_000000.json",
                                        "session_mystery.json"])

    def test_result_timestamp_is_used_when_saved_at_is_absent(self):
        self.write_session("session_b.json", result_at="2026-02-01T00:00:00+00:00")
        self.write_session("session_a.json", result_at="2026-01-01T00:00:00+00:00")
        self.assertEqual(self.names(), ["session_b.json", "session_a.json"])

    def test_malformed_timestamps_and_names_do_not_break_loading(self):
        self.write_session("session_broken-name.json", saved_at="not a date",
                           result_at="also not a date")
        self.write_session("session_20260101_000000_000000.json",
                           saved_at="2026-01-01T00:00:00+00:00")
        sessions = dh.list_sessions(self.base, "S")
        self.assertEqual(len(sessions), 2, "a bad timestamp must not drop the record")
        self.assertEqual(Path(sessions[0]["_path"]).name,
                         "session_20260101_000000_000000.json")

    def test_trends_are_chronological_whatever_the_input_order(self):
        self.write_session("session_c.json", saved_at="2026-03-01T00:00:00+00:00",
                           metrics={"batt_temp": 30.0})
        self.write_session("session_a.json", saved_at="2026-01-01T00:00:00+00:00",
                           metrics={"batt_temp": 31.0})
        self.write_session("session_b.json", saved_at="2026-02-01T00:00:00+00:00",
                           metrics={"batt_temp": 32.0})
        sessions = dh.list_sessions(self.base, "S")
        for order in (sessions, [sessions[2], sessions[0], sessions[1]]):
            series = dh.trends(order)
            self.assertEqual([p["value"] for p in series["batt_temp"]["points"]],
                             [31.0, 32.0, 30.0], "trend points must ascend in time")

    def test_recurring_uses_the_newest_window_in_chronological_order(self):
        finding = {"ME": [{"category": "ME", "severity": "HIGH",
                           "detected_condition": "RAM high"}]}
        self.write_session("session_new.json", saved_at="2026-03-01T00:00:00+00:00",
                           findings=finding)
        self.write_session("session_mid.json", saved_at="2026-02-01T00:00:00+00:00",
                           findings=finding)
        self.write_session("session_old.json", saved_at="2026-01-01T00:00:00+00:00",
                           findings=finding)
        sessions = dh.list_sessions(self.base, "S")
        shuffled = [sessions[1], sessions[2], sessions[0]]
        items = dh.recurring(shuffled, min_runs=2, window=2)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["runs"], 2, "only the two newest sessions count")
        self.assertEqual(items[0]["last_at"], "2026-03-01T00:00:00+00:00")


class SessionIdentityTests(unittest.TestCase):
    """New sessions carry a UUID; legacy ones get a deterministic, derived identity."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.folder = self.base / "diagnostics" / "S"

    def tearDown(self):
        self.tmp.cleanup()

    def save(self, serial="S"):
        result, health = diagnose()
        return dh.save_session(self.base, result, health, serial=serial)

    def write_legacy(self, name, payload):
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / name
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def legacy(self, saved_at="2026-01-01T00:00:00+00:00", condition="RAM high", severity="HIGH"):
        return {"serial": "S", "saved_at": saved_at,
                "result": {"timestamp": saved_at, "findings": {"ME": [
                    {"category": "ME", "severity": severity,
                     "detected_condition": condition}]}}}

    def test_new_session_gets_a_uuid_hex_id(self):
        path = self.save()
        payload = dh.load_session(path)
        self.assertRegex(payload["id"], r"^[0-9a-f]{32}$")
        uuid.UUID(hex=payload["id"])          # a real UUID, not an arbitrary string
        self.assertEqual(dh.session_id(payload), payload["id"])

    def test_separate_saves_get_different_ids(self):
        first = dh.session_id(dh.load_session(self.save()))
        second = dh.session_id(dh.load_session(self.save()))
        self.assertNotEqual(first, second)

    def test_stored_id_survives_a_reload(self):
        path = self.save()
        stored = dh.load_session(path)["id"]
        listed = dh.list_sessions(self.base, "S")
        self.assertEqual(len(listed), 1)
        self.assertEqual(dh.session_id(listed[0]), stored)
        self.assertEqual(dh.session_id(dh.load_session(path)), stored)

    def test_the_identity_is_not_the_file_name(self):
        path = self.save()
        stored = dh.load_session(path)["id"]
        self.assertNotIn(stored, path.name)
        self.assertNotEqual(dh.session_id(dh.load_session(path)), path.name)

    def test_a_blank_or_non_text_stored_id_falls_back_to_a_derived_one(self):
        for broken in ("", "   ", 7, None, ["x"]):
            session = self.legacy()
            session["id"] = broken
            derived = dh.session_id(session)
            self.assertTrue(derived.startswith(dh.LEGACY_ID_PREFIX), broken)
            self.assertEqual(derived, dh.session_id(session), "derivation must repeat")

    def test_legacy_identity_is_deterministic_and_filename_independent(self):
        path = self.write_legacy("session_20260101_120000_000000.json", self.legacy())
        first = dh.session_id(dh.list_sessions(self.base, "S")[0])
        self.assertTrue(first.startswith(dh.LEGACY_ID_PREFIX))
        self.assertEqual(len(first), len(dh.LEGACY_ID_PREFIX) + 32)
        self.assertEqual(first, dh.session_id(dh.load_session(path)))
        renamed = self.folder / "session_renamed_copy.json"
        path.rename(renamed)
        self.assertEqual(dh.session_id(dh.list_sessions(self.base, "S")[0]), first,
                         "renaming a legacy file must not change its identity")

    def test_a_copy_of_a_legacy_session_keeps_its_identity(self):
        payload = self.legacy()
        self.write_legacy("session_original.json", payload)
        self.write_legacy("session_copy.json", payload)
        sessions = dh.list_sessions(self.base, "S")
        self.assertEqual(len(sessions), 2)
        self.assertEqual(len({dh.session_id(s) for s in sessions}), 1,
                         "identical content is the same session, however often it is copied")

    def test_legacy_records_with_different_content_get_different_ids(self):
        self.write_legacy("session_a.json", self.legacy())
        self.write_legacy("session_b.json", self.legacy(saved_at="2026-02-01T00:00:00+00:00"))
        # same recorded instant, different finding: still two distinct sessions
        self.write_legacy("session_c.json", self.legacy(condition="Storage nearly full"))
        ids = [dh.session_id(s) for s in dh.list_sessions(self.base, "S")]
        self.assertEqual(len(ids), 3)
        self.assertEqual(len(set(ids)), 3, "avoidable collisions must not happen")

    def test_the_identity_is_folder_independent(self):
        payload = self.legacy()
        self.write_legacy("session_one.json", payload)
        other = self.base / "diagnostics" / "T"
        other.mkdir(parents=True)
        (other / "session_one.json").write_text(json.dumps(payload), encoding="utf-8")
        self.assertEqual(dh.session_id(dh.load_session(self.folder / "session_one.json")),
                         dh.session_id(dh.load_session(other / "session_one.json")))

    def test_the_accessors_never_mutate_the_session(self):
        session = dict(self.legacy())
        session["_path"] = str(self.folder / "session_x.json")
        before = json.dumps(session, sort_keys=True)
        dh.session_id(session)
        dh.session_run_at(session)
        dh.session_saved_at(session)
        self.assertEqual(json.dumps(session, sort_keys=True), before)

    def test_reading_legacy_files_leaves_their_bytes_untouched(self):
        self.write_legacy("session_a.json", self.legacy())
        self.write_legacy("session_20260101_120000_000000.json",
                          self.legacy(saved_at="2026-01-05T00:00:00+00:00"))
        before = {p.name: p.read_bytes() for p in sorted(self.folder.iterdir())}
        sessions = dh.list_sessions(self.base, "S")
        for session in sessions:
            dh.session_id(session)
        dh.trends(sessions)
        dh.recurring(sessions, min_runs=1)
        dh.latest_and_previous(self.base, "S")
        after = {p.name: p.read_bytes() for p in sorted(self.folder.iterdir())}
        self.assertEqual(after, before, "reading history must never rewrite it")


class SessionTimestampAccessorTests(unittest.TestCase):
    """``session_run_at`` and ``session_saved_at``, on their own and on real saves."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.folder = self.base / "diagnostics" / "S"

    def tearDown(self):
        self.tmp.cleanup()

    def test_new_session_writes_local_and_utc_stamps_for_one_instant(self):
        result, health = diagnose()
        path = dh.save_session(self.base, result, health, serial="S")
        payload = dh.load_session(path)
        local = datetime.fromisoformat(payload["saved_at"])
        utc = datetime.fromisoformat(payload["saved_at_utc"])
        self.assertIsNotNone(local.tzinfo, "saved_at keeps its local offset")
        self.assertEqual(utc.utcoffset(), timedelta(0), "saved_at_utc is UTC")
        self.assertEqual(local, utc, "both stamps describe the same instant")
        self.assertEqual(local.astimezone(timezone.utc), utc)

    def test_the_file_name_matches_the_saved_instant(self):
        result, health = diagnose()
        path = dh.save_session(self.base, result, health, serial="S")
        local = datetime.fromisoformat(dh.load_session(path)["saved_at"])
        self.assertEqual(path.name, f"session_{local.strftime('%Y%m%d_%H%M%S_%f')}.json")

    def test_run_time_and_save_time_are_read_from_different_fields(self):
        session = {"saved_at": "2026-01-02T00:00:00+00:00",
                   "saved_at_utc": "2026-01-02T00:00:00+00:00",
                   "result": {"timestamp": "2026-01-01T00:00:00+00:00"}}
        self.assertEqual(dh.session_run_at(session), datetime(2026, 1, 1, tzinfo=timezone.utc))
        self.assertEqual(dh.session_saved_at(session), datetime(2026, 1, 2, tzinfo=timezone.utc))

    def test_a_real_save_keeps_run_and_save_times_apart(self):
        result, health = diagnose()
        payload = dh.load_session(dh.save_session(self.base, result, health, serial="S"))
        run, saved = dh.session_run_at(payload), dh.session_saved_at(payload)
        self.assertEqual(run, result.timestamp)
        self.assertIsNotNone(saved)
        self.assertGreaterEqual(saved, run, "a session cannot be saved before its run")

    def test_run_time_is_normalized_to_utc(self):
        session = {"result": {"timestamp": "2026-01-01T11:30:00+02:00"}}
        run = dh.session_run_at(session)
        self.assertEqual(run, datetime(2026, 1, 1, 9, 30, tzinfo=timezone.utc))
        self.assertEqual(run.utcoffset(), timedelta(0))

    def test_run_time_is_none_when_missing_or_malformed(self):
        for session in ({}, {"result": {}}, {"result": "nope"}, {"result": None},
                        {"result": {"timestamp": "not a date"}},
                        {"result": {"timestamp": 42}}, None, "not a session"):
            with self.subTest(session=session):
                self.assertIsNone(dh.session_run_at(session))

    def test_saved_time_prefers_the_utc_stamp_then_the_local_one(self):
        both = {"saved_at_utc": "2026-01-04T00:00:00+00:00",
                "saved_at": "2026-01-05T00:00:00+00:00"}
        self.assertEqual(dh.session_saved_at(both), datetime(2026, 1, 4, tzinfo=timezone.utc))
        only_local = {"saved_at": "2026-01-05T00:00:00+00:00"}
        self.assertEqual(dh.session_saved_at(only_local),
                         datetime(2026, 1, 5, tzinfo=timezone.utc))

    def test_a_broken_utc_stamp_falls_back_to_saved_at(self):
        session = {"saved_at": "2026-01-05T00:00:00+00:00", "saved_at_utc": "not a date"}
        self.assertEqual(dh.session_saved_at(session), datetime(2026, 1, 5, tzinfo=timezone.utc))

    def test_saved_time_falls_back_to_the_run_time_for_legacy_records(self):
        session = {"result": {"timestamp": "2026-03-01T07:00:00+00:00"}}
        self.assertEqual(dh.session_saved_at(session),
                         datetime(2026, 3, 1, 7, tzinfo=timezone.utc))

    def test_saved_time_falls_back_to_the_validated_file_name(self):
        session = {"result": {"findings": {}},
                   "_path": str(self.folder / "session_20260701_080000_000000.json")}
        expected = datetime(2026, 7, 1, 8, 0, 0).astimezone(timezone.utc)
        self.assertEqual(dh.session_saved_at(session), expected)
        self.assertEqual(dh.session_saved_at(session, path=session["_path"]), expected)
        # an unparseable file name is not a timestamp
        session["_path"] = str(self.folder / "session_notes.json")
        self.assertIsNone(dh.session_saved_at(session))

    def test_saved_time_is_none_without_any_usable_value(self):
        for session in ({}, {"saved_at": "", "saved_at_utc": None}, None, [1, 2]):
            with self.subTest(session=session):
                self.assertIsNone(dh.session_saved_at(session))

    def test_a_naive_legacy_stamp_is_read_as_local_time(self):
        session = {"saved_at": "2026-06-01 12:00:00"}
        expected = datetime(2026, 6, 1, 12, 0, 0).astimezone(timezone.utc)
        self.assertEqual(dh.session_saved_at(session), expected)
        self.assertIsNotNone(dh.session_saved_at(session).tzinfo)

    def test_a_legacy_record_with_a_single_known_instant_agrees_with_the_order_key(self):
        session = {"saved_at": "2026-02-03T04:05:06+00:00", "result": {"timestamp": ""}}
        self.assertEqual(dh.session_saved_at(session), dh._session_time(session))


class OrderingParityTests(unittest.TestCase):
    """Adding ``id``/``saved_at_utc`` must not change Stage 1 chronological ordering."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.legacy_base = self.base / "legacy"
        self.new_base = self.base / "new"

    def tearDown(self):
        self.tmp.cleanup()

    def payload(self, saved_at, metrics=None, with_new_keys=False):
        payload = {"schema": dh.SCHEMA, "serial": "S", "saved_at": saved_at,
                   "metrics": metrics or {},
                   "health": {"status": "GOOD", "score": 80, "coverage": 80},
                   "result": {"timestamp": saved_at, "findings": {}}}
        if with_new_keys:
            payload["id"] = uuid.uuid4().hex
            payload["saved_at_utc"] = datetime.fromisoformat(saved_at).astimezone(
                timezone.utc).isoformat()
        return payload

    def write(self, base, name, payload):
        folder = base / "diagnostics" / "S"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(json.dumps(payload), encoding="utf-8")

    def build(self):
        records = [
            ("session_20260301_000000_000000.json", "2026-03-01T00:00:00+00:00", 30.0),
            ("session_a.json", "2026-01-01T00:00:00+00:00", 31.0),
            ("session_20260101_130000_000000.json", "2026-02-01T11:00:00+00:00", 32.0),
            ("session_b.json", "2026-02-01T13:00:00+02:00", 33.0),   # 11:00Z: a tie break
        ]
        for name, saved_at, value in records:
            self.write(self.legacy_base, name, self.payload(saved_at, {"batt_temp": value}))
            self.write(self.new_base, name,
                       self.payload(saved_at, {"batt_temp": value}, with_new_keys=True))

    def names(self, base):
        return [Path(s["_path"]).name for s in dh.list_sessions(base, "S")]

    def test_ordering_is_identical_with_and_without_the_new_keys(self):
        self.build()
        before = self.names(self.legacy_base)
        after = self.names(self.new_base)
        self.assertEqual(after, before)
        self.assertEqual(len(before), 4)

    def test_trends_and_recurrence_are_identical_with_and_without_the_new_keys(self):
        self.build()
        legacy = dh.list_sessions(self.legacy_base, "S")
        new = dh.list_sessions(self.new_base, "S")
        self.assertEqual([p["value"] for p in dh.trends(legacy)["batt_temp"]["points"]],
                         [p["value"] for p in dh.trends(new)["batt_temp"]["points"]])
        self.assertEqual([p["at"] for p in dh.trends(legacy)["score"]["points"]],
                         [p["at"] for p in dh.trends(new)["score"]["points"]])
        self.assertEqual(dh.recurring(legacy, min_runs=1, window=2),
                         dh.recurring(new, min_runs=1, window=2))

    def test_a_utc_stamp_that_contradicts_saved_at_does_not_reorder_records(self):
        self.write(self.legacy_base, "session_x.json",
                   self.payload("2026-01-01T00:00:00+00:00"))
        self.write(self.legacy_base, "session_y.json",
                   self.payload("2026-02-01T00:00:00+00:00"))
        contradicting = self.payload("2026-01-01T00:00:00+00:00", with_new_keys=True)
        contradicting["saved_at_utc"] = "2030-01-01T00:00:00+00:00"
        self.write(self.new_base, "session_x.json", contradicting)
        self.write(self.new_base, "session_y.json",
                   self.payload("2026-02-01T00:00:00+00:00", with_new_keys=True))
        self.assertEqual(self.names(self.legacy_base), self.names(self.new_base))

    def test_a_record_with_only_saved_at_utc_is_still_ordered(self):
        folder = self.new_base / "diagnostics" / "S"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "session_only_utc.json").write_text(json.dumps({
            "serial": "S", "saved_at_utc": "2026-09-01T00:00:00+00:00", "id": "a" * 32,
            "result": {"timestamp": ""}, "metrics": {}, "health": {}}), encoding="utf-8")
        (folder / "session_z.json").write_text(json.dumps({
            "serial": "S", "saved_at": "2026-01-01T00:00:00+00:00",
            "result": {"timestamp": ""}}), encoding="utf-8")
        self.assertEqual(self.names(self.new_base), ["session_only_utc.json", "session_z.json"])

    def test_unorderable_records_still_sort_last_and_deterministically(self):
        folder = self.new_base / "diagnostics" / "S"
        folder.mkdir(parents=True, exist_ok=True)
        for name in ("session_mystery.json", "session_notes.json"):
            (folder / name).write_text(json.dumps({"serial": "S", "id": name,
                                                   "result": {"findings": {}}}),
                                       encoding="utf-8")
        (folder / "session_dated.json").write_text(json.dumps(
            {"serial": "S", "saved_at": "2026-01-01T00:00:00+00:00",
             "saved_at_utc": "2026-01-01T00:00:00+00:00",
             "result": {"timestamp": ""}}), encoding="utf-8")
        self.assertEqual(self.names(self.new_base),
                         ["session_dated.json", "session_notes.json", "session_mystery.json"])


class AtomicWriteTests(unittest.TestCase):
    """A save either produces one complete session file or leaves the folder unchanged."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.folder = self.base / "diagnostics" / "S"

    def tearDown(self):
        self.tmp.cleanup()

    def files(self):
        return sorted(p.name for p in self.folder.iterdir()) if self.folder.exists() else []

    def test_a_successful_save_writes_valid_json_and_leaves_no_temporary_file(self):
        result, health = diagnose()
        path = dh.save_session(self.base, result, health, serial="S")
        self.assertEqual(dh.load_session(path)["serial"], "S")
        self.assertEqual(self.files(), [path.name])
        self.assertEqual([p for p in self.files() if p.endswith(".tmp")], [])

    def test_a_payload_that_cannot_be_serialized_writes_nothing(self):
        class BrokenResult:
            device_serial = "S"
            metrics = {}

            def to_dict(self):
                return {"timestamp": "2026-01-01T00:00:00+00:00", "blob": object()}

        health = HealthAssessment(status=HealthStatus.UNKNOWN)
        self.folder.mkdir(parents=True, exist_ok=True)
        with self.assertRaises(TypeError):
            dh.save_session(self.base, BrokenResult(), health, serial="S")
        self.assertEqual(self.files(), [], "no partial session and no orphaned temp file")
        self.assertEqual(dh.list_sessions(self.base, "S"), [])

    def test_a_failed_write_removes_its_temporary_file(self):
        result, health = diagnose()
        self.folder.mkdir(parents=True, exist_ok=True)
        with mock.patch.object(dh.os, "fsync", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                dh.save_session(self.base, result, health, serial="S")
        self.assertEqual(self.files(), [])
        self.assertEqual(dh.list_sessions(self.base, "S"), [])

    def test_temporary_files_are_never_listed_as_sessions(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / ".session-partial.json.tmp").write_text("{", encoding="utf-8")
        result, health = diagnose()
        path = dh.save_session(self.base, result, health, serial="S")
        listed = dh.list_sessions(self.base, "S")
        self.assertEqual(len(listed), 1)
        self.assertEqual(Path(listed[0]["_path"]).name, path.name)
        self.assertEqual(len(dh.list_session_paths(self.base, "S")), 1)


class CollisionSafetyTests(unittest.TestCase):
    """An existing session file can never be silently replaced by a later save."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.folder = self.base / "diagnostics" / "S"
        self.fixed = datetime(2026, 5, 4, 3, 2, 1, 123456, tzinfo=timezone.utc).astimezone()

    def tearDown(self):
        self.tmp.cleanup()

    def stamp(self, attempt=0):
        return (self.fixed + timedelta(microseconds=attempt)).strftime("%Y%m%d_%H%M%S_%f")

    def save_at_fixed_instant(self):
        result, health = diagnose()
        with mock.patch.object(dh, "_now", return_value=self.fixed):
            return dh.save_session(self.base, result, health, serial="S")

    def test_an_existing_session_is_never_overwritten(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        existing = self.folder / f"session_{self.stamp()}.json"
        sentinel = '{"serial": "S", "saved_at": "2000-01-01T00:00:00+00:00"}'
        existing.write_text(sentinel, encoding="utf-8")
        path = self.save_at_fixed_instant()
        self.assertNotEqual(path.name, existing.name)
        self.assertEqual(existing.read_text(encoding="utf-8"), sentinel)
        self.assertEqual(len(list(self.folder.glob("session_*.json"))), 2)
        self.assertEqual(path.name, f"session_{self.stamp(1)}.json", "bounded retry suffix")

    def test_two_saves_at_the_same_instant_both_survive(self):
        result, health = diagnose()
        with mock.patch.object(dh, "_now", return_value=self.fixed):
            first = dh.save_session(self.base, result, health, serial="S")
            second = dh.save_session(self.base, result, health, serial="S")
        self.assertNotEqual(first.name, second.name)
        ids = {dh.load_session(first)["id"], dh.load_session(second)["id"]}
        self.assertEqual(len(ids), 2, "each save keeps its own identity")
        self.assertEqual(len(dh.list_sessions(self.base, "S")), 2)

    def test_collision_retries_are_bounded_and_reported(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        for attempt in range(dh._WRITE_ATTEMPTS):
            (self.folder / f"session_{self.stamp(attempt)}.json").write_text(
                '{}', encoding="utf-8")
        result, health = diagnose()
        with mock.patch.object(dh, "_now", return_value=self.fixed):
            with self.assertRaises(FileExistsError) as caught:
                dh.save_session(self.base, result, health, serial="S")
        self.assertIn("unique session file", str(caught.exception))
        self.assertEqual(len(list(self.folder.glob("session_*.json"))), dh._WRITE_ATTEMPTS)
        self.assertEqual(list(self.folder.glob("*.tmp")), [], "no temp file left behind")


class RetentionOrderTests(unittest.TestCase):
    """Retention follows the real age of a session, never the file name."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.folder = self.base / "diagnostics" / "S"
        self.folder.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, saved_at, serial="S"):
        payload = {"schema": dh.SCHEMA, "serial": serial, "saved_at": saved_at,
                   "health": {"status": "GOOD", "score": 80}, "metrics": {},
                   "result": {"timestamp": saved_at, "findings": {}}}
        path = self.folder / name
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def fill(self, count):
        """``count`` sessions whose file names and stored times both ascend."""
        names = []
        for index in range(count):
            day = datetime(2026, 1, 2, tzinfo=timezone.utc) + timedelta(days=index)
            name = f"session_{day.strftime('%Y%m%d_%H%M%S_000000')}.json"
            self.write(name, day.isoformat())
            names.append(name)
        return names

    def save_now(self):
        result, health = diagnose()
        return dh.save_session(self.base, result, health, serial="S")

    def session_files(self):
        return sorted(p.name for p in self.folder.glob("session_*.json"))

    def test_retention_keeps_the_session_that_is_shown_as_newest(self):
        oldest = self.fill(dh.MAX_SESSIONS)[0]
        # A copied record: alphabetically the first name, newest content.
        copied = self.write("session_20200101_000000_000000.json",
                            "2027-01-01T00:00:00+00:00")
        self.save_now()
        self.assertTrue(copied.exists(), "the session ordered newest must never be pruned")
        self.assertFalse((self.folder / oldest).exists(), "the oldest session is the one removed")
        self.assertEqual(len(self.session_files()), dh.MAX_SESSIONS)
        self.assertEqual(len(dh.list_sessions(self.base, "S", limit=500)), dh.MAX_SESSIONS)
        self.assertEqual(Path(dh.list_sessions(self.base, "S")[0]["_path"]).name, copied.name)

    def test_retention_never_deletes_an_unreadable_file(self):
        self.fill(dh.MAX_SESSIONS)
        broken = self.folder / "session_zzz_broken.json"
        broken.write_text("{not json", encoding="utf-8")
        self.save_now()
        self.assertTrue(broken.exists(), "a file that cannot be read is never guessed at")
        self.assertEqual(len(dh.list_sessions(self.base, "S", limit=500)), dh.MAX_SESSIONS)

    def test_retention_never_deletes_another_devices_file(self):
        self.fill(dh.MAX_SESSIONS)
        foreign = self.write("session_foreign.json", "2026-02-01T00:00:00+00:00", serial="T")
        self.save_now()
        self.assertTrue(foreign.exists(), "another device's record is not this folder's to delete")
        self.assertEqual(len(dh.list_sessions(self.base, "S", limit=500)), dh.MAX_SESSIONS)

    def test_retention_keeps_the_session_it_just_saved(self):
        self.fill(dh.MAX_SESSIONS)
        path = self.save_now()
        self.assertTrue(path.exists())
        self.assertEqual(Path(dh.list_sessions(self.base, "S")[0]["_path"]).name, path.name)

    def test_a_folder_within_the_limit_is_not_re_read(self):
        self.fill(dh.MAX_SESSIONS - 1)
        before = set(self.session_files())
        with mock.patch.object(dh, "_read_quietly",
                               side_effect=AssertionError("history must not be re-read")):
            self.save_now()
        self.assertTrue(before <= set(self.session_files()), "nothing below the limit is pruned")


class FallbackPublishTests(unittest.TestCase):
    """Publication on a volume that cannot hard-link a file."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.folder = self.base / "diagnostics" / "S"
        self.folder.mkdir(parents=True)
        self.fixed = datetime(2026, 5, 4, 3, 2, 1, 123456, tzinfo=timezone.utc).astimezone()

    def tearDown(self):
        self.tmp.cleanup()

    def stamp(self, attempt=0):
        return (self.fixed + timedelta(microseconds=attempt)).strftime("%Y%m%d_%H%M%S_%f")

    def no_hard_links(self):
        return mock.patch.object(dh.os, "link",
                                 side_effect=OSError(errno.EPERM, "no hard links here"))

    def save(self):
        result, health = diagnose()
        with self.no_hard_links(), mock.patch.object(dh, "_now", return_value=self.fixed):
            return dh.save_session(self.base, result, health, serial="S")

    def names(self):
        return sorted(p.name for p in self.folder.iterdir())

    def test_the_fallback_publishes_one_complete_session(self):
        path = self.save()
        self.assertEqual(dh.load_session(path)["serial"], "S")
        self.assertEqual(self.names(), [path.name], "no lock and no temporary file left behind")
        self.assertEqual(len(dh.list_session_paths(self.base, "S")), 1)

    def test_an_interrupted_fallback_never_exposes_a_session_name(self):
        seen = {}

        def kill(src, dst):
            seen["names"] = sorted(p.name for p in self.folder.iterdir())
            raise KeyboardInterrupt("power loss")

        with self.no_hard_links(), mock.patch.object(dh.os, "replace", side_effect=kill):
            with self.assertRaises(KeyboardInterrupt):
                self.save()
        session_names = [n for n in seen["names"] if dh._NAME_STAMP.match(n)]
        self.assertEqual(session_names, [],
                         "an incomplete payload must never carry a session name")
        # mid-publish only the lock and the temporary payload exist; neither is a session file
        self.assertTrue(all(n.endswith(".lock") or n.endswith(".json.tmp")
                            for n in seen["names"]), seen["names"])
        self.assertEqual([p for p in self.folder.glob("session_*.json")], [])
        self.assertEqual(dh.list_session_paths(self.base, "S"), [])

    def test_the_fallback_never_overwrites_an_existing_session(self):
        existing = self.folder / f"session_{self.stamp()}.json"
        sentinel = '{"serial": "S", "saved_at": "2000-01-01T00:00:00+00:00"}'
        existing.write_text(sentinel, encoding="utf-8")
        path = self.save()
        self.assertEqual(existing.read_text(encoding="utf-8"), sentinel)
        self.assertEqual(path.name, f"session_{self.stamp(1)}.json")

    def test_a_failed_fallback_rename_does_not_delete_the_target(self):
        foreign = b'{"serial": "S", "owner": "someone else"}'

        def write_then_fail(src, dst):
            Path(dst).write_bytes(foreign)
            raise OSError(errno.EIO, "rename failed")

        with self.no_hard_links(), mock.patch.object(dh.os, "replace",
                                                     side_effect=write_then_fail):
            with self.assertRaises(OSError):
                self.save()
        target = self.folder / f"session_{self.stamp()}.json"
        self.assertEqual(target.read_bytes(), foreign,
                         "a file this save did not create must not be removed")
        self.assertEqual([p for p in self.folder.iterdir() if p.name.endswith(".lock")], [])
        self.assertEqual([p for p in self.folder.glob("*.tmp")], [])


class SessionReportingTests(unittest.TestCase):
    """A caller can tell how much of the stored history is not being shown."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.folder = self.base / "diagnostics" / "S"
        self.folder.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, saved_at, serial="S"):
        (self.folder / name).write_text(json.dumps(
            {"schema": dh.SCHEMA, "serial": serial, "saved_at": saved_at,
             "result": {"timestamp": saved_at, "findings": {}}}), encoding="utf-8")

    def test_stats_count_readable_unreadable_and_foreign_records(self):
        self.write("session_a.json", "2026-01-01T00:00:00+00:00")
        self.write("session_b.json", "2026-02-01T00:00:00+00:00", serial="T")
        (self.folder / "session_broken.json").write_text("{not json", encoding="utf-8")
        stats = {}
        sessions = dh.list_sessions(self.base, "S", stats=stats)
        self.assertEqual(len(sessions), 1)
        self.assertEqual(stats, {"total": 3, "readable": 1, "unreadable": 1, "foreign": 1})

    def test_another_devices_record_is_not_mixed_into_unknown_history(self):
        unknown = self.base / "diagnostics" / dh.serial_slug(None)
        unknown.mkdir(parents=True, exist_ok=True)
        (unknown / "session_a.json").write_text(json.dumps(
            {"serial": "", "saved_at": "2026-01-01T00:00:00+00:00",
             "result": {"timestamp": "2026-01-01T00:00:00+00:00", "findings": {}}}),
            encoding="utf-8")
        (unknown / "session_b.json").write_text(json.dumps(
            {"serial": "T", "saved_at": "2026-02-01T00:00:00+00:00",
             "result": {"timestamp": "2026-02-01T00:00:00+00:00", "findings": {}}}),
            encoding="utf-8")
        stats = {}
        sessions = dh.list_sessions(self.base, None, stats=stats)
        self.assertEqual([s["serial"] for s in sessions], [""],
                         "a device that reported no serial must not inherit another's record")
        self.assertEqual(stats["foreign"], 1)

    def test_stats_cover_records_beyond_the_display_limit(self):
        for index in range(5):
            self.write(f"session_a{index}.json", f"2026-01-0{index + 1}T00:00:00+00:00")
        for index in range(3):
            (self.folder / f"session_b{index}.json").write_text("{", encoding="utf-8")
        stats = {}
        sessions = dh.list_sessions(self.base, "S", limit=2, stats=stats)
        self.assertEqual(len(sessions), 2)
        self.assertEqual(stats["readable"], 5)
        self.assertEqual(stats["unreadable"], 3, "skipped records past the limit are counted too")


if __name__ == "__main__":
    unittest.main()
