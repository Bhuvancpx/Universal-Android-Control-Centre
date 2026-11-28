"""App management through ADB (no root).

Everything here is read/write against a pinned :class:`core.adb.Session`, so an operation can
never land on a phone that was not selected when it started. Rules:

* only *user* (third-party) packages may be disabled or uninstalled by default - system
  packages are refused, because `pm disable-user` on them can break the device;
* every change is verified by reading the package state back;
* sizes Android does not expose stay "not obtainable" instead of being estimated;
* package names are validated before they are interpolated into a shell command.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

from .adb import Session, Result

# Android package names: at least two dotted segments, except the framework package "android".
PKG_RE = re.compile(r"^(?:android|[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+)$")

LIST_SCRIPT = r"""
echo @@user
pm list packages -3
echo @@system
pm list packages -s
echo @@disabled
pm list packages -d
"""

DETAIL_SCRIPT = r"""
echo @@path
pm path {pkg}
echo @@dump
dumpsys package {pkg}
echo @@bg
cmd appops get {pkg} RUN_ANY_IN_BACKGROUND
"""

SIZE_SCRIPT = r"""
p=$(pm path {pkg} 2>/dev/null | head -n 1 | cut -d: -f2)
if [ -z "$p" ]; then echo NOPATH; exit 0; fi
d=$(dirname "$p")
du -sk "$d" 2>/dev/null || echo DENIED
"""

PERMS_SCRIPT = r"""
dumpsys package {pkg} 2>/dev/null | sed -n '/requested permissions:/,/install permissions:/p' | head -n 60
"""


def valid_package(pkg: str) -> bool:
    return bool(pkg) and bool(PKG_RE.match(pkg))


@dataclass
class InstalledApp:
    package: str
    system: bool = False
    enabled: bool = True
    version_name: str = ""
    version_code: str = ""
    label: str = ""
    data_dir: str = ""
    first_install: str = ""
    last_update: str = ""
    target_sdk: str = ""
    permissions: tuple[str, ...] = field(default_factory=tuple)
    background: str = ""          # appops RUN_ANY_IN_BACKGROUND value, "" when unknown
    size_bytes: int | None = None
    size_note: str = ""

    @property
    def kind(self) -> str:
        return "System" if self.system else "User"

    @property
    def display(self) -> str:
        return self.label or self.package


def parse_package_list(text: str) -> dict:
    """Parse the LIST_SCRIPT output into {'user': [...], 'system': [...], 'disabled': [...]}."""
    sections: dict[str, list[str]] = {"user": [], "system": [], "disabled": []}
    cur = None
    for line in (text or "").splitlines():
        line = line.strip()
        if line.startswith("@@"):
            cur = line[2:]
            continue
        if cur and line.startswith("package:"):
            pkg = line[len("package:"):].strip()
            if valid_package(pkg):
                sections.setdefault(cur, []).append(pkg)
    return sections


def parse_package_dump(text: str) -> dict:
    """Parse `dumpsys package <pkg>` into the fields the UI shows.

    Only values that are actually present are returned; missing fields stay empty so the UI
    can say "not reported" instead of inventing a version.
    """
    out: dict = {"permissions": [], "background": ""}
    in_perms = False
    for raw in (text or "").splitlines():
        line = raw.rstrip()
        s = line.strip()
        if s.startswith("@@"):
            in_perms = False
            continue
        if not s:
            continue
        if s.startswith("requested permissions:"):
            in_perms = True
            continue
        if in_perms:
            if s.endswith(":") or "=" in s.split(" ")[0]:
                in_perms = False
            elif re.fullmatch(r"[A-Za-z0-9_.]+", s):
                out["permissions"].append(s)
                continue
            else:
                in_perms = False
        m = re.search(r"\bversionName=(\S+)", s)
        if m:
            out["version_name"] = m.group(1)
        m = re.search(r"\bversionCode=(\d+)", s)
        if m:
            out["version_code"] = m.group(1)
        m = re.search(r"\btargetSdk=(\d+)", s)
        if m and "target_sdk" not in out:
            out["target_sdk"] = m.group(1)
        m = re.search(r"\bdataDir=(\S+)", s)
        if m:
            out["data_dir"] = m.group(1)
        m = re.search(r"\bfirstInstallTime=([\d\-: ]+)", s)
        if m:
            out["first_install"] = m.group(1).strip()
        m = re.search(r"\blastUpdateTime=([\d\-: ]+)", s)
        if m:
            out["last_update"] = m.group(1).strip()
        m = re.search(r"RUN_ANY_IN_BACKGROUND:\s*(\w+)", s)
        if m:
            out["background"] = m.group(1)
        m = re.search(r"enabled=(\d+)", s)
        if m:
            out["enabled"] = m.group(1) != "0"
    return out


def parse_app_size(text: str) -> tuple[int | None, str]:
    """du -sk output -> (bytes, note). Anything other than a number is reported, not guessed."""
    t = (text or "").strip()
    if not t:
        return None, "No size output from the device"
    if t.startswith("DENIED"):
        return None, "Android denies reading this app's data directory for the shell user"
    if t.startswith("NOPATH"):
        return None, "pm path did not return an APK path"
    m = re.match(r"^(\d+)\s", t)
    if m:
        return int(m.group(1)) * 1024, "APK + native libs directory (du -sk)"
    return None, f"Unparsable size output: {t[:60]}"


def parse_permissions(text: str) -> tuple[str, ...]:
    perms = []
    for line in (text or "").splitlines():
        s = line.strip()
        if re.fullmatch(r"[A-Za-z0-9_.]+", s) and "." in s:
            perms.append(s)
    return tuple(dict.fromkeys(perms))


class AppManager:
    """App inventory and operations for one selected device."""

    def __init__(self, adb, engine=None):
        self.adb = adb
        self.engine = engine

    # ---------- session plumbing
    def _session(self) -> Session:
        begin = getattr(self.adb, "begin_operation", None)
        if begin:
            return begin()
        raise RuntimeError("ADB layer does not support pinned sessions")

    def _with_session(self, fn):
        sess = self._session()
        try:
            return fn(sess)
        finally:
            self.adb.end_operation(sess)

    # ---------- reads
    def list_apps(self) -> list[InstalledApp]:
        def job(sess: Session):
            r = sess.sh(LIST_SCRIPT, timeout=60, check=False)
            parsed = parse_package_list(r.out)
            disabled = set(parsed.get("disabled", []))
            apps: list[InstalledApp] = []
            for pkg in parsed.get("user", []):
                apps.append(InstalledApp(package=pkg, system=False, enabled=pkg not in disabled))
            for pkg in parsed.get("system", []):
                if pkg not in {a.package for a in apps}:
                    apps.append(InstalledApp(package=pkg, system=True, enabled=pkg not in disabled))
            apps.sort(key=lambda a: (a.system, a.package.lower()))
            return apps

        return self._with_session(job)

    def details(self, pkg: str) -> InstalledApp | None:
        if not valid_package(pkg):
            raise ValueError("invalid package name")
        script = DETAIL_SCRIPT.format(pkg=pkg)

        def job(sess: Session):
            r = sess.sh(script, timeout=45, check=False)
            d = parse_package_dump(r.out)
            app = InstalledApp(package=pkg)
            app.version_name = d.get("version_name", "")
            app.version_code = d.get("version_code", "")
            app.data_dir = d.get("data_dir", "")
            app.first_install = d.get("first_install", "")
            app.last_update = d.get("last_update", "")
            app.target_sdk = d.get("target_sdk", "")
            app.permissions = tuple(d.get("permissions", []))
            app.background = d.get("background", "")
            if "enabled" in d:
                app.enabled = bool(d["enabled"])
            return app

        return self._with_session(job)

    def size_of(self, pkg: str) -> tuple[int | None, str]:
        if not valid_package(pkg):
            raise ValueError("invalid package name")
        r = self._with_session(lambda s: s.sh(SIZE_SCRIPT.format(pkg=pkg), timeout=30, check=False))
        return parse_app_size(r.out)

    def permissions(self, pkg: str) -> tuple[str, ...]:
        if not valid_package(pkg):
            raise ValueError("invalid package name")
        r = self._with_session(lambda s: s.sh(PERMS_SCRIPT.format(pkg=pkg), timeout=30, check=False))
        return parse_permissions(r.out)

    def is_user_app(self, pkg: str) -> bool:
        """Authoritative check before a destructive operation (system apps are refused)."""
        if not valid_package(pkg):
            return False
        r = self._with_session(lambda s: s.sh("pm list packages -3", timeout=30, check=False))
        # Plain `pm list packages -3` output has no section markers, so match its lines directly.
        return any(line.strip() == f"package:{pkg}" for line in (r.out or "").splitlines())

    def state_of(self, pkg: str) -> str:
        """'enabled' | 'disabled' | 'absent' | 'unknown' - read back, never assumed."""
        if not valid_package(pkg):
            return "unknown"
        script = (f"echo @@all; pm list packages 2>/dev/null | grep -Fx 'package:{pkg}'; "
                  f"echo @@off; pm list packages -d 2>/dev/null | grep -Fx 'package:{pkg}'")
        r = self._with_session(lambda s: s.sh(script, timeout=30, check=False))
        installed = disabled = False
        section = ""
        for line in (r.out or "").splitlines():
            line = line.strip()
            if line.startswith("@@"):
                section = line[2:]
            elif line == f"package:{pkg}":
                if section == "all":
                    installed = True
                elif section == "off":
                    disabled = True
        if not installed:
            return "absent"
        return "disabled" if disabled else "enabled"

    # ---------- writes
    def set_enabled(self, pkg: str, enabled: bool, allow_system: bool = False) -> tuple[bool, str]:
        if not valid_package(pkg):
            raise ValueError("invalid package name")
        if not enabled and not allow_system and not self.is_user_app(pkg):
            return False, ("refused: only user-installed apps can be disabled without root; "
                           "disabling a system app can break the device")
        verb = "pm enable" if enabled else "pm disable-user"
        def job(sess: Session):
            r: Result = sess.sh(f"{verb} --user 0 {pkg}", timeout=60, check=False)
            return r
        r = self._with_session(job)
        want = "enabled" if enabled else "disabled"
        state = self.state_of(pkg)
        ok = state == want
        if ok:
            return True, f"{pkg} is now {want} (verified)"
        return False, f"could not verify the change (device says '{state}'): {r.out[:120] or 'no output'}"

    def launch(self, pkg: str) -> tuple[bool, str]:
        if not valid_package(pkg):
            raise ValueError("invalid package name")
        r = self._with_session(lambda s: s.sh(
            f"monkey -p {pkg} -c android.intent.category.LAUNCHER 1", timeout=30, check=False))
        ok = "Events injected" in r.out or "activity" in r.out.lower()
        return ok, (r.out.strip()[:200] or "launch request sent")

    def uninstall(self, pkg: str, keep_data: bool = False) -> tuple[bool, str]:
        if not valid_package(pkg):
            raise ValueError("invalid package name")
        if not self.is_user_app(pkg):
            return False, ("refused: this is a system app or not installed; "
                           "system apps cannot be uninstalled without root")
        cmd = "pm uninstall" + (" -k" if keep_data else "") + f" {pkg}"
        r = self._with_session(lambda s: s.sh(cmd, timeout=90, check=False))
        state = self.state_of(pkg)
        if state == "absent":
            return True, f"{pkg} uninstalled (verified)"
        return False, f"uninstall did not complete: {r.out.strip()[:150] or state}"

    def restrict_background(self, pkg: str) -> tuple[bool, str]:
        """Set RUN_ANY_IN_BACKGROUND to 'ignore' with backup and read-back (uses the engine)."""
        if not valid_package(pkg):
            raise ValueError("invalid package name")
        if self.engine is None:
            return False, "engine unavailable"
        return self.engine.restrict_app(pkg)

    def restore_background(self, pkg: str) -> tuple[bool, str]:
        if not valid_package(pkg):
            raise ValueError("invalid package name")
        if self.engine is None:
            return False, "engine unavailable"
        return self.engine.restore_app(pkg)
