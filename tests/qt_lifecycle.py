"""Deterministic per-test destruction of a Qt widget tree.

Why this exists
---------------
``QWidget.close()`` only hides a window: the C++ object and every child widget it
owns stay alive.  ``deleteLater()`` only *queues* destruction for a running event
loop, and ``QApplication.processEvents()`` does not deliver the posted
``DeferredDelete`` events.  A test whose teardown does either of those keeps its
whole window tree, so a suite run finished with tens of thousands of live widgets
that Qt then had to destroy inside interpreter shutdown - which intermittently
aborts the process (Windows ``0xC0000409`` / ``0xC0000005``, surfaced by Git Bash
as exit code 127).

``release_window`` destroys exactly the widget one test owns, while the
interpreter is still healthy:

* it releases one widget tree, never every widget, so objects other tests or
  modules still hold are untouched (a module-wide sweep is unsafe: it destroys
  widgets that live Python objects still reference and crashes inside Qt);
* it flushes the posted ``DeferredDelete`` events itself, because no event loop
  is running during a test run;
* the caller drops its own reference first, so no Python wrapper can be finalised
  later against an already-destroyed C++ object.
"""

from __future__ import annotations


def release_window(widget, app=None) -> None:
    """Close and destroy ``widget`` (and its children) now, not at shutdown."""
    if widget is None:
        return
    from PySide6.QtCore import QCoreApplication, QEvent

    try:
        widget.close()
        widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        if app is not None:
            app.processEvents()
    except RuntimeError:
        # Already destroyed (Qt deleted it on close, or a second call).
        pass
