"""Stage 1 hardening tests: per-device backups, device locking, probe-based capabilities, SoC detection,
timeouts/ADB log, One UI parsing, UI state reset. The ADB layer under test is the REAL Adb/Session code;
only the adb.exe subprocess is simulated."""
import json, logging, os, subprocess, tempfile, unittest
from pathlib import Path

from core.adb import Adb, AdbError, Result
from core.adapters import get_adapter
from core.device import DeviceInfo, identify_soc, identify_soc_detail
from core.engine import Engine
from core.probes import PROBE_SCRIPT, PROBES, Probe, classify, parse_probes
from core.store import Store
from core.tweaks import TWEAK_BY_ID
from tests.test_core import FakeAdb

ANIM = TWEAK_BY_ID["anim_window"]
KEY = "global/window_animation_scale"


class FleetAdb(Adb):
    """Real Adb/Session logic; `adb -s <serial> shell sh` is routed to one FakeAdb per phone."""

    def __init__(self, serials=("A", "B")):
        super().__init__("fake-adb")
        self.devs = {s: FakeAdb() for s in serials}
        self.calls = []       # serial of every command that reached a phone
        self.vanished = set()  # phones whose writes raise (simulated unplug)
        self.on_call = None

    def _run(self, args, stdin=None, timeout=25):
        serial = args[1]
        script = stdin.decode()
        self.calls.append(serial)
        if self.on_call:
            self.on_call(serial, script)
        if serial in self.vanished and "settings put" in script:
            raise AdbError("device offline")
        r = self.devs[serial].sh(script.strip())
        return (0 if r.ok else 1), r.out


def make(tmp, serials=("A", "B")):
    adb = FleetAdb(serials)
    store = Store(Path(tmp))
    return adb, store, Engine(adb, store)


class PerDeviceBackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.adb, self.store, self.e = make(self.tmp.name)
        self.adb.devs["A"].db[KEY] = "1.5"; self.adb.devs["B"].db[KEY] = "1.0"

    def tearDown(self): self.tmp.cleanup()

    def test_originals_are_stored_and_restored_per_device(self):
        self.adb.set_serial("A"); self.assertTrue(self.e.apply(ANIM)[0])
        self.adb.set_serial("B"); self.assertTrue(self.e.apply(ANIM)[0])
        self.assertEqual(self.store.device_state("A")["originals"]["anim_window"][KEY], "1.5")
        self.assertEqual(self.store.device_state("B")["originals"]["anim_window"][KEY], "1.0")
        self.assertTrue(self.e.revert(ANIM)[0])                          # revert on B
        self.assertEqual(self.adb.devs["B"].db[KEY], "1.0")              # B got ITS value, not A's 1.5
        self.assertEqual(self.adb.devs["A"].db[KEY], "0.5")              # A untouched by B's revert
        self.adb.set_serial("A"); self.assertTrue(self.e.revert(ANIM)[0])
        self.assertEqual(self.adb.devs["A"].db[KEY], "1.5")

    def test_revert_on_device_without_backup_is_a_noop(self):
        self.adb.set_serial("A"); self.e.apply(ANIM)
        self.adb.set_serial("B")
        ok, msg = self.e.revert(ANIM)
        self.assertTrue(ok); self.assertIn("no backup", msg)
        self.assertEqual(self.adb.devs["B"].db[KEY], "1.0")

    def test_state_persists_per_serial_on_disk(self):
        self.adb.set_serial("A"); self.e.apply(ANIM)
        again = Store(Path(self.tmp.name))
        self.assertIn("anim_window", again.device_state("A")["originals"])
        self.assertEqual(again.device_state("B")["originals"], {})

    def test_history_records_the_serial(self):
        self.adb.set_serial("A"); self.e.apply(ANIM)
        self.adb.set_serial("B"); self.e.apply(ANIM)
        self.assertEqual([h["serial"] for h in self.store.read_history()], ["B", "A"])
        self.assertEqual({h["serial"] for h in self.store.read_history(serial="A")}, {"A"})

    def test_legacy_unscoped_backups_are_quarantined_not_applied(self):
        with tempfile.TemporaryDirectory() as t:
            Path(t, "state.json").write_text(json.dumps({"originals": {"anim_window": {KEY: "9.9"}}, "apps": {"com.x": "allow"}}))
            st = Store(Path(t))
            self.assertNotIn("originals", st.state); self.assertTrue(st.has_legacy())
            self.assertEqual(st.device_state("ANY")["originals"], {})          # nothing leaks to any phone
            adb, e = FleetAdb(("A",)), None
            e = Engine(adb, st); adb.set_serial("A")
            self.assertIn("no backup", e.revert(ANIM)[1])
            self.assertEqual(st.adopt_legacy("A"), {"originals": 1, "apps": 1})   # explicit, per device
            self.assertEqual(st.device_state("A")["originals"]["anim_window"][KEY], "9.9")
            self.assertEqual(st.device_state("B")["originals"], {}); self.assertFalse(st.has_legacy())


class SnapshotDeviceBindingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.adb, self.store, self.e = make(self.tmp.name)
        self.adb.devs["A"].db[KEY] = "1.0"; self.adb.devs["B"].db[KEY] = "2.0"

    def tearDown(self): self.tmp.cleanup()

    def test_snapshot_restores_only_on_its_own_device(self):
        self.adb.set_serial("A"); path = self.e.snapshot()
        self.assertEqual(json.loads(Path(path).read_text())["serial"], "A")
        self.assertEqual(Path(self.e.latest_snapshot()).name, Path(path).name)
        self.adb.set_serial("B")
        self.assertIsNone(self.e.latest_snapshot())                      # A's snapshot is not B's
        ok, msg = self.e.restore_snapshot(path)
        self.assertFalse(ok); self.assertIn("belongs to A", msg)
        self.assertEqual(self.adb.devs["B"].db[KEY], "2.0")

    def test_legacy_snapshot_without_serial_is_refused_unless_forced(self):
        legacy = Path(self.tmp.name, "snapshots", "old.json")
        legacy.write_text(json.dumps({"time": 1, "values": {KEY: "7.0"}, "apps": {}}))
        self.adb.set_serial("A")
        self.assertFalse(self.e.restore_snapshot(legacy)[0]); self.assertEqual(self.adb.devs["A"].db[KEY], "1.0")
        self.assertTrue(self.e.restore_snapshot(legacy, allow_unscoped=True)[0]); self.assertEqual(self.adb.devs["A"].db[KEY], "7.0")


class DeviceLockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.adb, self.store, self.e = make(self.tmp.name)
        self.adb.devs["A"].db[KEY] = "1.0"; self.adb.devs["B"].db[KEY] = "1.0"; self.adb.set_serial("A")

    def tearDown(self): self.tmp.cleanup()

    def test_switch_requested_mid_apply_is_deferred_and_every_command_hits_one_phone(self):
        switched = []
        def monitor_thread_switches(serial, script):
            if "settings put" in script and not switched:
                switched.append(self.adb.set_serial("B"))          # what the monitor does on a device switch
        self.adb.on_call = monitor_thread_switches
        ok, _ = self.e.apply(ANIM)
        self.assertTrue(ok); self.assertEqual(switched, [False])     # deferred, not applied
        self.assertEqual(set(self.adb.calls), {"A"})                  # backup, write and verify: all on A
        self.assertEqual(self.adb.devs["B"].db[KEY], "1.0")
        self.assertEqual(self.adb.serial, "B")                        # the switch lands after the operation

    def test_deferred_disconnect_cannot_break_a_running_operation(self):
        sess = self.adb.begin_operation()
        self.assertFalse(self.adb.set_serial(None)); self.assertEqual(self.adb.serial, "A")
        self.assertTrue(sess.sh("echo hi", check=False).ok)
        self.adb.end_operation(sess); self.assertIsNone(self.adb.serial)

    def test_session_is_pinned_even_if_the_serial_field_is_forced(self):
        sess = self.adb.begin_operation(); self.adb.serial = "B"     # worst case: someone assigns directly
        sess.sh("echo x", check=False); self.assertEqual(self.adb.calls[-1], "A")
        self.adb.end_operation(sess)

    def test_nested_operations_are_reentrant_and_balanced(self):
        self.e.restore_all()                                         # restore_all -> revert -> read/write
        self.assertEqual(self.adb._busy, 0)
        self.assertEqual(set(self.adb.calls) - {"A"}, set())

    def test_no_device_selected_raises(self):
        self.adb.serial = None
        with self.assertRaises(AdbError): self.e.apply(ANIM)
        with self.assertRaises(AdbError): self.adb.begin_operation()

    def test_failed_rollback_keeps_the_backup_so_revert_can_fix_it_later(self):
        self.adb.devs["A"].db[KEY] = "1.5"
        self.adb.vanished.add("A")                                   # unplugged during the write
        ok, msg = self.e.apply(ANIM)
        self.assertFalse(ok); self.assertIn("backup kept", msg)
        self.assertIn("anim_window", self.store.device_state("A")["originals"])
        self.adb.vanished.clear()                                    # plugged back in
        self.adb.devs["A"].db[KEY] = "0.5"                           # (pretend the write had half-landed)
        self.assertTrue(self.e.revert(ANIM)[0]); self.assertEqual(self.adb.devs["A"].db[KEY], "1.5")


