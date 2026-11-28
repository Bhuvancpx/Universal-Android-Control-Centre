"""Phase 3 M2 tests: Connection State Machine & Device-Switch Safety (device-free)."""
from __future__ import annotations

import os
import tempfile
import threading
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.adb import Adb, AdbDevice, AdbError, ConnectionState, Session
from core.store import Store
from tests.test_core import LIVE_SAMPLE
from tests.test_diagnostics_engine import STATIC

try:
    from PySide6.QtWidgets import QApplication
    from ui.monitor_thread import Monitor
    import ui.main_window as mw
    HAS_QT = True
except Exception:  # pragma: no cover
    QApplication = None
    Monitor = None
    mw = None
    HAS_QT = False


class M2FakeAdb(Adb):
    """Real Adb/Session state machine with simulated _run and device list."""

    def __init__(self, devices: list[AdbDevice] | None = None, serial: str | None = None):
        super().__init__("fake-adb")
        self._devices = list(devices or [])
        if serial is not None:
            self.set_serial(serial)
        self.monitor: Monitor | None = None
        self.polls = 0
        self.tick_limit = 1
        self.run_calls: list[list[str]] = []
        self.shell_targets: list[str] = []

    def set_devices(self, devices: list[AdbDevice]):
        self._devices = list(devices)

    def devices(self) -> list[AdbDevice]:
        self.polls += 1
        if self.monitor is not None and self.polls >= self.tick_limit:
            self.monitor.stop()
        return list(self._devices)

    def _run(self, args, stdin=None, timeout=25):
        self.run_calls.append(list(args))
        if len(args) >= 2 and args[0] == "-s":
            self.shell_targets.append(args[1])
        script = (stdin or b"").decode("utf-8", "replace")
        if "@@props" in script:
            return 0, STATIC
        if "@@meminfo" in script:
            return 0, LIVE_SAMPLE
        return 0, "ok"


def run_ticks(monitor: "Monitor", ticks: int = 1) -> None:
    monitor._run = True
    monitor._sleep = lambda _s: None
    monitor.adb.tick_limit = ticks
    monitor.adb.polls = 0
    monitor.run()


class ConnectionStateMachineTests(unittest.TestCase):
    def test_state_transitions_for_no_device_ready_unauthorized_offline(self):
        adb = M2FakeAdb([])
        self.assertEqual(adb.connection_state, ConnectionState.NO_DEVICE)

        adb.reconcile_devices([])
        self.assertEqual(adb.connection_state, ConnectionState.NO_DEVICE)

        adb.reconcile_devices([AdbDevice("A", "unauthorized")])
        self.assertEqual(adb.connection_state, ConnectionState.DEVICE_UNAUTHORIZED)
        self.assertIsNone(adb.serial)

        adb.reconcile_devices([AdbDevice("A", "offline")])
        self.assertEqual(adb.connection_state, ConnectionState.DEVICE_OFFLINE)
        self.assertIsNone(adb.serial)

        adb.reconcile_devices([AdbDevice("A", "device")])
        self.assertEqual(adb.connection_state, ConnectionState.DEVICE_READY)
        self.assertEqual(adb.serial, "A")

    def test_operation_active_and_switch_pending_states(self):
        adb = M2FakeAdb([AdbDevice("A", "device"), AdbDevice("B", "device")], serial="A")
        adb.reconcile_devices(adb._devices)
        self.assertEqual(adb.connection_state, ConnectionState.DEVICE_READY)

        sess = adb.begin_operation()
        self.assertEqual(adb.connection_state, ConnectionState.OPERATION_ACTIVE)
        self.assertTrue(adb.is_operation_active)
        self.assertFalse(adb.is_switch_pending)

        self.assertFalse(adb.set_serial("B"))
        self.assertEqual(adb.serial, "A")
        self.assertEqual(adb.requested_serial, "B")
        self.assertEqual(adb.pending_serial, "B")
        self.assertTrue(adb.is_switch_pending)
        self.assertEqual(adb.connection_state, ConnectionState.SWITCH_PENDING)

        adb.end_operation(sess)
        self.assertEqual(adb.serial, "B")
        self.assertEqual(adb.requested_serial, "B")
        self.assertIsNone(adb.pending_serial)
        self.assertFalse(adb.is_operation_active)
        self.assertFalse(adb.is_switch_pending)
        self.assertEqual(adb.connection_state, ConnectionState.DEVICE_READY)

    def test_end_operation_is_idempotent_per_session(self):
        adb = M2FakeAdb([AdbDevice("A", "device"), AdbDevice("B", "device")], serial="A")
        sess1 = adb.begin_operation()
        sess2 = adb.begin_operation()
        self.assertFalse(adb.set_serial("B"))

        # Double-ending sess1 must not prematurely release sess2's lock
        adb.end_operation(sess1)
        adb.end_operation(sess1)
        self.assertEqual(adb.serial, "A")
        self.assertTrue(adb.is_operation_active)

        adb.end_operation(sess2)
        self.assertEqual(adb.serial, "B")
        self.assertFalse(adb.is_operation_active)


