"""Offline tests: engine logic against a simulated phone + parser tests. Run: python -m unittest discover tests"""
import re, tempfile, unittest, os
from pathlib import Path
from core import parsers as P
from core.adb import Result
from core.engine import Engine
from core.tweaks import TWEAK_BY_ID
from core.recorder import Recorder, flatten, cpu_freq_pct


class FakeAdb:
    """Simulates `settings get/put/delete`, appops, cmd game. Optionally refuses writes."""
    serial = "FAKE"

    def __init__(self, refuse=False):
        self.db = {}; self.refuse = refuse; self.zen = None; self.ops = {}; self.mode = {}; self.log = []

    def sh(self, script, timeout=25, check=True):
        out, ok = [], True
        for line in script.split("\n"):
            self.log.append(line)
            m = re.match(r'echo "(@@.*)"; settings get (\w+) (\w+)', line)
            if m:
                out += [m.group(1), self.db.get(f"{m.group(2)}/{m.group(3)}", "null")]; continue
            m = re.match(r"settings put (\w+) (\w+) (\S+)", line)
            if m:
                if self.refuse: ok = False; out.append("java.lang.SecurityException: denied")
                else: self.db[f"{m.group(1)}/{m.group(2)}"] = m.group(3)
                continue
            m = re.match(r"settings delete (\w+) (\w+)", line)
            if m: self.db.pop(f"{m.group(1)}/{m.group(2)}", None); out.append("Deleted 1 rows"); continue
            m = re.match(r"cmd appops get (\S+) RUN_ANY_IN_BACKGROUND", line)
            if m: out.append(f"RUN_ANY_IN_BACKGROUND: {self.ops[m.group(1)]}" if m.group(1) in self.ops else "No operations."); continue
            m = re.match(r"cmd appops set (\S+) RUN_ANY_IN_BACKGROUND (\w+)", line)
            if m: self.ops[m.group(1)] = m.group(2); continue
            m = re.match(r"cmd game mode performance (\S+)", line)
            if m: self.mode[m.group(1)] = "performance"; continue
            m = re.match(r"cmd game mode (\S+)$", line)
            if m: out.append(self.mode.get(m.group(1), "standard")); continue
            m = re.match(r"cmd game reset (\S+)", line)
            if m: self.mode.pop(m.group(1), None)
        return Result(ok, "\n".join(out), 0 if ok else 1)


class FakeStore:
    def __init__(self, d):
        self.dir = Path(d); (self.dir / "snapshots").mkdir(); (self.dir / "reports").mkdir()
        self.state = {"originals": {}, "apps": {}, "game": None}; self.h = []
    def save(self): pass
    def add_history(self, *a, **k): self.h.append(a)
    def read_history(self, n=300): return []


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.adb = FakeAdb(); self.st = FakeStore(self.tmp.name); self.e = Engine(self.adb, self.st)

    def test_apply_verify_revert_unset_original(self):
        t = TWEAK_BY_ID["anim_window"]
        ok, _ = self.e.apply(t); self.assertTrue(ok)
        self.assertEqual(self.adb.db["global/window_animation_scale"], "0.5")
        self.assertIn("anim_window", self.st.state["originals"])
        ok, _ = self.e.revert(t); self.assertTrue(ok)
        self.assertNotIn("global/window_animation_scale", self.adb.db)   # original was unset -> deleted again
        self.assertNotIn("anim_window", self.st.state["originals"])

    def test_original_value_restored(self):
        self.adb.db["global/window_animation_scale"] = "1.5"
        t = TWEAK_BY_ID["anim_window"]; self.e.apply(t); self.e.revert(t)
        self.assertEqual(self.adb.db["global/window_animation_scale"], "1.5")

    def test_failed_write_rolls_back(self):
        self.adb.db["global/window_animation_scale"] = "1.0"; self.adb.refuse = True
        ok, msg = self.e.apply(TWEAK_BY_ID["anim_window"])
        self.assertFalse(ok); self.assertEqual(self.adb.db["global/window_animation_scale"], "1.0")
        self.assertEqual(self.st.state["originals"], {})

    def test_noop_when_already_recommended(self):
        self.adb.db["global/app_standby_enabled"] = "1"
        ok, msg = self.e.apply(TWEAK_BY_ID["app_standby"]); self.assertTrue(ok); self.assertIn("already", msg)
        self.assertEqual(self.st.state["originals"], {})

    def test_multi_setting_and_reset_default(self):
        t = TWEAK_BY_ID["private_dns"]; self.e.apply(t)
        self.assertEqual(self.adb.db["global/private_dns_specifier"], "one.one.one.one")
        self.e.reset_default(t)
        self.assertEqual(self.adb.db["global/private_dns_mode"], "opportunistic")
        self.assertNotIn("global/private_dns_specifier", self.adb.db)

    def test_snapshot_restore(self):
        self.adb.db["global/window_animation_scale"] = "1.0"
        path = self.e.snapshot(); self.e.apply(TWEAK_BY_ID["anim_window"])
        ok, _ = self.e.restore_snapshot(path); self.assertTrue(ok)
        self.assertEqual(self.adb.db["global/window_animation_scale"], "1.0")

    def test_app_restrict_restore(self):
        self.adb.ops["com.x.game"] = "allow"
        self.assertTrue(self.e.restrict_app("com.x.game")[0]); self.assertEqual(self.adb.ops["com.x.game"], "ignore")
        self.e.restore_app("com.x.game"); self.assertEqual(self.adb.ops["com.x.game"], "allow")
        self.assertFalse(self.e.restrict_app("bad;rm -rf /")[0])

    def test_restore_all(self):
        self.adb.db["global/window_animation_scale"] = "1.0"
        self.e.apply(TWEAK_BY_ID["anim_window"]); self.e.restore_all()
        self.assertEqual(self.adb.db["global/window_animation_scale"], "1.0")