class AdbHardeningTests(unittest.TestCase):
    def test_timeout_returns_a_failed_result_instead_of_raising(self):
        a = Adb("x"); a.serial = "S"
        def boom(*x, **k): raise subprocess.TimeoutExpired("adb", 1)
        a._run = boom
        r = a.sh("echo hi", timeout=1)
        self.assertFalse(r.ok); self.assertEqual(r.rc, -9); self.assertIn("TIMEOUT", r.out)

    def test_adb_command_log_records_serial_and_command(self):
        recs = []
        class H(logging.Handler):
            def emit(self, r): recs.append(r.getMessage())
        lg = logging.getLogger("rac.adbcmd"); h = H(); lg.addHandler(h); lg.setLevel(logging.DEBUG)
        try:
            adb = FleetAdb(("A",)); adb.set_serial("A")
            adb.sh("echo hello", check=False); adb.sh("echo quiet-ok", check=False, quiet=True)
        finally:
            lg.removeHandler(h)
        self.assertTrue(any("[A]" in m and "echo hello" in m for m in recs))
        self.assertFalse(any("quiet-ok" in m for m in recs))         # quiet successes are not logged

    def test_remote_path_validation_for_pull_push(self):
        a = Adb("x"); a.serial = "S"
        self.assertFalse(a.pull("/sdcard/../data/x", "out").ok)
        self.assertFalse(a.push("f", "/sdcard/a;rm -rf /").ok)


class LocalShell:
    """Runs the real probe script in the local shell: tools that don't exist must come out as unavailable."""
    def sh(self, script, timeout=60, check=True, quiet=False):
        p = subprocess.run(["sh"], input=script, capture_output=True, text=True, timeout=timeout)
        return Result(p.returncode == 0, p.stdout + p.stderr, p.returncode)


class ProbeTests(unittest.TestCase):
    def test_classification(self):
        self.assertEqual(classify("uid", 0, "uid=2000(shell) gid=2000").status, "ok")
        self.assertEqual(classify("settings_get", 127, "sh: settings: inaccessible or not found").status, "unavailable")
        self.assertEqual(classify("cpufreq", 1, "cat: ...: Permission denied").status, "restricted")
        self.assertEqual(classify("cpufreq", 0, "").status, "failed")                     # ran, but no data
        self.assertEqual(classify("thermalservice", 0, "Can't find service: thermalservice").status, "unavailable")
        self.assertEqual(classify("md5sum", 0, "not-a-hash").status, "failed")

    def test_parse_probe_output(self):
        p = parse_probes("@@uid|0|uid=2000(shell)\n@@psi|1|cat: /proc/pressure/memory: No such file or directory\nnoise")
        self.assertTrue(p["uid"].ok); self.assertEqual(p["psi"].status, "unavailable")

    def test_real_script_on_a_non_android_shell_marks_android_tools_unavailable(self):
        probes = parse_probes(LocalShell().sh(PROBE_SCRIPT).out)
        self.assertEqual(set(probes), {n for n, _, _ in PROBES})                          # every probe reported
        self.assertTrue(probes["uid"].ok); self.assertTrue(probes["proc_stat"].ok)
        for name in ("settings_get", "appops", "battery_dump", "media_volume", "resolve_wav"):
            self.assertFalse(probes[name].ok, name)                                       # never "available" by default