class EmptyDiscoveryStateTests(unittest.TestCase):
    """M2-1: readiness comes from discovery, never from a remembered or pinned serial."""

    def test_connected_device_with_nonempty_discovery_is_ready(self):
        adb = M2FakeAdb([AdbDevice("A", "device")], serial="A")
        adb.reconcile_devices([AdbDevice("A", "device")])
        self.assertTrue(adb.devices_known)
        self.assertEqual(adb.connection_state, ConnectionState.DEVICE_READY)

    def test_serial_alone_without_any_discovery_is_not_ready(self):
        adb = M2FakeAdb([], serial="A")
        self.assertFalse(adb.devices_known)
        self.assertNotEqual(adb.connection_state, ConnectionState.DEVICE_READY)

    def test_pinned_serial_with_empty_discovery_is_never_ready(self):
        adb = M2FakeAdb([AdbDevice("A", "device")], serial="A")
        adb.reconcile_devices([AdbDevice("A", "device")])
        self.assertEqual(adb.connection_state, ConnectionState.DEVICE_READY)

        sess = adb.begin_operation()
        adb.reconcile_devices([])                       # unplugged mid-operation
        self.assertEqual(adb.connection_state, ConnectionState.OPERATION_ACTIVE,
                         "an active operation is reported as such, not as ready")
        self.assertEqual(adb.serial, "A", "the running operation keeps its pin")

        adb.end_operation(sess)
        self.assertEqual(adb.connection_state, ConnectionState.NO_DEVICE)
        self.assertIsNone(adb.serial, "a device that is not discovered must not stay targeted")
        self.assertEqual(adb.requested_serial, "A", "the explicit request survives for a replug")

    def test_reconnect_after_a_pinned_disconnect_restores_ready(self):
        adb = M2FakeAdb([AdbDevice("A", "device")], serial="A")
        adb.reconcile_devices([AdbDevice("A", "device")])
        sess = adb.begin_operation()
        adb.reconcile_devices([])
        adb.end_operation(sess)
        self.assertIsNone(adb.serial)

        adb.reconcile_devices([AdbDevice("A", "device")])
        self.assertEqual(adb.connection_state, ConnectionState.DEVICE_READY)
        self.assertEqual(adb.serial, "A")


