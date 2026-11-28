"""App manager tests against a simulated phone (real Adb session plumbing, fake shell)."""
import re
import unittest

from core.adb import Adb, Result
from core.apps import (
    AppManager,
    InstalledApp,
    parse_app_size,
    parse_package_dump,
    parse_package_list,
    parse_permissions,
    valid_package,
)

DUMP = """@@path
package:/data/app/~~abc/com.example.calc-xyz/base.apk
@@dump
Packages:
  Package [com.example.calc] (1a2b):
    userId=10123
    pkg=Package{9f com.example.calc}
    versionCode=42 minSdk=23 targetSdk=35
    versionName=2.1.0
    flags=[ HAS_CODE ALLOW_CLEAR_USER_DATA ]
    dataDir=/data/user/0/com.example.calc
    firstInstallTime=2025-01-01 10:00:00
    lastUpdateTime=2025-02-02 11:30:00
    requested permissions:
      android.permission.INTERNET
      android.permission.POST_NOTIFICATIONS
    install permissions:
      android.permission.INTERNET
    User 0: installed=true hidden=false suspended=false stopped=false notLaunched=false enabled=0
@@bg
RUN_ANY_IN_BACKGROUND: allow
"""


class FakePhoneAdb(Adb):
    """Real Adb/Session delegation; only the adb subprocess is simulated."""

    def __init__(self):
        super().__init__("fake-adb")
        self.serial = "PHONE"
        self.user = ["com.example.calc", "com.example.game"]
        self.system = ["android", "com.android.settings"]
        self.disabled: set[str] = set()
        self.calls: list[str] = []

    def _run(self, args, stdin=None, timeout=25):
        script = (stdin or b"").decode()
        self.calls.append(script)
        out, ok = [], True
        if "@@user" in script and "pm list packages -3" in script:
            out = ["@@user"] + [f"package:{p}" for p in self.user]
            out += ["@@system"] + [f"package:{p}" for p in self.system]
            out += ["@@disabled"] + [f"package:{p}" for p in self.disabled]
            return 0, "\n".join(out)
        if "@@all" in script:
            m = re.search(r"package:([A-Za-z0-9_.]+)", script)
            pkg = m.group(1) if m else ""
            installed = pkg in self.user + self.system
            lines = ["@@all"] + ([f"package:{pkg}"] if installed else [])
            lines += ["@@off"] + ([f"package:{pkg}"] if pkg in self.disabled else [])
            return 0, "\n".join(lines)
        if "grep -Fx" in script:
            return 0, "\n".join(f"package:{p}" for p in self.user + self.system)
        if "pm list packages -3" in script:
            return 0, "\n".join(f"package:{p}" for p in self.user)
        if "pm disable-user" in script:
            pkg = script.split()[-1]
            self.disabled.add(pkg)
            return 0, f"Package {pkg} new state: disabled-user"
        if "pm enable" in script:
            pkg = script.split()[-1]
            self.disabled.discard(pkg)
            return 0, f"Package {pkg} new state: enabled"
        if "pm uninstall" in script:
            pkg = script.split()[-1]
            if pkg in self.user:
                self.user.remove(pkg)
                return 0, "Success"
            return 1, "Failure [not installed]"
        if "monkey -p" in script:
            return 0, "Events injected: 1"
        if script.strip() == "pm path":
            return 0, ""
        if "dumpsys package" in script or "@@path" in script:
            if "com.example.calc" in script:
                return 0, DUMP
            return 0, "@@path\n@@dump\n  versionName=1.0\n@@bg\n"
        if "du -sk" in script:
            pkg = script.split("pm path ")[1].split()[0] if "pm path " in script else ""
            return 0, "1234\t/data/app/com.example.calc" if pkg in self.user else "NOPATH"
        if "sed -n" in script:
            return 0, "    android.permission.INTERNET\n    android.permission.CAMERA\n"
        return 0, "\n".join(out)