def redmi(**kw):
    props = {"ro.board.platform": "ums9230", "ro.hardware": "ums9230"}
    return DeviceInfo(serial="S", manufacturer="Xiaomi", brand="Redmi", model="25028RN03I", codename="serenity",
                      hardware_platform="ums9230", soc_model="Unisoc ums9230", soc_source="raw-identifier",
                      cpu_architecture="arm64-v8a", cpu_cores=8, is_low_ram=True,
                      soc_published="Unisoc T7250", soc_published_source="Xiaomi published specifications", props=props, **kw)


class AdapterHonestyTests(unittest.TestCase):
    def test_nothing_is_verified_without_probes(self):
        for dev in (redmi(), DeviceInfo(manufacturer="Samsung", brand="samsung"), DeviceInfo(manufacturer="Google", brand="google"),
                    DeviceInfo(manufacturer="Acme", brand="acme")):
            caps = get_adapter(dev).capabilities
            self.assertFalse([c for c in caps if c.status.startswith("Verified")], dev.manufacturer)
            self.assertFalse([c for c in caps if "aggressive" in c.details.lower() or c.status in ("Verified Available", "Verified Enforcing")])

    def test_failed_probes_mark_features_unavailable_and_passed_probes_verified(self):
        bad = {"proc_stat": Probe("proc_stat", "restricted", "denied"), "meminfo": Probe("meminfo", "ok", "MemTotal"),
               "settings_get": Probe("settings_get", "unavailable", "not found"), "appops": Probe("appops", "ok", "RUN_ANY_IN_BACKGROUND: allow")}
        by = {c.name: c for c in get_adapter(redmi(), probes=bad).capabilities}
        self.assertEqual(by["CPU & memory telemetry (/proc/stat, /proc/meminfo)"].status, "Restricted by Android")
        self.assertEqual(by["Settings provider read access"].status, "Unavailable (probe failed)")
        self.assertEqual(by["Background execution control (cmd appops)"].status, "Verified (probed)")

    def test_update_probes_changes_status_in_place(self):
        a = get_adapter(redmi()); n = {c.name: c.status for c in a.capabilities}
        self.assertEqual(n["Background execution control (cmd appops)"], "Not probed")
        a.update_probes({"appops": Probe("appops", "ok", "x")})
        self.assertEqual({c.name: c.status for c in a.capabilities}["Background execution control (cmd appops)"], "Verified (probed)")

    def test_speaker_cleaning_is_never_claimed_without_a_probe(self):
        spk = {c.name: c for c in get_adapter(redmi()).capabilities}["Speaker Dust/Water Ejection"]
        self.assertEqual(spk.status, "Not probed"); self.assertIn("No hardware speaker-cleaning interface", spk.details)
        ok = {c.name: c for c in get_adapter(redmi(), probes={"resolve_wav": Probe("resolve_wav", "ok", "pkg/.A")}).capabilities}["Speaker Dust/Water Ejection"]
        self.assertEqual(ok.status, "Software tone playback possible"); self.assertIn("not guaranteed", ok.details)
        no = {c.name: c for c in get_adapter(redmi(), probes={"resolve_wav": Probe("resolve_wav", "unavailable", "")}).capabilities}["Speaker Dust/Water Ejection"]
        self.assertEqual(no.status, "Unavailable (probe failed)")

    def test_vendor_published_chip_is_labelled_as_not_read_from_the_device(self):
        by = {c.name: c for c in get_adapter(redmi()).capabilities}
        pub = by["Vendor-published SoC: Unisoc T7250"]
        self.assertEqual(pub.status, "Not read from device"); self.assertIn("did not report", pub.details)
        self.assertEqual(by["Unisoc ums9230"].status, "Reported by device")

    def test_samsung_one_ui_version_parsing(self):
        def ver(**props):
            caps = get_adapter(DeviceInfo(manufacturer="Samsung", brand="samsung", props=props)).capabilities
            return [c.name for c in caps if c.category == "OEM Framework"][0]
        self.assertEqual(ver(**{"ro.build.version.oneui": "60100"}), "One UI 6.1")
        self.assertEqual(ver(**{"ro.build.version.oneui": "70000"}), "One UI 7.0")
        self.assertEqual(ver(**{"ro.build.version.sep": "150000"}), "One UI 6.0")
        self.assertEqual(ver(**{"ro.build.version.sep": "140500"}), "One UI 5.5")
        self.assertIn("no One UI property", ver())