class OperationSessionAccountingTests(unittest.TestCase):
    """M2-2: exact pin accounting under misuse, nesting and concurrent sessions."""

    def _adb(self):
        adb = M2FakeAdb([AdbDevice("A", "device"), AdbDevice("B", "device")], serial="A")
        adb.reconcile_devices(list(adb._devices))
        return adb

    def test_end_operation_none_never_releases_a_live_pin(self):
        adb = self._adb()
        sess = adb.begin_operation()
        adb.end_operation(None)
        adb.end_operation(None)
        self.assertTrue(adb.is_operation_active)
        adb.end_operation(sess)
        self.assertFalse(adb.is_operation_active)

    def test_unknown_foreign_and_fabricated_sessions_are_ignored(self):
        adb = self._adb()
        other = self._adb()
        sess = adb.begin_operation()
        adb.end_operation(other.begin_operation())      # owned by another Adb instance
        adb.end_operation(Session(adb, "A"))           # never begun
        self.assertTrue(adb.is_operation_active)
        adb.end_operation(sess)
        self.assertFalse(adb.is_operation_active)

    def test_double_end_does_not_release_a_second_pin_or_apply_a_pending_switch(self):
        adb = self._adb()
        first, second = adb.begin_operation(), adb.begin_operation()
        self.assertFalse(adb.set_serial("B"))

        adb.end_operation(first)
        adb.end_operation(first)                        # double end of the same session
        self.assertEqual(adb.serial, "A")
        self.assertTrue(adb.is_operation_active, "the second pin is still live")

        adb.end_operation(second)
        self.assertEqual(adb.serial, "B")
        self.assertFalse(adb.is_operation_active)
        self.assertIsNone(adb.pending_serial)

    def test_pending_switch_waits_for_the_last_valid_session(self):
        adb = self._adb()
        first, second = adb.begin_operation(), adb.begin_operation()
        self.assertFalse(adb.set_serial("B"))

        adb.end_operation(second)                       # inner session ends first
        self.assertEqual(adb.serial, "A")
        self.assertTrue(adb.is_switch_pending)

        adb.end_operation(first)
        self.assertEqual(adb.serial, "B")
        self.assertFalse(adb.is_switch_pending)

    def test_pending_switch_to_a_missing_target_is_rejected_without_substitution(self):
        adb = self._adb()
        sess = adb.begin_operation()
        self.assertFalse(adb.set_serial("B"))
        adb.reconcile_devices([AdbDevice("A", "device")])   # B unplugged while pinned

        adb.end_operation(sess)
        self.assertIsNone(adb.serial, "a missing target must never be adopted")
        self.assertEqual(adb.requested_serial, "B", "the explicit request stays recorded")
        self.assertNotEqual(adb.connection_state, ConnectionState.DEVICE_READY)
        self.assertTrue(adb.is_target_unavailable)

    def test_concurrent_sessions_keep_the_pin_until_both_end(self):
        adb = self._adb()
        sessions: list[Session] = []
        barrier = threading.Barrier(2)

        def worker():
            sessions.append(adb.begin_operation())
            barrier.wait(timeout=5)

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5)

        self.assertEqual(len(sessions), 2)
        self.assertTrue(adb.is_operation_active)
        self.assertFalse(adb.set_serial("B"))
        adb.end_operation(sessions[0])
        self.assertEqual(adb.serial, "A", "one pin remains, so the switch is still deferred")
        adb.end_operation(sessions[1])
        self.assertEqual(adb.serial, "B")
        self.assertFalse(adb.is_operation_active)


class SelectionEpochTests(unittest.TestCase):
    """M2-5: the epoch marks meaningful selection transitions, not every request."""

    def _adb(self):
        adb = M2FakeAdb([AdbDevice("A", "device"), AdbDevice("B", "device")], serial="A")
        adb.reconcile_devices(list(adb._devices))
        return adb

    def test_no_op_requests_do_not_advance_the_epoch(self):
        adb = self._adb()
        epoch = adb.selection_epoch
        adb.set_serial("A")
        adb.set_serial("A")
        adb.set_serial("A", explicit=True)
        self.assertEqual(adb.selection_epoch, epoch)
        self.assertEqual(adb.serial, "A")

    def test_re_requesting_the_pinned_device_defers_nothing(self):
        adb = self._adb()
        sess = adb.begin_operation()
        epoch = adb.selection_epoch
        self.assertFalse(adb.set_serial("A"))           # still refuses while busy
        self.assertIsNone(adb.pending_serial, "asking for the pinned device is not a switch")
        self.assertFalse(adb.is_switch_pending)
        self.assertEqual(adb.selection_epoch, epoch)
        adb.end_operation(sess)
        self.assertEqual(adb.selection_epoch, epoch)
        self.assertEqual(adb.serial, "A")

    def test_re_selecting_the_pinned_device_cancels_a_deferred_switch(self):
        adb = self._adb()
        sess = adb.begin_operation()
        self.assertFalse(adb.set_serial("B"))
        self.assertTrue(adb.is_switch_pending)
        epoch = adb.selection_epoch

        self.assertFalse(adb.set_serial("A"))            # the user changed their mind
        self.assertIsNone(adb.pending_serial)
        self.assertFalse(adb.is_switch_pending)
        self.assertEqual(adb.selection_epoch, epoch + 1, "the intent changed back once")

        adb.end_operation(sess)
        self.assertEqual(adb.serial, "A", "no deferred switch may survive the change of mind")

    def test_repeated_identical_deferred_requests_advance_once(self):
        adb = self._adb()
        epoch = adb.selection_epoch
        sess = adb.begin_operation()
        self.assertFalse(adb.set_serial("B"))
        self.assertEqual(adb.selection_epoch, epoch + 1, "the request is one transition")
        self.assertFalse(adb.set_serial("B"))
        self.assertEqual(adb.selection_epoch, epoch + 1, "a repeated request changes nothing")
        adb.end_operation(sess)
        self.assertEqual(adb.selection_epoch, epoch + 2, "applying it is a second transition")
        self.assertEqual(adb.serial, "B")

    def test_rejected_pending_target_does_not_inflate_the_epoch(self):
        adb = self._adb()
        sess = adb.begin_operation()
        adb.set_serial("B")
        adb.reconcile_devices([AdbDevice("A", "device")])   # B is gone
        before = adb.selection_epoch
        adb.end_operation(sess)
        self.assertIsNone(adb.serial)
        self.assertEqual(adb.selection_epoch, before + 1, "only the pin release changes state")


