"""ADB wrapper: locates adb.exe, detects devices (USB, wireless, emulator),
manages target selection, and runs shell scripts through stdin without quoting issues."""
from __future__ import annotations
import logging, os, re, shutil, subprocess, threading, time
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("rac.adb")
cmdlog = logging.getLogger("rac.adbcmd")   # structured ADB command log (see store.setup_logging)
SAFE_REMOTE = re.compile(r"^/[\w ./()+,@#%=~\-]+$")
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
DEFAULT_ADB = r"D:\platform-tools-latest-windows\platform-tools\adb.exe"
FAIL_RE = re.compile(r"Exception|Permission Denial|Error:|Unknown (command|option)|Bad argument|Unable to|Aborting|not allowed", re.I)


class AdbError(Exception):
    pass


@dataclass
class Result:
    ok: bool
    out: str
    rc: int
    ms: float = 0.0


@dataclass
class AdbDevice:
    serial: str
    state: str  # "device", "unauthorized", "offline", "recovery", etc.
    raw: str = ""
    model: str = ""
    product: str = ""
    device_name: str = ""
    transport_id: str = ""
    connection_type: str = "usb"  # "usb", "wireless", "emulator"

    # Tuple emulation for backwards compatibility: (serial, state, raw)
    def __getitem__(self, idx: int) -> str:
        return (self.serial, self.state, self.raw)[idx]

    def __iter__(self):
        return iter((self.serial, self.state, self.raw))

    def __len__(self) -> int:
        return 3

    @property
    def display_name(self) -> str:
        tag = "[WiFi] " if self.connection_type == "wireless" else ("[EMU] " if self.connection_type == "emulator" else "[USB] ")
        label = self.model or self.device_name or self.product or self.serial
        if self.model and self.model != self.serial:
            return f"{tag}{self.model} ({self.serial})"
        return f"{tag}{label}"

    @property
    def is_ready(self) -> bool:
        return self.state == "device"


def parse_device_line(line: str) -> AdbDevice | None:
    line = line.strip()
    if not line or line.startswith("*") or line.startswith("List of devices"):
        return None
    parts = line.split()
    if len(parts) < 2:
        return None
    serial, state = parts[0], parts[1]

    # Connection type detection
    if ":" in serial and re.match(r"^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}:\d+", serial):
        conn_type = "wireless"
    elif serial.startswith("emulator-"):
        conn_type = "emulator"
    else:
        conn_type = "usb"

    def _extract(key: str) -> str:
        m = re.search(rf"\b{key}:(\S+)", line)
        return m.group(1).replace("_", " ") if m else ""

    return AdbDevice(
        serial=serial,
        state=state,
        raw=line,
        model=_extract("model"),
        product=_extract("product"),
        device_name=_extract("device"),
        transport_id=_extract("transport_id"),
        connection_type=conn_type
    )


