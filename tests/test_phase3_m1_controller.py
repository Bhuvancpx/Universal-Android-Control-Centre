"""Phase 3 M1 tests: DiagnosticsRunController lifecycle, cancellation, progress, and stale rejection."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.adb import Adb, AdbDevice
from core.apps import AppManager
from core.diagnostics_controller import DiagnosticsController, RunState
from core.engine import Engine
from core.store import Store
from tests.test_core import LIVE_SAMPLE
from tests.test_diagnostics_engine import STATIC

try:
    from PySide6.QtWidgets import QApplication
    import ui.main_window as mw
    HAS_QT = True
except Exception:  # pragma: no cover
    QApplication = None
    mw = None
    HAS_QT = False


class ControllerFakeAdb(Adb):
    def __init__(self, serials=("A",), serial="A", on_shell=None):
        super().__init__("fake-adb")
        self._devices = [AdbDevice(s, "device") for s in serials]
        if serial is not None:
            self.set_serial(serial)
        self.on_shell = on_shell
        self.targets: list[str] = []

    def devices(self):
        return list(self._devices)

    def _run(self, args, stdin=None, timeout=25):
        if len(args) >= 2 and args[0] == "-s":
            self.targets.append(args[1])
        script = (stdin or b"").decode("utf-8", "replace")
        if self.on_shell is not None:
            self.on_shell(script, self)
        if "t() {" in script:
            return 0, "@@uid|0|uid=2000(shell)\n@@meminfo|0|MemTotal: 2848452 kB"
        if "@@props" in script:
            return 0, STATIC
        if "@@meminfo" in script:
            return 0, LIVE_SAMPLE
        if "@@user" in script:
            return 0, "@@user\npackage:com.example.app\n@@system\npackage:android\n@@disabled\n"
        return 0, ""


class DiagnosticsControllerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "state")

    def tearDown(self):
        self.tmp.cleanup()

    def _make_ctrl(self, adb):
        engine = Engine(adb, self.store)
        apps = AppManager(adb, engine)
        return DiagnosticsController(adb, engine, apps)

    def test_successful_run_reports_monotonic_progress_and_cleans_up_lock(self):
        adb = ControllerFakeAdb(serials=("A",), serial="A")
        ctrl = self._make_ctrl(adb)
        progress = []

        outcome = ctrl.run(progress_cb=progress.append)
        self.assertEqual(outcome.state, RunState.COMPLETED)
        self.assertTrue(outcome.ok)
        self.assertEqual(outcome.serial, "A")
        self.assertIsNotNone(outcome.result)
        self.assertFalse(adb.is_operation_active)
        self.assertFalse(ctrl.is_running)
        self.assertTrue(ctrl.is_outcome_current(outcome))

        pcts = [p.percent for p in progress]
        self.assertEqual(pcts, sorted(pcts))
        self.assertEqual(pcts[-1], 100)
        self.assertEqual(set(adb.targets), {"A"})

    def test_user_cancellation_stops_before_probes_and_releases_lock(self):
        ctrl_holder = []

        def hook(script, _adb):
            if "@@meminfo" in script and ctrl_holder:
                ctrl_holder[0].cancel_active("User clicked cancel")

        adb = ControllerFakeAdb(serials=("A",), serial="A", on_shell=hook)
        ctrl = self._make_ctrl(adb)
        ctrl_holder.append(ctrl)

        outcome = ctrl.run()
        self.assertEqual(outcome.state, RunState.CANCELLED)
        self.assertFalse(outcome.ok)
        self.assertIn("User clicked cancel", outcome.reason)
        self.assertFalse(adb.is_operation_active)
        self.assertFalse(ctrl.is_running)

    def test_device_switch_during_run_cancels_outdated_run_and_applies_new_target(self):
        ctrl_holder = []

        def hook(script, adb_inst):
            if "@@props" in script and ctrl_holder:
                adb_inst.set_serial("B")
                ctrl_holder[0].notify_target_change("B")

        adb = ControllerFakeAdb(serials=("A", "B"), serial="A", on_shell=hook)
        ctrl = self._make_ctrl(adb)
        ctrl_holder.append(ctrl)

        outcome = ctrl.run()
        self.assertEqual(outcome.state, RunState.CANCELLED)
        self.assertEqual(outcome.serial, "A")
        self.assertFalse(ctrl.is_outcome_current(outcome))
        self.assertEqual(adb.serial, "B")
        self.assertFalse(adb.is_operation_active)
        self.assertTrue(all(t == "A" for t in adb.targets))

    def test_disconnect_during_run_cancels_cleanly_and_cleans_resources(self):
        ctrl_holder = []

        def hook(script, adb_inst):
            if "@@props" in script and ctrl_holder:
                adb_inst._devices = []
                adb_inst.reconcile_devices([])
                ctrl_holder[0].notify_disconnect("A")

        adb = ControllerFakeAdb(serials=("A",), serial="A", on_shell=hook)
        ctrl = self._make_ctrl(adb)
        ctrl_holder.append(ctrl)

        outcome = ctrl.run()
        self.assertEqual(outcome.state, RunState.CANCELLED)
        self.assertFalse(adb.is_operation_active)
        self.assertFalse(ctrl.is_running)

    def test_stale_outcome_is_rejected_if_device_switched_after_run(self):
        adb = ControllerFakeAdb(serials=("A", "B"), serial="A")
        ctrl = self._make_ctrl(adb)
        outcome = ctrl.run()
        self.assertTrue(ctrl.is_outcome_current(outcome))

        adb.set_serial("B")
        self.assertFalse(ctrl.is_outcome_current(outcome))

    def test_start_run_refuses_while_a_device_switch_is_pending(self):
        adb = ControllerFakeAdb(serials=("A", "B"), serial="A")
        ctrl = self._make_ctrl(adb)
        pin = adb.begin_operation()              # e.g. the monitor is mid-poll
        self.assertFalse(adb.set_serial("B"))

        with self.assertRaises(RuntimeError) as ctx:
            ctrl.start_run()
        self.assertIn("switch", str(ctx.exception).lower())
        self.assertIn("B", str(ctx.exception))
        self.assertFalse(ctrl.is_running)
        self.assertTrue(adb.is_operation_active, "the refusal must not leave an extra pin behind")

        adb.end_operation(pin)
        self.assertEqual(adb.serial, "B")
        outcome = ctrl.run()                     # no pending switch left: a normal run
        self.assertEqual(outcome.state, RunState.COMPLETED)
        self.assertTrue(ctrl.is_outcome_current(outcome))


@unittest.skipUnless(HAS_QT, "PySide6 is required")
class MainWindowControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["APPDATA"] = self.tmp.name
        self.adb = ControllerFakeAdb(serials=("A", "B"), serial="A")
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

    def test_diag_done_rejects_cancelled_and_stale_outcomes(self):
        ctrl = self.win.diag_controller
        outcome = ctrl.run()
        # Switch device to B after outcome was collected on A
        self.adb.set_serial("B")
        self.win._diag_done(outcome, None)
        self.assertIsNone(self.win.diag_result)

        # Cancelled outcome updates diagnostics page without crashing
        self.win._diag_running = True
        cancelled = type(outcome)(
            run_id="r1", serial="B", epoch=self.adb.selection_epoch,
            state=RunState.CANCELLED, reason="Cancelled by user",
        )
        self.win._diag_done(cancelled, None)
        self.assertFalse(self.win._diag_running)
        self.assertEqual(self.win.diag_page.state_badge.full_text(), "Cancelled")

    def test_run_diagnostics_refuses_a_pending_device_switch_with_a_clear_reason(self):
        pin = self.adb.begin_operation()
        self.assertFalse(self.adb.set_serial("B"))

        self.win.run_diagnostics()
        self.assertFalse(self.win._diag_running, "no run may be started on the old device")
        self.assertFalse(self.win.diag_controller.is_running)
        message = self.win.statusBar().currentMessage()
        self.assertIn("switch", message.lower())
        self.assertIn("B", message)
        self.assertEqual(self.adb._busy, 1, "the preflight must not touch the pin accounting")

        self.adb.end_operation(pin)
        self.assertEqual(self.adb.serial, "B")


@unittest.skipUnless(HAS_QT, "PySide6 is required")
class MainWindowDisconnectWiringTests(unittest.TestCase):
    """M1-1: the real MainWindow device-update path must cancel and invalidate a live run.

    These tests never call notify_disconnect() directly: the cancel travels through
    MainWindow.on_devices(), the same path the monitor's devices_changed signal uses.
    """

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["APPDATA"] = self.tmp.name
        self.store = Store(Path(self.tmp.name) / "state")
        self.win = None

    def tearDown(self):
        from tests.qt_lifecycle import release_window
        win, self.win = self.win, None
        release_window(win, self.app)
        # MainWindow also builds an unparented ConnectivityPage (never added to its layout).
        release_window(getattr(win, "connect_page", None), self.app)
        self.tmp.cleanup()

    def _window(self, devices):
        adb = ControllerFakeAdb(serials=tuple(d.serial for d in devices), serial=devices[0].serial)
        adb._devices = list(devices)
        self.win = mw.MainWindow(adb, self.store)
        self.win.on_devices(list(devices))           # discovered through the real path
        return adb

    def _saved_sessions(self, serial="A"):
        folder = Path(self.store.dir) / "diagnostics" / serial
        return sorted(folder.glob("session_*.json")) if folder.exists() else []

    def test_empty_device_list_cancels_and_invalidates_the_run(self):
        adb = self._window([AdbDevice("A", "device")])
        self.assertTrue(adb.devices_known)

        def unplug(script, adb_inst):
            if "@@props" in script:
                adb_inst._devices = []
                self.win.on_devices([])              # the monitor's real device-update path

        adb.on_shell = unplug
        self.win._diag_running = True
        outcome = self.win.diag_controller.run()
        self.win._diag_running = False

        self.assertEqual(outcome.state, RunState.CANCELLED)
        self.assertIn("disconnected", outcome.reason.lower())
        self.assertFalse(self.win.diag_controller.is_outcome_current(outcome),
                         "a run on a device that left must never be published as current")
        self.assertFalse(adb.is_operation_active, "the pin must be released")
        self.assertFalse(self.win.diag_controller.is_running)

        self.win._diag_done(outcome, None)
        self.assertIsNone(self.win.diag_result)
        self.assertEqual(self.win.diag_page.state_badge.full_text(), "Cancelled")
        self.assertEqual(self._saved_sessions("A"), [],
                         "no session may be saved for a device that is gone")

    def test_unplug_with_another_device_present_cancels_without_substitution(self):
        adb = self._window([AdbDevice("A", "device"), AdbDevice("B", "device")])
        self.assertTrue(adb.explicit_selection)

        def unplug_a(script, adb_inst):
            if "@@props" in script:
                adb_inst._devices = [AdbDevice("B", "device")]
                self.win.on_devices(list(adb_inst._devices))

        adb.on_shell = unplug_a
        self.win._diag_running = True
        outcome = self.win.diag_controller.run()
        self.win._diag_running = False

        self.assertEqual(outcome.state, RunState.CANCELLED)
        self.assertIsNone(adb.serial, "the vanished target must not be substituted by B")
        self.assertEqual(adb.requested_serial, "A")
        self.assertEqual(set(adb.targets), {"A"}, "every command stayed on the pinned phone")
        self.assertFalse(self.win.diag_controller.is_outcome_current(outcome))
        self.assertFalse(adb.is_operation_active)

        self.win._diag_done(outcome, None)
        self.assertIsNone(self.win.diag_result)
        self.assertEqual(self._saved_sessions("A"), [])

    def test_reconnect_after_a_cancelled_run_still_works(self):
        adb = self._window([AdbDevice("A", "device")])

        def unplug_then_replug(script, adb_inst):
            if "@@props" in script:
                adb_inst._devices = []
                self.win.on_devices([])
                adb_inst._devices = [AdbDevice("A", "device")]
                self.win.on_devices(list(adb_inst._devices))

        adb.on_shell = unplug_then_replug
        self.win._diag_running = True
        outcome = self.win.diag_controller.run()
        self.win._diag_running = False
        self.assertEqual(outcome.state, RunState.CANCELLED)

        adb.on_shell = None
        outcome = self.win.diag_controller.run()      # the phone is back: a fresh run succeeds
        self.assertEqual(outcome.state, RunState.COMPLETED)
        self.assertTrue(self.win.diag_controller.is_outcome_current(outcome))
        self.win._diag_done(outcome, None)
        self.assertIsNotNone(self.win.diag_result)
        self.assertEqual(len(self._saved_sessions("A")), 1)