class DeviceScanGenerationTests(unittest.TestCase):
    """M2-3: background polling must not invalidate a manual rescan."""

    def test_background_poll_does_not_invalidate_an_explicit_rescan(self):
        adb = M2FakeAdb([])
        scan = adb.begin_device_scan()
        adb.reconcile_devices([])                       # monitor poll, no scan epoch
        self.assertFalse(adb.is_scan_stale(scan))

        adb.reconcile_devices([AdbDevice("A", "device")], scan_epoch=scan)
        self.assertEqual(adb.serial, "A")
        self.assertEqual(adb.connection_state, ConnectionState.DEVICE_READY)

    def test_a_newer_explicit_rescan_still_supersedes_an_older_one(self):
        adb = M2FakeAdb([AdbDevice("A", "device")])
        stale = adb.begin_device_scan()
        fresh = adb.begin_device_scan()
        self.assertTrue(adb.is_scan_stale(stale))
        self.assertFalse(adb.is_scan_stale(fresh))

        adb.reconcile_devices([AdbDevice("B", "device")], scan_epoch=stale)
        self.assertIsNone(adb.serial, "a stale manual list must be ignored")
        adb.reconcile_devices([AdbDevice("B", "device")], scan_epoch=fresh)
        self.assertEqual(adb.serial, "B")


