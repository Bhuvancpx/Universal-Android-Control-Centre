"""Optimization safety tests: classification, explanations and the SDK guard in the engine."""
import re
import tempfile
import unittest
from pathlib import Path

from core.engine import Engine
from core.tweaks import (
    ACTIONS,
    ADVANCED,
    ONE_CLICK_TWEAKS,
    REVERSIBLE,
    SAFE,
    SAFETY_LEVELS,
    TWEAKS,
    TWEAK_BY_ID,
    UNSUPPORTED,
    describe_change,
    safety_reason,
    tweak_safety,
)
from tests.test_core import FakeAdb, FakeStore

SAFE_KEY = re.compile(r"^[A-Za-z0-9._\-]+$")


class RegistryTests(unittest.TestCase):
    def test_every_tweak_is_classified_and_explained(self):
        for t in TWEAKS:
            self.assertIn(t.safety, SAFETY_LEVELS, t.id)
            self.assertTrue(describe_change(t), t.id)
            self.assertTrue(t.downside, t.id)
            self.assertTrue(t.purpose and t.impact, t.id)
            self.assertIsInstance(t.min_sdk, int)

    def test_settings_keys_values_are_shell_safe(self):
        for t in TWEAKS:
            for ns, key, rec, default in t.settings:
                self.assertTrue(SAFE_KEY.match(ns), ns)
                self.assertTrue(SAFE_KEY.match(key), key)
                self.assertTrue(SAFE_KEY.match(str(rec)), rec)
                if default is not None:
                    self.assertTrue(SAFE_KEY.match(str(default)), default)

    def test_one_click_group_only_contains_safe_changes(self):
        self.assertTrue(ONE_CLICK_TWEAKS)
        for t in ONE_CLICK_TWEAKS:
            self.assertEqual(t.safety, SAFE, t.id)

    def test_private_dns_is_advanced_and_requires_android_9(self):
        dns = TWEAK_BY_ID["private_dns"]
        self.assertEqual(dns.safety, ADVANCED)
        self.assertEqual(dns.min_sdk, 28)

    def test_actions_state_whether_they_are_reversible(self):
        for a in ACTIONS:
            self.assertTrue(a.note, a.id)
            self.assertIn(a.safety, SAFETY_LEVELS, a.id)


class SafetyClassificationTests(unittest.TestCase):
    def test_sdk_below_requirement_is_unsupported(self):
        dns = TWEAK_BY_ID["private_dns"]
        self.assertEqual(tweak_safety(dns, 26), UNSUPPORTED)
        self.assertEqual(tweak_safety(dns, 35), ADVANCED)
        self.assertIn("API 28", safety_reason(dns, 26))

    def test_missing_sdk_never_claims_unsupported(self):
        self.assertEqual(tweak_safety(TWEAK_BY_ID["private_dns"], 0), ADVANCED)

    def test_reversible_reason_mentions_the_backup(self):
        self.assertIn("backed up", safety_reason(TWEAK_BY_ID["app_standby"], 35).lower())

    def test_reversible_and_safe_classes_are_distinct(self):
        self.assertNotEqual(SAFE, REVERSIBLE)
        self.assertEqual(tweak_safety(TWEAK_BY_ID["app_standby"], 35), REVERSIBLE)


class EngineSdkGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.adb = FakeAdb()
        self.store = FakeStore(self.tmp.name)
        self.engine = Engine(self.adb, self.store)

    def tearDown(self):
        self.tmp.cleanup()

    def test_apply_refuses_when_the_device_is_too_old(self):
        dns = TWEAK_BY_ID["private_dns"]
        ok, msg = self.engine.apply(dns, sdk_version=26)
        self.assertFalse(ok)
        self.assertIn("SDK 28", msg)
        self.assertEqual(self.adb.db, {})            # nothing was written
        self.assertEqual(self.store.state["originals"], {})

    def test_apply_allows_a_supported_device(self):
        ok, msg = self.engine.apply(TWEAK_BY_ID["private_dns"], sdk_version=35)
        self.assertTrue(ok, msg)
        self.assertEqual(self.adb.db["global/private_dns_mode"], "hostname")


if __name__ == "__main__":
    unittest.main()
