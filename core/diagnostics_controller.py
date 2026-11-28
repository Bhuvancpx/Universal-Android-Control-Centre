"""Centralized diagnostics execution controller with cancellation, progress, and device pinning."""
from __future__ import annotations

import logging
import threading
import uuid
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable

from .adb import AdbError
from .cancellation import CancellationSource, CancellationToken, CancelledError
from .diagnostics_engine import DeviceSnapshot, analyze
from .parsers import LIVE, STATIC, parse_live, parse_static
from .probes import run_probes

log = logging.getLogger("rac.diag_ctrl")


class RunState(str, Enum):
    IDLE = "idle"
    RUNNING = "running"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"
    COMPLETED = "completed"
    FAILED = "failed"
    STALE = "stale"


@dataclass(frozen=True)
class DiagnosticsProgress:
    run_id: str
    serial: str
    percent: int
    stage: str
    message: str


@dataclass
class DiagnosticsOutcome:
    run_id: str
    serial: str
    epoch: int
    state: RunState
    result: Any = None
    snapshot: DeviceSnapshot | None = None
    adapter: Any = None
    error: Exception | None = None
    reason: str = ""

    @property
    def ok(self) -> bool:
        return self.state == RunState.COMPLETED and self.result is not None


class DiagnosticsRunHandle:
    """Lifecycle handle for a single diagnostics run."""

    def __init__(self, run_id: str, serial: str, epoch: int, source: CancellationSource):
        self.run_id = run_id
        self.serial = serial
        self.epoch = epoch
        self._source = source
        self.state = RunState.RUNNING

    @property
    def token(self) -> CancellationToken:
        return self._source.token

    @property
    def is_cancelled(self) -> bool:
        return self._source.is_cancelled

    def cancel(self, reason: str = "Diagnostics cancelled") -> bool:
        if self.state == RunState.RUNNING:
            self.state = RunState.CANCELLING
        return self._source.cancel(reason)


