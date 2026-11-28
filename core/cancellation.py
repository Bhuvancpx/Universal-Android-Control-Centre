"""Lightweight cooperative cancellation tokens for long-running operations.

Thread-safe and PySide6-independent so core engines, ADB probes, history/report jobs,
and UI controllers can share one cancellation contract without unsafe thread killing.
"""
from __future__ import annotations

import threading
from typing import Callable


class CancelledError(Exception):
    """Raised when an operation is cancelled via a CancellationToken."""


class CancellationToken:
    """Read-only view of a cancellation signal."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._reason: str = ""
        self._callbacks: list[Callable[[], None]] = []

    @property
    def is_cancelled(self) -> bool:
        return self._event.is_set()

    @property
    def reason(self) -> str:
        with self._lock:
            return self._reason

    def check(self) -> None:
        """Raise CancelledError if cancellation has been requested."""
        if self._event.is_set():
            raise CancelledError(self.reason or "Operation cancelled")

    raise_if_cancelled = check

    def wait(self, timeout: float | None = None) -> bool:
        """Wait until cancelled or timeout elapses. Returns True if cancelled."""
        return self._event.wait(timeout=timeout)

    def on_cancel(self, callback: Callable[[], None]) -> Callable[[], None]:
        """Register a callback invoked once when cancelled (or immediately if already cancelled)."""
        run_now = False
        with self._lock:
            if self._event.is_set():
                run_now = True
            else:
                self._callbacks.append(callback)
        if run_now:
            try:
                callback()
            except Exception:
                pass

        def _unsubscribe() -> None:
            with self._lock:
                try:
                    self._callbacks.remove(callback)
                except ValueError:
                    pass

        return _unsubscribe

    def _trigger(self, reason: str = "Operation cancelled") -> bool:
        callbacks: list[Callable[[], None]] = []
        with self._lock:
            if self._event.is_set():
                return False
            self._reason = str(reason or "Operation cancelled")
            self._event.set()
            callbacks = list(self._callbacks)
            self._callbacks.clear()
        for cb in callbacks:
            try:
                cb()
            except Exception:
                pass
        return True

    def child(self) -> "CancellationSource":
        """Create a linked child CancellationSource that cancels when this token cancels."""
        src = CancellationSource()
        self.on_cancel(lambda: src.cancel(self.reason or "Parent operation cancelled"))
        return src


class CancellationSource:
    """Owner handle that creates and triggers a CancellationToken."""

    def __init__(self) -> None:
        self._token = CancellationToken()

    @property
    def token(self) -> CancellationToken:
        return self._token

    @property
    def is_cancelled(self) -> bool:
        return self._token.is_cancelled

    def cancel(self, reason: str = "Operation cancelled") -> bool:
        """Signal cancellation. Returns True on the first transition, False if already cancelled."""
        return self._token._trigger(reason)


NONE_TOKEN = CancellationToken()


__all__ = [
    "CancelledError",
    "CancellationToken",
    "CancellationSource",
    "NONE_TOKEN",
]