class SocDetectionTests(unittest.TestCase):
    def test_shared_unisoc_codename_never_becomes_a_marketing_name(self):
        for hw in ("ums9230", "ums9230_t612", "ums9230_t616", "ums9230_t606"):
            s = identify_soc_detail({"ro.board.platform": "ums9230", "ro.hardware": hw}, [])
            self.assertEqual(s.source, "raw-identifier")
            for guess in ("T606", "T612", "T616", "T7250", "T7225"):
                self.assertNotIn(guess, s.name, hw)

    def test_ro_soc_model_is_authoritative(self):
        s = identify_soc_detail({"ro.soc.manufacturer": "Unisoc", "ro.soc.model": "T7250", "ro.board.platform": "ums9230"}, [])
        self.assertEqual((s.name, s.source, s.platform), ("Unisoc T7250", "ro.soc.model", "ums9230"))

    def test_device_tree_evidence_is_used_when_no_other_hint(self):
        s = identify_soc_detail({}, [], dt="Unisoc UMS9230 board")
        self.assertIn("ums9230", s.name); self.assertEqual(s.source, "raw-identifier")

    def test_other_families_still_resolve(self):
        self.assertEqual(identify_soc_detail({"ro.board.platform": "mt6768"}, []).source, "codename-map")
        self.assertIn("Tensor G3", identify_soc({"ro.board.platform": "zuma"}, [])[1])
        self.assertIn("Snapdragon 8 Gen 2", identify_soc({"ro.board.platform": "sm8550"}, [])[1])
        self.assertEqual(identify_soc({}, [])[1], "Unknown Platform")

    def test_published_spec_requires_matching_manufacturer_and_codename(self):
        from core.device_db import published_soc
        self.assertEqual(published_soc("Xiaomi", "serenity")[0], "Unisoc T7250")
        self.assertIsNone(published_soc("Samsung", "serenity")); self.assertIsNone(published_soc("Xiaomi", "other"))


class UiStateResetTests(unittest.TestCase):
    """Runs against real PySide6 (offscreen) when installed, otherwise the stub in tests/qt_stub.py."""

    def test_switching_devices_clears_charts_recording_and_comparisons(self):
        try:
            import PySide6.QtWidgets as W            # noqa: F401
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
            W.QApplication.instance() or W.QApplication([])
        except ImportError:
            from tests import qt_stub; qt_stub.install()
        from core import parsers as P
        from tests.test_core import LIVE_SAMPLE
        import ui.main_window as mw
        with tempfile.TemporaryDirectory() as t:
            os.environ["APPDATA"] = t
            adb = FleetAdb(("A", "B")); adb.set_serial("A")
            win = mw.MainWindow(adb, Store(Path(t) / "s"))
            # This window is deliberately never shown; hand it to the lifecycle
            # helper so the page tree is destroyed after the test instead of at
            # interpreter shutdown.  MainWindow also builds an unparented
            # ConnectivityPage, which is released separately (cleanups run LIFO).
            from tests.qt_lifecycle import release_window
            self.addCleanup(release_window, win.connect_page)
            self.addCleanup(release_window, win)
            static = "@@props\nro.product.manufacturer=Xiaomi\nro.product.brand=Redmi\nro.build.version.sdk=35\n@@nproc\n8\n"
            win.on_static(P.parse_static(static, serial="A"))
            d, _ = P.parse_live(LIVE_SAMPLE, None); win.on_sample(d); win.on_sample(d)
            win.rec.start("game"); win.on_sample(d)
            win.before = {"cpu_pct": 1.0}
            self.assertTrue(len(win.hist) >= 3 and win.rec.active)
            adb.set_serial("B")
            win.on_static(P.parse_static(static, serial="B"))
            self.assertEqual(len(win.hist), 0); self.assertFalse(win.rec.active)
            self.assertIsNone(win.before); self.assertEqual(win.last, {}); self.assertEqual(win._info_serial, "B")
            self.assertTrue(win.rec.samples)       # the partial recording was kept, not silently dropped


if __name__ == "__main__":
    unittest.main()