class DiagnosticsController:
    """Owns the lifecycle of diagnostics runs, pinning each run to one device and epoch."""

    def __init__(self, adb, engine, apps_mgr):
        self.adb = adb
        self.engine = engine
        self.apps_mgr = apps_mgr
        self._lock = threading.RLock()
        self._active: DiagnosticsRunHandle | None = None

    @property
    def active_run(self) -> DiagnosticsRunHandle | None:
        with self._lock:
            return self._active

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._active is not None and self._active.state in (RunState.RUNNING, RunState.CANCELLING)

    def start_run(self) -> tuple[DiagnosticsRunHandle, Any]:
        """Begin a pinned ADB session and register a new run handle.

        Refuses to start while a device switch is pending: the run would be pinned to the old
        phone and cancelled at its first checkpoint, which is confusing and pointless.
        """
        with self._lock:
            if self._active is not None and self._active.state in (RunState.RUNNING, RunState.CANCELLING):
                raise RuntimeError("Diagnostics are already running")
            if getattr(self.adb, "is_switch_pending", False):
                pending = getattr(self.adb, "pending_serial", None) or "no device"
                raise RuntimeError(
                    f"A device switch to {pending} is pending; finish the running "
                    "operation first and run diagnostics again"
                )
            sess = self.adb.begin_operation()
            epoch = getattr(sess, "epoch", getattr(self.adb, "selection_epoch", 0))
            handle = DiagnosticsRunHandle(
                run_id=uuid.uuid4().hex[:12],
                serial=sess.serial,
                epoch=epoch,
                source=CancellationSource(),
            )
            self._active = handle
            return handle, sess

    def cancel_active(self, reason: str = "Cancelled by user") -> bool:
        with self._lock:
            if self._active is None:
                return False
            return self._active.cancel(reason)

    def notify_target_change(self, requested_serial: str | None) -> bool:
        """Cancel an active run if the user explicitly switched to a different device."""
        with self._lock:
            if self._active is None:
                return False
            if requested_serial != self._active.serial:
                return self._active.cancel(
                    f"Device target changed to {requested_serial or 'none'}"
                )
            return False

    def notify_disconnect(self, serial: str | None = None) -> bool:
        """Cancel an active run when its target device disconnects."""
        with self._lock:
            if self._active is None:
                return False
            if serial is None or serial == self._active.serial:
                return self._active.cancel("Target device disconnected")
            return False

    def _check_run_valid(self, handle: DiagnosticsRunHandle) -> None:
        handle.token.check()
        req = getattr(self.adb, "requested_serial", None)
        if req is not None and req != handle.serial:
            handle.cancel(f"Device selection changed to {req}")
            handle.token.check()
        if getattr(self.adb, "is_switch_pending", False):
            handle.cancel("Device switch pending")
            handle.token.check()
        # Presence is judged from discovery, never from the pinned serial (which stays set for
        # the lifetime of the run). An empty discovered list therefore means the target is gone.
        if getattr(self.adb, "devices_known", False):
            last_devs = getattr(self.adb, "last_devices", None) or []
            match = next((d for d in last_devs if d.serial == handle.serial), None)
            if match is None or not match.is_ready:
                handle.cancel(f"Device {handle.serial} is no longer available")
                handle.token.check()

    def is_outcome_current(self, outcome: DiagnosticsOutcome) -> bool:
        """Verify that an outcome still matches the currently active device and epoch."""
        if outcome.state != RunState.COMPLETED:
            return False
        if getattr(self.adb, "is_switch_pending", False):
            return False
        current_serial = getattr(self.adb, "serial", None)
        current_epoch = getattr(self.adb, "selection_epoch", outcome.epoch)
        if outcome.serial != current_serial or outcome.epoch != current_epoch:
            return False
        if getattr(self.adb, "devices_known", False):
            devs = getattr(self.adb, "last_devices", None) or []
            match = next((d for d in devs if d.serial == outcome.serial), None)
            if match is None or not match.is_ready:
                return False       # the device is gone: never publish it as a current result
        return True

    def run(
        self,
        progress_cb: Callable[[DiagnosticsProgress], None] | None = None,
    ) -> DiagnosticsOutcome:
        """Execute a full diagnostics run cleanly on the pinned device session."""
        handle, sess = self.start_run()

        def emit(pct: int, stage: str, msg: str) -> None:
            if progress_cb is not None:
                try:
                    progress_cb(DiagnosticsProgress(handle.run_id, handle.serial, pct, stage, msg))
                except Exception:
                    log.exception("diagnostics progress callback failed")

        try:
            emit(5, "static", f"Reading device properties from {handle.serial}...")
            self._check_run_valid(handle)
            static = sess.sh(STATIC, timeout=45, check=False)

            emit(20, "live", "Sampling live CPU, memory, battery and thermal telemetry...")
            self._check_run_valid(handle)
            live = sess.sh(LIVE, timeout=30, check=False, quiet=True)

            emit(40, "probes", "Running non-destructive capability probes...")
            self._check_run_valid(handle)
            probes = run_probes(sess, timeout=150, cancel_token=handle.token)

            emit(65, "parse", "Parsing device profile and adapter capabilities...")
            self._check_run_valid(handle)
            parsed = parse_static(static.out, serial=sess.serial)
            sample, _prev = parse_live(live.out, None)
            adapter = parsed.get("adapter")
            if adapter is not None:
                adapter.update_probes(probes)

            emit(78, "settings", "Reading managed system settings...")
            self._check_run_valid(handle)
            try:
                settings = self.engine.read_all()
            except CancelledError:
                raise
            except Exception:
                log.exception("could not read settings during diagnostics")
                settings = {}

            emit(88, "apps", "Listing installed packages...")
            self._check_run_valid(handle)
            try:
                apps = self.apps_mgr.list_apps()
            except CancelledError:
                raise
            except Exception:
                log.exception("could not list apps during diagnostics")
                apps = []

            emit(95, "analyze", "Analyzing diagnostic findings and health...")
            self._check_run_valid(handle)
            snap = DeviceSnapshot(
                info=parsed.get("device_info"),
                live=sample,
                probes=probes,
                caps=getattr(adapter, "capabilities", ()) or (),
                apps=apps,
                settings=settings,
                adapter=adapter,
                parsed=parsed,
            )
            result = analyze(snap)
            self._check_run_valid(handle)
            handle.state = RunState.COMPLETED
            emit(100, "done", "Diagnostics completed.")
            return DiagnosticsOutcome(
                run_id=handle.run_id,
                serial=handle.serial,
                epoch=handle.epoch,
                state=RunState.COMPLETED,
                result=result,
                snapshot=snap,
                adapter=adapter,
            )
        except CancelledError as exc:
            handle.state = RunState.CANCELLED
            return DiagnosticsOutcome(
                run_id=handle.run_id,
                serial=handle.serial,
                epoch=handle.epoch,
                state=RunState.CANCELLED,
                error=exc,
                reason=str(exc) or "Cancelled",
            )
        except Exception as exc:
            handle.state = RunState.FAILED
            return DiagnosticsOutcome(
                run_id=handle.run_id,
                serial=handle.serial,
                epoch=handle.epoch,
                state=RunState.FAILED,
                error=exc,
                reason=str(exc),
            )
        finally:
            try:
                self.adb.end_operation(sess)
            finally:
                with self._lock:
                    if self._active is handle:
                        self._active = None


__all__ = [
    "DiagnosticsController",
    "DiagnosticsOutcome",
    "DiagnosticsProgress",
    "DiagnosticsRunHandle",
    "RunState",
]