@unittest.skipUnless(HAS_QT, "PySide6 is required")
class MonitorAndSwitchSafetyTests(unittest.TestCase):
    def make(self, devices: list[AdbDevice], serial: str | None = None):
        adb = M2FakeAdb(devices, serial=serial)
        monitor = Monitor(adb, interval=0.5)
        adb.monitor = monitor
        return adb, monitor

    # A. Confirmed stale-monitor regression
    def test_a_confirmed_stale_monitor_regression_fixed(self):
        adb, monitor = self.make([AdbDevice("A", "device"), AdbDevice("B", "device")], serial="A")
        monitor.select_device("A")

        op = adb.begin_operation()
        # User requests switch to B while operation on A is active
        self.assertFalse(adb.set_serial("B"))
        self.assertEqual(adb.serial, "A")

        # Monitor ticks while operation is active: stays on A
        run_ticks(monitor, 1)
        self.assertEqual(adb.serial, "A")
        self.assertTrue(all(t == "A" for t in adb.shell_targets))

        # Operation finishes: B becomes authoritative
        adb.end_operation(op)
        self.assertEqual(adb.serial, "B")

        # Next monitor tick MUST stay on B and NEVER revert to A
        adb.shell_targets.clear()
        run_ticks(monitor, 1)
        self.assertEqual(adb.serial, "B")
        self.assertEqual(adb.requested_serial, "B")
        self.assertEqual(set(adb.shell_targets), {"B"})

    # B. Deferred device switch
    def test_b_deferred_device_switch_last_request_wins(self):
        adb, monitor = self.make(
            [AdbDevice("A", "device"), AdbDevice("B", "device"), AdbDevice("C", "device")],
            serial="A",
        )
        op = adb.begin_operation()
        self.assertFalse(adb.set_serial("B"))
        self.assertFalse(adb.set_serial("C"))
        self.assertEqual(adb.serial, "A")
        self.assertEqual(adb.pending_serial, "C")

        adb.end_operation(op)
        self.assertEqual(adb.serial, "C")

        run_ticks(monitor, 1)
        self.assertEqual(adb.serial, "C")
        self.assertEqual(set(adb.shell_targets), {"C"})

    # C. Operation pinning
    def test_c_operation_pinning_never_drifts_to_requested_device(self):
        adb = M2FakeAdb([AdbDevice("A", "device"), AdbDevice("B", "device")], serial="A")
        sess = adb.begin_operation()
        self.assertEqual(sess.serial, "A")

        self.assertFalse(adb.set_serial("B"))
        sess.sh("echo step1")
        adb.reconcile_devices(adb._devices)
        self.assertEqual(adb.serial, "A")
        sess.sh("echo step2")

        adb.end_operation(sess)
        self.assertEqual(adb.serial, "B")
        # Even after end_operation, commands on sess remain pinned to A
        sess.sh("echo cleanup")

        self.assertEqual(adb.shell_targets, ["A", "A", "A"])

    # D. Disconnect
    def test_d_disconnect_selected_device_marks_unavailable_without_substitution(self):
        adb, monitor = self.make([AdbDevice("A", "device"), AdbDevice("B", "device")], serial="A")
        run_ticks(monitor, 1)
        self.assertEqual(adb.serial, "A")

        # Disconnect A while B remains connected
        adb.set_devices([AdbDevice("B", "device")])
        adb.shell_targets.clear()
        run_ticks(monitor, 1)

        self.assertIsNone(adb.serial)
        self.assertEqual(adb.requested_serial, "A")
        self.assertTrue(adb.is_target_unavailable)
        self.assertEqual(adb.connection_state, ConnectionState.DEVICE_DETECTED)
        self.assertEqual(adb.shell_targets, [], "must not silently substitute device B")

    # E. Reconnect
    def test_e_reconnect_restores_user_selected_device_safely(self):
        adb, monitor = self.make([AdbDevice("A", "device"), AdbDevice("B", "device")], serial="A")
        run_ticks(monitor, 1)

        # Disconnect A
        adb.set_devices([AdbDevice("B", "device")])
        run_ticks(monitor, 1)
        self.assertIsNone(adb.serial)

        # Reconnect A
        adb.set_devices([AdbDevice("B", "device"), AdbDevice("A", "device")])
        adb.shell_targets.clear()
        run_ticks(monitor, 1)

        self.assertEqual(adb.serial, "A")
        self.assertEqual(adb.requested_serial, "A")
        self.assertFalse(adb.is_target_unavailable)
        self.assertEqual(adb.connection_state, ConnectionState.DEVICE_READY)
        self.assertEqual(set(adb.shell_targets), {"A"})

    # F. Multiple devices
    def test_f_multiple_ready_devices_never_implicitly_selected(self):
        adb, monitor = self.make([AdbDevice("A", "device"), AdbDevice("B", "device")], serial=None)
        run_ticks(monitor, 1)

        self.assertIsNone(adb.serial)
        self.assertIsNone(adb.requested_serial)
        self.assertEqual(adb.connection_state, ConnectionState.DEVICE_DETECTED)
        self.assertEqual(adb.shell_targets, [])

    def test_stale_device_scan_cannot_overwrite_newer_state(self):
        adb = M2FakeAdb([AdbDevice("A", "device")])
        stale_scan = adb.begin_device_scan()
        newer_scan = adb.begin_device_scan()
        adb.reconcile_devices([AdbDevice("B", "device")], scan_epoch=newer_scan)
        self.assertEqual(adb.serial, "B")
        self.assertTrue(adb.is_scan_stale(stale_scan))
        # Stale scan with old device list [A] must be ignored
        adb.reconcile_devices([AdbDevice("A", "device")], scan_epoch=stale_scan)
        self.assertEqual(adb.serial, "B")

    def test_implicit_adoption_falls_back_but_explicit_selection_does_not(self):
        # Implicitly adopted A falls back to B when A unplugs and B is the sole device
        adb_imp, mon_imp = self.make([AdbDevice("A", "device")], serial=None)
        run_ticks(mon_imp, 1)
        self.assertEqual(adb_imp.serial, "A")
        self.assertFalse(adb_imp.explicit_selection)
        adb_imp.set_devices([AdbDevice("B", "device")])
        run_ticks(mon_imp, 1)
        self.assertEqual(adb_imp.serial, "B")

        # Explicitly selected A does not fall back to B when A unplugs
        adb_exp, mon_exp = self.make([AdbDevice("A", "device")], serial="A")
        self.assertTrue(adb_exp.explicit_selection)
        adb_exp.set_devices([AdbDevice("B", "device")])
        run_ticks(mon_exp, 1)
        self.assertIsNone(adb_exp.serial)
        self.assertEqual(adb_exp.requested_serial, "A")