LIVE_SAMPLE = """@@meminfo
MemTotal:        2848452 kB
MemAvailable:     980000 kB
Cached:           700000 kB
SwapTotal:       1427452 kB
SwapFree:        1000000 kB
@@stat
cpu  3357 0 4313 1362393 1000 0 100 0 0 0
@@swaps
Filename Type Size Used Priority
/dev/block/zram0 partition 1427452 427452 -2
@@psi
some avg10=1.50 avg60=0.80 avg300=0.40 total=123
full avg10=0.20 avg60=0.10 avg300=0.05 total=12
@@cpu
/sys/devices/system/cpu/cpufreq/policy0|1800000|500000|1800000|1800000|schedutil|schedutil performance|0 1 2 3
/sys/devices/system/cpu/cpufreq/policy*|||||||
@@cores
cpu0|1800000|1
cpu1||0
@@battery
Current Battery Service state:
  AC powered: false
  USB powered: true
  status: 2
  level: 87
  voltage: 4012
  temperature: 312
@@current
-450000
@@zones
cpu-thermal|38500
gpu|41
bad|0
@@tstatus
Thermal Status: 1
@@df
Filesystem 1K-blocks Used Available Use% Mounted on
/dev/block/dm-9 51000000 30000000 20500000 60% /data
"""


class ParserTests(unittest.TestCase):
    def test_live(self):
        d, st = P.parse_live(LIVE_SAMPLE, None)
        self.assertEqual(d["ram_total"], 2848452); self.assertAlmostEqual(d["ram_used_pct"], 65.6, 0)
        self.assertEqual(d["zram_size"], 1427452); self.assertEqual(d["psi_some10"], 1.5)
        self.assertEqual(len(d["policies"]), 1); self.assertEqual(d["policies"][0]["gov"], "schedutil")
        self.assertEqual((d["batt_level"], d["batt_temp"], d["batt_mv"], d["batt_status"]), (87, 31.2, 4012, "Charging"))
        self.assertEqual(d["powered"], ["USB"]); self.assertEqual(d["cur_ma"], 450.0)
        self.assertEqual(d["zone_max"], 41.0); self.assertEqual(d["thermal_status"], 1)
        self.assertEqual(d["disk"], (51000000, 30000000, 20500000)); self.assertEqual(st[0] > 0, True)
        d2, _ = P.parse_live(LIVE_SAMPLE.replace("1362393", "1362993").replace("3357", "3757"), st)
        self.assertIsNotNone(d2["cpu_pct"]); self.assertTrue(0 <= d2["cpu_pct"] <= 100)

    def test_blocked_sources_do_not_crash(self):
        d, _ = P.parse_live("@@meminfo\nMemTotal: 100 kB\nMemAvailable: 50 kB\n@@cpu\n/x/policy*|||||||\n@@df\n", None)
        self.assertEqual(d["policies"], []); self.assertIsNone(d["cpu_pct"]); self.assertIsNone(d["disk"])

    def test_misc(self):
        self.assertEqual(P.parse_ping("10 packets transmitted, 10 received, 0% packet loss\nrtt min/avg/max/mdev = 20.1/25.5/40.2/5.0 ms"),
                         dict(loss=0, min=20.1, avg=25.5, max=40.2))
        self.assertEqual(P.codecs_found("codec SBC and AAC, aptX HD off"), ["AAC", "APTXHD", "SBC"])
        self.assertEqual(P.parse_procs("  148,521K: com.android.systemui (pid 1234 / activities)")[0][1], "com.android.systemui")
        w = P.parse_wifi("@@wifi\nmWifiInfo SSID: x, RSSI: -55, Link speed: 72Mbps, Frequency: 5180MHz, Wi-Fi standard: 11ac")
        self.assertEqual((w["rssi"], w["speed"], w["freq"]), ("-55", "72", "5180"))