class ParseTests(unittest.TestCase):
    def test_package_list(self):
        text = ("@@user\npackage:com.a.one\npackage:bad name\n"
                "@@system\npackage:android\n@@disabled\npackage:com.a.one\n")
        parsed = parse_package_list(text)
        self.assertEqual(parsed["user"], ["com.a.one"])
        self.assertEqual(parsed["system"], ["android"])
        self.assertEqual(parsed["disabled"], ["com.a.one"])

    def test_package_dump(self):
        d = parse_package_dump(DUMP)
        self.assertEqual(d["version_name"], "2.1.0")
        self.assertEqual(d["version_code"], "42")
        self.assertEqual(d["target_sdk"], "35")
        self.assertEqual(d["data_dir"], "/data/user/0/com.example.calc")
        self.assertEqual(d["background"], "allow")
        self.assertIn("android.permission.INTERNET", d["permissions"])
        self.assertIn("android.permission.POST_NOTIFICATIONS", d["permissions"])
        self.assertFalse(d["enabled"])

    def test_app_size_never_invents_a_value(self):
        self.assertEqual(parse_app_size("1234\t/data/app/x")[0], 1234 * 1024)
        self.assertIsNone(parse_app_size("DENIED")[0])
        self.assertIn("denies", parse_app_size("DENIED")[1])
        self.assertIsNone(parse_app_size("NOPATH")[0])
        self.assertIsNone(parse_app_size("garbage")[0])

    def test_permissions_parser_deduplicates(self):
        self.assertEqual(parse_permissions("a.b.C\na.b.C\nnoise here\nx.y.Z"), ("a.b.C", "x.y.Z"))

    def test_package_name_validation(self):
        self.assertTrue(valid_package("com.example.calc"))
        self.assertTrue(valid_package("android"))          # the framework package really is "android"
        for bad in ("", "com", "com..x", "com.x;rm -rf /", "../../etc", "a b"):
            self.assertFalse(valid_package(bad), bad)


class AppManagerTests(unittest.TestCase):
    def setUp(self):
        self.adb = FakePhoneAdb()
        self.mgr = AppManager(self.adb)

    def test_list_apps_separates_user_and_system(self):
        apps = {a.package: a for a in self.mgr.list_apps()}
        self.assertFalse(apps["com.example.calc"].system)
        self.assertTrue(apps["android"].system)
        self.assertTrue(apps["com.example.calc"].enabled)

    def test_details_and_size(self):
        app = self.mgr.details("com.example.calc")
        self.assertEqual(app.version_name, "2.1.0")
        size, note = self.mgr.size_of("com.example.calc")
        self.assertEqual(size, 1234 * 1024)

    def test_disable_user_app_is_verified(self):
        ok, msg = self.mgr.set_enabled("com.example.calc", False)
        self.assertTrue(ok, msg)
        self.assertIn("com.example.calc", self.adb.disabled)
        self.assertEqual(self.mgr.state_of("com.example.calc"), "disabled")
        ok, _ = self.mgr.set_enabled("com.example.calc", True)
        self.assertTrue(ok)
        self.assertNotIn("com.example.calc", self.adb.disabled)

    def test_disable_system_app_is_refused(self):
        ok, msg = self.mgr.set_enabled("android", False)
        self.assertFalse(ok)
        self.assertIn("refused", msg)
        self.assertNotIn("android", self.adb.disabled)

    def test_uninstall_user_app_is_verified(self):
        ok, msg = self.mgr.uninstall("com.example.game")
        self.assertTrue(ok, msg)
        self.assertNotIn("com.example.game", self.adb.user)

    def test_uninstall_system_app_is_refused(self):
        ok, msg = self.mgr.uninstall("com.android.settings")
        self.assertFalse(ok)
        self.assertIn("refused", msg)
        self.assertIn("com.android.settings", self.adb.system)

    def test_invalid_package_is_rejected_everywhere(self):
        for fn in (lambda: self.mgr.details("bad;rm -rf /"),
                   lambda: self.mgr.uninstall("bad;rm -rf /"),
                   lambda: self.mgr.launch("bad;rm -rf /"),
                   lambda: self.mgr.set_enabled("bad;rm -rf /", True),
                   lambda: self.mgr.size_of("bad;rm -rf /")):
            with self.assertRaises(ValueError):
                fn()

    def test_launch(self):
        ok, msg = self.mgr.launch("com.example.calc")
        self.assertTrue(ok)
        self.assertIn("Events injected", msg)

    def test_state_of_absent_package(self):
        self.assertEqual(self.mgr.state_of("com.missing.app"), "absent")

    def test_every_operation_releases_the_device_lock(self):
        self.mgr.list_apps()
        self.mgr.details("com.example.calc")
        self.mgr.launch("com.example.calc")
        self.assertEqual(self.adb._busy, 0)


if __name__ == "__main__":
    unittest.main()