@unittest.skipUnless(HAS_QT, "PySide6 is required")
class MainWindowDeviceSwitchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["APPDATA"] = self.tmp.name
        self.adb = M2FakeAdb([AdbDevice("A", "device"), AdbDevice("B", "device")], serial="A")
        self.store = Store(Path(self.tmp.name) / "state")
        self.win = mw.MainWindow(self.adb, self.store)

    def tearDown(self):
        # close() only hides the window; destroy it while the process is healthy.
        from tests.qt_lifecycle import release_window
        win, self.win = self.win, None
        release_window(win, self.app)
        # MainWindow also builds an unparented ConnectivityPage (never added to its layout).
        release_window(getattr(win, "connect_page", None), self.app)
        self.tmp.cleanup()

    def test_ui_reflects_switch_pending_and_ignores_stale_results(self):
        self.win.on_devices(self.adb._devices)
        self.assertEqual(self.win.conn_badge.full_text(), "connected")

        # Start operation on A and request switch to B via combo selection
        op = self.adb.begin_operation()
        idx_b = self.win.device_combo.findData("B")
        self.assertGreaterEqual(idx_b, 0)
        self.win._device_selected(idx_b)

        self.assertEqual(self.adb.serial, "A")
        self.assertEqual(self.win.conn_badge.full_text(), "switch pending")

        # Stale sample/static from A must be ignored while switch is pending
        self.win.on_static({"device_info": type("Info", (), {"serial": "A"})()})
        self.assertIsNone(self.win._info_serial)

        # Finish operation -> B becomes active
        self.adb.end_operation(op)
        self.win.on_devices(self.adb._devices)
        self.assertEqual(self.adb.serial, "B")
        self.assertEqual(self.win.console_page.badge.full_text(), "target: B")

    def test_ui_multiple_devices_without_selection_shows_prompt(self):
        self.adb.set_serial(None)
        self.win.on_devices([AdbDevice("A", "device"), AdbDevice("B", "device")])
        self.assertIsNone(self.adb.serial)
        self.assertEqual(self.win.conn_badge.full_text(), "select device")
        self.assertEqual(self.win.console_page.badge.full_text(), "target: none")
        self.assertIsNone(self.win.device_combo.currentData())

    def test_ui_disconnect_shows_unavailable_target(self):
        self.win.on_devices([AdbDevice("A", "device"), AdbDevice("B", "device")])
        self.win.on_devices([AdbDevice("B", "device")])
        self.assertIsNone(self.adb.serial)
        self.assertEqual(self.win.conn_badge.full_text(), "unavailable")
        self.assertEqual(self.win.device_combo.currentData(), "A")
        self.assertIn("Disconnected", self.win.device_combo.currentText())

    def test_ui_rescan_result_survives_a_background_monitor_poll(self):
        self.win.on_devices([AdbDevice("A", "device")])
        self.adb.set_serial(None)                        # back to automatic selection
        scan = self.adb.begin_device_scan()
        self.adb.reconcile_devices([AdbDevice("A", "device")])   # monitor poll, no epoch
        self.assertFalse(self.adb.is_scan_stale(scan))

        self.win._devices_loaded((scan, [AdbDevice("C", "device")]), None)
        self.assertEqual(self.win.device_combo.count(), 1)
        self.assertEqual(self.win.device_combo.currentData(), "C",
                         "the explicit rescan result must reach the UI")
        self.assertEqual(self.adb.serial, "C")

    def test_ui_pinned_disconnect_shows_no_device_not_connected(self):
        self.win.on_devices([AdbDevice("A", "device"), AdbDevice("B", "device")])
        self.assertEqual(self.win.conn_badge.full_text(), "connected")

        op = self.adb.begin_operation()
        self.win.on_devices([])                          # unplugged while pinned
        self.adb.end_operation(op)
        self.win.on_devices([])
        self.assertEqual(self.win.conn_badge.full_text(), "no device")
        self.assertEqual(self.win.console_page.badge.full_text(), "target: none")