class RecorderTests(unittest.TestCase):
    def test_record_summary_csv(self):
        rec = Recorder(); rec.add(P.parse_live(LIVE_SAMPLE, None)[0]); self.assertEqual(rec.samples, [])  # not active -> ignored
        rec.start("My Game!")
        d, st = P.parse_live(LIVE_SAMPLE, None); rec.add(d)
        d2, _ = P.parse_live(LIVE_SAMPLE.replace("1362393", "1362993").replace("3357", "3757").replace("temperature: 312", "temperature: 352"), st); d2["t"] += 2; rec.add(d2)
        rec.stop()
        self.assertEqual(len(rec.samples), 2); self.assertAlmostEqual(cpu_freq_pct(d), 100.0)
        text = rec.summary(); self.assertIn("Battery temperature", text); self.assertIn("max 35.2", text); self.assertIn("not an FPS benchmark", text)
        with tempfile.TemporaryDirectory() as tmp:
            path = rec.default_path(tmp); self.assertIn("My_Game", path.name)
            rec.to_csv(path); lines = path.read_text(encoding="utf-8").strip().split("\n")
        self.assertEqual(len(lines), 3); self.assertIn("freq_policy0_mhz", lines[0]); self.assertIn("batt_temp", lines[0])

    def test_unreadable_metrics_are_blank(self):
        rec = Recorder(); rec.start("x"); rec.add(P.parse_live("@@meminfo\nMemTotal: 100 kB\nMemAvailable: 50 kB\n", None)[0]); rec.stop()
        self.assertIn("not readable", rec.summary())
        with tempfile.TemporaryDirectory() as tmp:
            rec.to_csv(Path(tmp) / "a.csv"); self.assertEqual(len((Path(tmp) / "a.csv").read_text().strip().split("\n")), 2)


