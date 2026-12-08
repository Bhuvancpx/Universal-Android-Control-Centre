"""ADB wrapper: locates adb.exe, detects devices, runs shell scripts through stdin
(so there are no Windows quoting problems)."""
from __future__ import annotations
import logging, os, re, shutil, subprocess, threading
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("rac.adb")
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
FAIL_RE = re.compile(r"Exception|Permission Denial|Error:|Unknown (command|option)|Bad argument|Unable to|Aborting|not allowed", re.I)


class AdbError(Exception):
    pass


@dataclass
class Result:
    ok: bool
    out: str
    rc: int


def locate_adb(user_path: str | None = None) -> str | None:
    cands = [user_path, os.environ.get("ADB_PATH"),
             str(Path(__file__).resolve().parents[1] / "platform-tools" / "adb.exe"),
             shutil.which("adb")]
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


class Adb:
    _lock = threading.RLock()

    def __init__(self, path: str | None = None):
        self.path = path
        self.user_path: str | None = None
        self.serial: str | None = None
        self.transport: str | None = None

    def _run(self, args, stdin: bytes | None = None, timeout: int = 25):
        if not self.path:
            raise AdbError("adb.exe not found")
        p = subprocess.run([self.path] + args, input=stdin, capture_output=True,
                           timeout=timeout, creationflags=NO_WINDOW)
        out = (p.stdout + (b"\n" + p.stderr if p.stderr else b"")).decode("utf-8", "replace")
        out = out.replace("\r\n", "\n").replace("\r", "")
        out = "\n".join(l for l in out.split("\n") if not l.startswith("* daemon"))
        return p.returncode, out

    def devices(self):
        _, out = self._run(["devices", "-l"], timeout=15)
        res = []
        for line in out.splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2 and not line.startswith("*"):
                res.append((parts[0], parts[1], line))
        return res

    def sh(self, script: str, timeout: int = 25, check: bool = True) -> Result:
        """Run a multi-line sh script on the device. check=True also treats Android
        error text (SecurityException, Unknown command...) as failure.

        Uses a shared class-level lock so concurrent callers (monitor, refresh,
        diagnostics) do not send overlapping ADB commands.
        """
        if not self.serial:
            raise AdbError("no device selected")
        with Adb._lock:
            rc, out = self._run(["-s", self.serial, "shell", "sh"],
                                stdin=(script.replace("\r", "") + "\n").encode(), timeout=timeout)
        ok = rc == 0 and not (check and FAIL_RE.search(out))
        if not ok:
            log.warning("adb sh failed rc=%s script=%r out=%r", rc, script[:200], out[:400])
        return Result(ok, out.strip("\n"), rc)