def locate_adb(user_path: str | None = None) -> str | None:
    cands = [user_path, os.environ.get("ADB_PATH"), DEFAULT_ADB,
             str(Path(__file__).resolve().parents[1] / "platform-tools" / "adb.exe"), shutil.which("adb")]
    for root in (os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT")):
        if root:
            cands.append(str(Path(root) / "platform-tools" / "adb.exe"))
    for c in cands:
        if not c:
            continue
        p = Path(c)
        if p.is_dir():
            p = p / "adb.exe"
        if p.is_file():
            return str(p)
    return None


class Session:
    """A handle pinned to ONE device serial. Every command issued through it goes to that
    serial even if the app's selected device changes meanwhile."""

    def __init__(self, adb: "Adb", serial: str):
        self._adb, self.serial = adb, serial

    def sh(self, script: str, timeout: int = 25, check: bool = True, quiet: bool = False) -> Result:
        return self._adb._sh(self.serial, script, timeout, check, quiet)

    def pull(self, remote: str, local: str, timeout: int = 120) -> Result:
        return self._adb._transfer(self.serial, "pull", remote, local, timeout)

    def push(self, local: str, remote: str, timeout: int = 120) -> Result:
        return self._adb._transfer(self.serial, "push", local, remote, timeout)


class Adb:
    def __init__(self, path: str | None = None):
        self.path = path
        self.user_path: str | None = None
        self.serial: str | None = None
        self._tlock = threading.RLock()
        self._busy = 0                      # number of operations currently pinned to self.serial
        self._pending: tuple | None = None  # a device switch requested while an operation was running

    # ---------- target selection (thread-safe, deferred while an operation is running)
    def set_serial(self, serial: str | None) -> bool:
        """Change the active device. Returns False (and defers the change) while an operation is
        in flight, so a running apply/restore can never straddle two phones."""
        serial = serial.strip() if serial else None
        with self._tlock:
            if self._busy > 0:
                self._pending = (serial,)
                return False
            self.serial, self._pending = serial, None
            return True

    def select_device(self, serial: str | None) -> None:
        """Explicitly set the active target serial."""
        self.set_serial(serial)

    def begin_operation(self) -> Session:
        with self._tlock:
            if not self.serial:
                raise AdbError("No target Android device selected")
            self._busy += 1
            return Session(self, self.serial)

    def end_operation(self, _sess: Session | None = None) -> None:
        with self._tlock:
            self._busy = max(0, self._busy - 1)
            if self._busy == 0 and self._pending is not None:
                self.serial, self._pending = self._pending[0], None

    def _run(self, args: list[str], stdin: bytes | None = None, timeout: int = 25) -> tuple[int, str]:
        if not self.path:
            raise AdbError("adb.exe not found")
        p = subprocess.run([self.path] + args, input=stdin, capture_output=True,
                           timeout=timeout, creationflags=NO_WINDOW)
        out = (p.stdout + (b"\n" + p.stderr if p.stderr else b"")).decode("utf-8", "replace")
        out = out.replace("\r\n", "\n").replace("\r", "")
        out = "\n".join(l for l in out.split("\n") if not l.startswith("* daemon"))
        return p.returncode, out

    def devices(self) -> list[AdbDevice]:
        """Detect all connected Android devices with detailed classification."""
        _, out = self._run(["devices", "-l"], timeout=15)
        res = []
        for line in out.splitlines()[1:]:
            dev = parse_device_line(line)
            if dev:
                res.append(dev)
        return res

    def validate_target(self) -> bool:
        """Verify that the currently selected device is connected and authorized."""
        if not self.serial:
            return False
        ready_serials = [d.serial for d in self.devices() if d.is_ready]
        return self.serial in ready_serials

    def connect(self, host_port: str) -> Result:
        """Connect to a device over Wireless ADB (e.g. 192.168.1.50:5555)."""
        rc, out = self._run(["connect", host_port.strip()], timeout=20)
        ok = rc == 0 and "connected to" in out.lower()
        return Result(ok, out.strip(), rc)

    def disconnect(self, host_port: str | None = None) -> Result:
        """Disconnect wireless device or all wireless devices."""
        args = ["disconnect", host_port.strip()] if host_port else ["disconnect"]
        rc, out = self._run(args, timeout=15)
        return Result(rc == 0, out.strip(), rc)

    def pair(self, host_port: str, code: str) -> Result:
        """Pair with a device for wireless debugging (Android 11+)."""
        rc, out = self._run(["pair", host_port.strip(), code.strip()], timeout=20)
        ok = rc == 0 and "successfully paired" in out.lower()
        return Result(ok, out.strip(), rc)

    # ---------- command execution
    def sh(self, script: str, timeout: int = 25, check: bool = True, quiet: bool = False) -> Result:
        """Run a multi-line sh script on the explicitly selected device.

        The serial is read ONCE here, so a single call can never be split across devices.
        Never executes if no device is selected. A timeout returns ok=False (never raises).
        check=True also treats Android error text (SecurityException, Unknown command...) as failure."""
        return self._sh(self.serial, script, timeout, check, quiet)

    def _sh(self, serial, script, timeout, check, quiet) -> Result:
        if not serial:
            raise AdbError("no device selected")
        t0 = time.time()
        try:
            rc, out = self._run(["-s", serial, "shell", "sh"],
                                stdin=(script.replace("\r", "") + "\n").encode(), timeout=timeout)
        except subprocess.TimeoutExpired:
            rc, out = -9, f"TIMEOUT after {timeout}s"
        ms = (time.time() - t0) * 1000
        ok = rc == 0 and not (check and FAIL_RE.search(out))
        if not quiet or not ok:
            one = " ; ".join(l.strip() for l in script.splitlines() if l.strip())[:300]
            (cmdlog.info if ok else cmdlog.warning)("[%s] rc=%s %dms ok=%s | %s | -> %s", serial, rc, ms, ok, one, out[:160].replace("\n", " / "))
        if not ok:
            log.warning("adb sh failed rc=%s script=%r out=%r", rc, script[:200], out[:400])
        return Result(ok, out.strip("\n"), rc, ms)

    def pull(self, remote: str, local: str, timeout: int = 120) -> Result:
        return self._transfer(self.serial, "pull", remote, local, timeout)

    def push(self, local: str, remote: str, timeout: int = 120) -> Result:
        return self._transfer(self.serial, "push", local, remote, timeout)

    def _transfer(self, serial, verb, a, b, timeout) -> Result:
        if not serial:
            raise AdbError("no device selected")
        remote = a if verb == "pull" else b
        if not SAFE_REMOTE.match(remote) or ".." in remote.split("/"):
            return Result(False, "unsafe remote path", -1)
        try:
            rc, out = self._run(["-s", serial, verb, a, b], timeout=timeout)
        except subprocess.TimeoutExpired:
            rc, out = -9, f"TIMEOUT after {timeout}s"
        cmdlog.info("[%s] %s rc=%s %s -> %s", serial, verb, rc, a, b)
        return Result(rc == 0, out.strip(), rc)