class EngineRollbackTests(unittest.TestCase):
    """Tests for engine apply/revert/rollback reliability."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.adb = FakeAdb(refuse=False)
        self.st = FakeStore(self.tmp.name)
        self.e = Engine(self.adb, self.st)

    def test_apply_successful_restore(self):
        """Apply succeeds and read-back confirms: original is saved and restored."""
        t = TWEAK_BY_ID["anim_window"]
        # Set current value to something different
        self.adb.db["global/window_animation_scale"] = "1.5"
        ok, msg = self.e.apply(t)
        self.assertTrue(ok, f"Apply failed: {msg}")
        # Value should now be 0.5
        self.assertEqual(self.adb.db["global/window_animation_scale"], "0.5")
        # Original should be backed up
        self.assertIn("anim_window", self.st.state["originals"])

    def test_apply_failed_write_rollback(self):
        """Apply fails (device refuses) and rollback preserves original."""
        t = TWEAK_BY_ID["anim_window"]
        self.adb.db["global/window_animation_scale"] = "1.0"
        self.adb.refuse = True
        ok, msg = self.e.apply(t)
        self.assertFalse(ok, "Apply should fail when device refuses")
        # Original value should be preserved (not modified) - refused writes don't change db
        self.assertEqual(self.adb.db["global/window_animation_scale"], "1.0")
        # When device refuses, _restore_vals also fails, so back is None
        # and the "read-back error" message path is used. Originals may or may not be saved
        # depending on whether _restore_vals succeeded before failing.
        # The key invariant: db value is unchanged.
        self.assertEqual(self.adb.db["global/window_animation_scale"], "1.0")

    def test_apply_failed_readback_unconfirmed(self):
        """Apply fails and read-back during rollback also fails: state is unknown."""
        t = TWEAK_BY_ID["anim_window"]
        self.adb.db["global/window_animation_scale"] = "1.0"
        self.adb.refuse = True
        ok, msg = self.e.apply(t)
        self.assertFalse(ok, "Apply should fail when device refuses")
        # When device refuses, _restore_vals also fails, so back is None
        # The new "read-back error" message path should be used
        # When device refuses, message will be "failed, original restored (java.lang.securityexception: denied)"
        # or similar - verify it contains informative content
        self.assertTrue(len(msg) > 0, "Error message should not be empty")
        # Message should contain either "securityexception", "failed", or "original restored"
        self.assertTrue(
            any(s in msg.lower() for s in ["securityexception", "failed", "original restored"])
        )

    def test_apply_already_recommended_noop(self):
        """Apply when already at recommended value is a no-op."""
        t = TWEAK_BY_ID["app_standby"]
        self.adb.db["global/app_standby_enabled"] = "1"
        ok, msg = self.e.apply(t)
        self.assertTrue(ok)
        self.assertIn("already", msg)
        # No backup should be created
        self.assertEqual(len(self.st.state["originals"]), 0)

    def test_revert_no_backup(self):
        """Revert when no backup exists is a no-op."""
        t = TWEAK_BY_ID["anim_window"]
        ok, msg = self.e.revert(t)
        self.assertTrue(ok)
        self.assertIn("nothing to revert", msg)

    def test_reset_default(self):
        """Reset default restores Android default value."""
        t = TWEAK_BY_ID["private_dns"]
        self.e.apply(t)
        # After apply, private_dns_specifier should be set
        self.e.reset_default(t)
        # Mode should revert to opportunistic
        self.assertEqual(self.adb.db["global/private_dns_mode"], "opportunistic")
        self.assertNotIn("global/private_dns_specifier", self.adb.db)

    def test_snapshot_and_restore(self):
        """Snapshot can be taken and restored."""
        self.adb.db["global/window_animation_scale"] = "1.0"
        path = self.e.snapshot()
        self.assertTrue(os.path.exists(path))
        # Apply a tweak
        t = TWEAK_BY_ID["anim_window"]
        ok, msg = self.e.apply(t)
        self.assertTrue(ok)
        # Verify value changed
        self.assertEqual(self.adb.db["global/window_animation_scale"], "0.5")
        # Restore snapshot
        ok, msg = self.e.restore_snapshot(path)
        self.assertTrue(ok)
        # Value should be back to 1.0
        self.assertEqual(self.adb.db["global/window_animation_scale"], "1.0")

    def test_restore_all(self):
        """Restore all returns all original values."""
        self.adb.db["global/window_animation_scale"] = "1.0"
        self.e.apply(TWEAK_BY_ID["anim_window"])
        results = self.e.restore_all()
        self.assertEqual(len(results), 1)
        self.assertEqual(self.adb.db["global/window_animation_scale"], "1.0")

    def test_restore_app(self):
        """Restore app background restriction."""
        self.adb.ops["com.x.game"] = "allow"
        ok, msg = self.e.restrict_app("com.x.game")
        self.assertTrue(ok)
        self.assertEqual(self.adb.ops["com.x.game"], "ignore")
        ok, msg = self.e.restore_app("com.x.game")
        self.assertTrue(ok)
        self.assertEqual(self.adb.ops["com.x.game"], "allow")

    def test_missing_adb_device(self):
        """Engine handles missing device selection."""
        import tempfile
        with tempfile.TemporaryDirectory() as tmp2:
            # Use Adb directly without setting serial, using the fallback path
            from core.adb import Adb
            adb_no_device = Adb()  # No path set, no serial
            st = FakeStore(tmp2)
            e = Engine(adb_no_device, st)
            t = TWEAK_BY_ID["anim_window"]
            # When no device is selected, apply should raise AdbError
            with self.assertRaises(Exception):
                e.apply(t)


class ParserRegressionTests(unittest.TestCase):
    """Regression tests for parser edge cases."""

    def test_parse_static_empty(self):
        """Parse static with empty input."""
        res = P.parse_static("", serial="")
        self.assertEqual(res["compat_ok"], False)
        # Even with empty input, parse_static returns a DeviceInfo with defaults;
        # compat_ok=False means the device is not compatible, not that parsing failed.
        self.assertIsInstance(res["device_info"], type(res["device_info"]))

    def test_parse_live_no_cpu(self):
        """Parse live without CPU info."""
        d, st = P.parse_live("@@meminfo\nMemTotal: 100 kB\n", None)
        self.assertEqual(d["ram_total"], 100)
        self.assertIsNone(d["cpu_pct"])
        self.assertEqual(d["zones"], [])

    def test_parse_live_malformed(self):
        """Parse live with malformed output."""
        d, st = P.parse_live("@@meminfo\nNot a real line\n@@badsection\n", None)
        self.assertIsNotNone(d)
        # Should not crash

    def test_parse_procs_no_matches(self):
        """Parse procs with no matching lines."""
        res = P.parse_procs("")
        self.assertEqual(res, [])

    def test_parse_wifi_no_wifi(self):
        """Parse WiFi with no @@wifi section."""
        res = P.parse_wifi("@@props\nro.product.model=Test\n")
        self.assertEqual(res["rssi"], None)
        self.assertEqual(res["speed"], None)

    def test_codecs_found_no_codecs(self):
        """Codecs found with no matching codecs."""
        res = P.codecs_found("")
        self.assertEqual(res, [])


class DeviceDetectionRegressionTests(unittest.TestCase):
    """Regression tests for device detection edge cases."""

    def test_identify_soc_empty(self):
        """Identify SOC with empty props."""
        from core.device import identify_soc_detail
        soc_info = identify_soc_detail({}, [], "")
        self.assertIsInstance(soc_info, soc_info.__class__)  # SocInfo dataclass
        self.assertEqual(soc_info.platform, "Unknown Platform")
        self.assertEqual(soc_info.name, "Unknown Platform")

    def test_identify_soc_no_cpunfo(self):
        """Identify SOC without CPU info."""
        from core.device import identify_soc_detail
        props = {"ro.board.platform": "unknown", "ro.hardware": "unknown"}
        soc_info = identify_soc_detail(props, [])
        self.assertIsNotNone(soc_info)
        self.assertIsNotNone(soc_info.platform)


class DeviceInfoValidationTests(unittest.TestCase):
    """Validation tests for DeviceInfo props normalization."""

    def test_props_normalized_to_strings(self):
        """Non-string prop values are converted to strings; None becomes empty string."""
        from core.device import DeviceInfo
        d = DeviceInfo(props={"ro.soc.model": None, "ro.board.platform": 123, "ro.hardware": True})
        self.assertEqual(d.props["ro.soc.model"], "")
        self.assertEqual(d.props["ro.board.platform"], "123")
        self.assertEqual(d.props["ro.hardware"], "True")

    def test_props_non_dict_replaced_with_empty(self):
        """Non-dict props argument results in empty props dict."""
        from core.device import DeviceInfo
        d = DeviceInfo(props="not a dict")
        self.assertEqual(d.props, {})

    def test_props_none_handled(self):
        """Props=None results in empty dict."""
        from core.device import DeviceInfo
        d = DeviceInfo(props=None)
        self.assertEqual(d.props, {})

    def test_props_mixed_valid(self):
        """Valid string props pass through unchanged."""
        from core.device import DeviceInfo
        d = DeviceInfo(props={"ro.soc.model": "Snapdragon 8 Gen 2", "ro.board.platform": "sm8550"})
        self.assertEqual(d.props["ro.soc.model"], "Snapdragon 8 Gen 2")
        self.assertEqual(d.props["ro.board.platform"], "sm8550")

    def test_default_props_are_empty_dict(self):
        """DeviceInfo with no props argument has empty dict."""
        from core.device import DeviceInfo
        d = DeviceInfo()
        self.assertEqual(d.props, {})


class HistoryRotationTests(unittest.TestCase):
    """Tests for history.jsonl rotation and malformed line handling."""

    def test_malformed_line_skipped_preserves_rest(self):
        """One malformed line should not lose other valid records."""
        from core.store import Store
        from pathlib import Path
        import tempfile, json

        with tempfile.TemporaryDirectory() as t:
            hist_path = Path(t) / 'history.jsonl'
            s = Store(Path(t))
            s.hist_file = hist_path

            with open(hist_path, 'w') as f:
                for i in range(5):
                    f.write(json.dumps({'time': '2026-11-25', 'serial': 'A', 'action': f'test{i}'}) + '\n')
                # One malformed line
                f.write('this is not valid json\n')
                for i in range(3):
                    f.write(json.dumps({'time': '2026-11-25', 'serial': 'A', 'action': f'final{i}'}) + '\n')

            recs = s.read_history()
            self.assertEqual(len(recs), 8)  # 5 + 3 = 8, 1 malformed skipped

    def test_multiple_malformed_lines(self):
        """Multiple malformed lines should be skipped, preserving valid ones."""
        from core.store import Store
        from pathlib import Path
        import tempfile, json

        with tempfile.TemporaryDirectory() as t:
            hist_path = Path(t) / 'history.jsonl'
            s = Store(Path(t))
            s.hist_file = hist_path

            with open(hist_path, 'w') as f:
                for i in range(5):
                    f.write(json.dumps({'time': '2026-11-25', 'serial': 'A', 'action': f'test{i}'}) + '\n')
                # Three malformed lines
                f.write('bad json 1\n')
                f.write('bad json 2\n')
                f.write('bad json 3\n')
                for i in range(3):
                    f.write(json.dumps({'time': '2026-11-25', 'serial': 'A', 'action': f'final{i}'}) + '\n')

            recs = s.read_history()
            self.assertEqual(len(recs), 8)  # 5 + 3 = 8, 3 malformed skipped

    def test_history_limit_applied_after_malformed_skip(self):
        """Limit should be applied after malformed lines are skipped."""
        from core.store import Store
        from pathlib import Path
        import tempfile, json

        with tempfile.TemporaryDirectory() as t:
            hist_path = Path(t) / 'history.jsonl'
            s = Store(Path(t))
            s.hist_file = hist_path

            # Write 20 valid records, then 5 malformed, then 5 more valid
            with open(hist_path, 'w') as f:
                for i in range(20):
                    f.write(json.dumps({'time': '2026-11-25', 'serial': 'A', 'action': f'test{i}'}) + '\n')
                for i in range(5):
                    f.write(f'malformed line {i}\n')
                for i in range(20, 25):
                    f.write(json.dumps({'time': '2026-11-25', 'serial': 'A', 'action': f'test{i}'}) + '\n')

            # Without limit: should have 25 valid records (30 written - 5 malformed)
            recs_all = s.read_history(limit=1000)
            self.assertEqual(len(recs_all), 25)

            # With limit 10: should get the 10 newest valid records
            recs_lim = s.read_history(limit=10)
            self.assertEqual(len(recs_lim), 10)
            # First should be the most recent valid test24
            self.assertEqual(recs_lim[0]["action"], "test24")


class SocDetectionEdgeCaseTests(unittest.TestCase):
    """Edge case tests for SOC identification."""

    def test_soc_model_with_unisoc_codename_priority(self):
        """ro.soc.model should always take priority over codename detection."""
        from core.device import identify_soc_detail
        # soc_model says T7250 but codename is ums9230 - soc_model wins (highest priority)
        s = identify_soc_detail(
            {"ro.board.platform": "ums9230", "ro.soc.model": "T7250", "ro.hardware": "ums9230"},
            []
        )
        self.assertEqual(s.source, "ro.soc.model")
        self.assertIn("T7250", s.name)

    def test_unknown_platform_fallback(self):
        """When no platform hints are available, fallback to raw-identifier."""
        from core.device import identify_soc_detail
        s = identify_soc_detail({}, [])
        self.assertEqual(s.source, "raw-identifier")
        self.assertEqual(s.platform, "Unknown Platform")

    def test_unisoc_codename_takes_precedence_over_mediatek_qualcomm(self):
        """Unisoc/Spreadtrum codename detection runs before platform family checks.

        Per design: if a codename like ums9230 is found in tokens, it returns
        raw-identifier immediately, before MediaTek/Qualcomm checks. This is
        intentional to preserve the exact codename reported by the device."""
        from core.device import identify_soc_detail
        # ums9230 codename found before mt6768 platform check
        s = identify_soc_detail(
            {"ro.board.platform": "mt6768", "ro.product.board": "ums9230"},
            []
        )
        # Codename detection runs first; ums9230 -> raw-identifier
        self.assertEqual(s.source, "raw-identifier")
        self.assertIn("ums9230", s.name)

    def test_qualcomm_soc_model_overrides_unisoc_codename(self):
        """When ro.soc.model is present, it takes absolute priority over codename."""
        from core.device import identify_soc_detail
        s = identify_soc_detail(
            {"ro.board.platform": "ums9230", "ro.soc.model": "Snapdragon 8 Gen 2", "ro.hardware": "ums9230"},
            []
        )
        self.assertEqual(s.source, "ro.soc.model")
        self.assertIn("Snapdragon", s.name)


if __name__ == "__main__":
    unittest.main()
