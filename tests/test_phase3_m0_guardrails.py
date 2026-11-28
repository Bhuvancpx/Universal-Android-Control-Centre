"""Phase 3 M0 guardrails: cancellation tokens, history constants, and probe timeout handling."""
from __future__ import annotations

import subprocess
import unittest

from core import diagnostic_history as dh
from core import probes as probe_module
from core.adb import Adb
from core.cancellation import CancellationSource, CancelledError, NONE_TOKEN


class CancellationTests(unittest.TestCase):
    def test_source_cancels_token_with_reason_and_fires_callback_once(self):
        src = CancellationSource()
        tok = src.token
        self.assertFalse(tok.is_cancelled)
        tok.check()

        seen = []
        tok.on_cancel(lambda: seen.append("fired"))
        self.assertTrue(src.cancel("user cancelled"))
        self.assertFalse(src.cancel("again"))
        self.assertTrue(tok.is_cancelled)
        self.assertEqual(tok.reason, "user cancelled")
        self.assertEqual(seen, ["fired"])

        with self.assertRaises(CancelledError):
            tok.check()

        # Late subscriber fires immediately
        tok.on_cancel(lambda: seen.append("late"))
        self.assertEqual(seen, ["fired", "late"])

    def test_child_token_cancels_when_parent_cancels(self):
        parent = CancellationSource()
        child = parent.token.child()
        self.assertFalse(child.is_cancelled)
        parent.cancel("parent stopped")
        self.assertTrue(child.is_cancelled)
        self.assertEqual(child.token.reason, "parent stopped")

    def test_none_token_is_never_cancelled(self):
        self.assertFalse(NONE_TOKEN.is_cancelled)
        NONE_TOKEN.check()


class HistoryConstantsTests(unittest.TestCase):
    def test_history_constants_match_contract(self):
        self.assertEqual(dh.MAX_SESSIONS, 60)
        self.assertEqual(dh.DEFAULT_SESSION_LIMIT, 50)
        self.assertEqual(dh.RECURRENCE_WINDOW, 10)
        self.assertEqual(dh.RECURRENCE_MIN_RUNS, 3)


class ProbeTimeoutTests(unittest.TestCase):
    def test_probe_timeout_marks_unreached_probes_as_failed(self):
        class TimeoutProbeAdb(Adb):
            def __init__(self):
                super().__init__("fake-adb")
                self.serial = "S"

            def _run(self, args, stdin=None, timeout=25):
                raise subprocess.TimeoutExpired(args, timeout)

        res = probe_module.run_probes(TimeoutProbeAdb(), timeout=1)
        self.assertEqual(set(res), {n for n, _, _ in probe_module.PROBES})
        self.assertTrue(all(p.status == probe_module.FAILED for p in res.values()))
        self.assertTrue(all("TIMEOUT" in p.detail for p in res.values()))

    def test_probe_respects_cancellation_before_running(self):
        class NeverRunAdb(Adb):
            def __init__(self):
                super().__init__("fake-adb")
                self.serial = "S"
                self.called = False

            def _run(self, args, stdin=None, timeout=25):
                self.called = True
                return 0, ""

        adb = NeverRunAdb()
        src = CancellationSource()
        src.cancel("aborted")
        with self.assertRaises(CancelledError):
            probe_module.run_probes(adb, cancel_token=src.token)
        self.assertFalse(adb.called)
