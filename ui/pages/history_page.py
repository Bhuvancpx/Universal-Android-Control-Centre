"""Diagnostic history: saved sessions per device, comparison and trends."""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QSizePolicy, QWidget

from core import diagnostic_history as dh
from ..widgets import (Badge, Card, ResponsiveGrid, ResponsiveSplitter, Spark, button, fill_table,
                       fit_table, hbox, label, make_table, run_async, scrollable, vbox)

TREND_ORDER = ("batt_temp", "ram_used_pct", "storage_free_gb", "cpu_pct", "score")


def _stamp(value: str) -> str:
    try:
        return datetime.fromisoformat(value).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return value or "unknown"


def _session_stamp(session: dict) -> str:
    """When a session was saved, from the same fields that decide its order.

    A legacy record with no ``saved_at`` still has a real time (``saved_at_utc``, the run
    time or the file name stamp); showing "unknown" for it would contradict its position in
    the list, which is already chronological.
    """
    stamp = dh.session_saved_at(session)
    if stamp is not None:
        return stamp.astimezone().strftime("%Y-%m-%d %H:%M")
    return _stamp(session.get("saved_at", ""))    # unparseable stored text is shown as-is


def _field(row, key: str) -> str:
    """One text field of a comparison row (dict or object), never raising."""
    if isinstance(row, dict):
        value = row.get(key)
    else:
        value = getattr(row, key, None)
    return "" if value is None else str(value)


def _condition(row) -> str:
    """The readable condition of a finding row.

    ``compare()`` returns dictionary rows in the ``DiagnosticFinding.to_dict()``
    shape, where the condition is ``finding`` (also set by ``_finding_map``) or the
    original ``detected_condition``; a finding object is accepted too, so a caller
    that passes model instances keeps working.
    """
    text = _field(row, "finding") or _field(row, "detected_condition")
    return text.split("|")[-1].strip()


def _severity(row) -> str:
    return _field(row, "severity").strip() or "unknown"


def _change_text(entry) -> str:
    """One changed finding as ``name (before → after)``, tolerant of missing fields."""
    if not isinstance(entry, dict):
        return ""
    before, after = entry.get("before"), entry.get("after")
    name = _condition(after) or _condition(before)
    old, new = _severity(before), _severity(after)
    if name:
        return f"{name} ({old} → {new})"
    return f"{old} → {new}" if old != "unknown" or new != "unknown" else ""


class HistoryPage(QWidget):
    diagnostics_requested = Signal()
    report_requested = Signal()

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self.serial: str | None = None
        self.sessions: list[dict] = []
        self._loading = False
        self._load_token = 0        # newest load wins; older results are dropped on arrival

        title = label("Diagnostic history", "h1")
        sub = label("Sessions are stored locally per device serial. Comparisons never mix two phones.",
                    "note")
        self.serial_badge = Badge("no device", "muted")
        self.refresh_btn = button("Refresh", self.reload, "ghost")
        self.diag_btn = button("Run diagnostics", self.diagnostics_requested.emit, "primary")
        top = hbox(title, None, self.serial_badge, self.refresh_btn, self.diag_btn, spacing=10)

        self.empty = label("No sessions yet. Run diagnostics on a connected device; each run is "
                           "saved automatically for that serial.", "empty")

        self.table = make_table(["Saved", "Health", "Score", "Coverage", "Confidence", "Findings"])
        fit_table(self.table, stretch_col=0)
        self.table.itemSelectionChanged.connect(self._show_selected)
        # Stored files that cannot be shown are reported here rather than silently dropped.
        self.notice = label("", "note")
        table_card = Card("Saved sessions")
        table_card.add(self.notice)
        table_card.add(self.empty)
        table_card.add(self.table, 1)

        self.compare_title = label("Select a session", "h2")
        self.compare = label("", "note")
        self.new_findings = label("", "note")
        self.metrics = label("", "note")
        self.correlation_changes = label("", "note")
        compare_card = Card("Compared with the previous session")
        compare_card.add(self.compare_title)
        compare_card.add(self.compare)
        compare_card.add(self.new_findings)
        compare_card.add(self.metrics)
        compare_card.add(self.correlation_changes)

        self.trend_sparks: dict[str, Spark] = {}
        self.trend_labels: dict[str, object] = {}
        trend_widgets = []
        for key in TREND_ORDER:
            holder = QWidget()
            row = vbox(label(dh.TREND_KEYS.get(key, ("Health score", ""))[0].upper(), "cardTitle"),
                       spacing=2)
            spark = Spark(color="#6EA8FF", n=40, autoscale=(key != "ram_used_pct"))
            value = label("no data", "faint")
            self.trend_sparks[key] = spark
            self.trend_labels[key] = value
            row.addWidget(spark)
            row.addWidget(value)
            holder.setLayout(row)
            trend_widgets.append(holder)
        trend_card = Card("Trends")
        trend_card.add(ResponsiveGrid(trend_widgets, min_column=186, max_columns=2,
                                      vertical=QSizePolicy.Preferred))

        self.recurring = label("Recurring problems appear after at least three sessions.", "note")
        rec_card = Card("Recurring problems")
        rec_card.add(self.recurring)

        right = QWidget()
        right_layout = vbox(compare_card, trend_card, rec_card, None, spacing=12)
        right.setLayout(right_layout)

        split = ResponsiveSplitter((620, 440), threshold=900)
        split.addWidget(table_card)
        split.addWidget(scrollable(right))

        content = QWidget()
        root = vbox(top, sub, split, margins=(22, 18, 22, 18), spacing=12)
        root.setStretch(2, 1)
        content.setLayout(root)
        outer = vbox(margins=(0, 0, 0, 0))
        outer.addWidget(scrollable(content))
        self.setLayout(outer)

    # ------------------------------------------------------------------ data
    def set_serial(self, serial: str | None):
        if serial == self.serial:
            return
        self.serial = serial
        self._load_token += 1       # a load for the previous device must not land here
        self._loading = False
        self.sessions = []
        self.table.setRowCount(0)
        self.serial_badge.set_tone("muted" if not serial else "info", serial or "no device")
        self._clear()
        if serial:
            self.reload()

    def set_intelligence(self, intelligence):
        """Show correlation-level changes from the intelligence reasoning pass."""
        reasoning = getattr(intelligence, "reasoning", None)
        history = getattr(reasoning, "history", None) if reasoning is not None else None
        if history is None or not history.compared:
            self.correlation_changes.setText(
                "Correlation changes need two saved sessions; a single session is a snapshot.")
            return
        bits: list[str] = []
        if history.new_rules:
            bits.append("New correlations: " + ", ".join(history.new_rules))
        if history.resolved_rules:
            bits.append("No longer present: " + ", ".join(history.resolved_rules))
        deltas = "; ".join(f"{d['label']} {d['delta']:+g}{d['unit']}"
                           for d in list(history.metric_deltas.values())[:4])
        if deltas:
            bits.append("Measured deltas: " + deltas)
        self.correlation_changes.setText(
            "\n".join(bits) or "No correlation-level change between the two newest sessions.")

    def on_shown(self):
        if self.serial:
            self.reload()

    def reload(self):
        """Load this device's sessions off the GUI thread.

        Reading up to 50 session files, their trend series and the recurring-problem summary is
        the expensive part of this page, so it runs in the shared thread pool. Only the newest
        request may update the page: every load carries the token it started with, and a result
        that was superseded (device switch, newer reload, window shutdown) is dropped.
        """
        if not self.serial or self._loading:
            return
        self._loading = True
        self._load_token += 1
        token, serial = self._load_token, self.serial
        self.refresh_btn.setEnabled(False)
        run_async(lambda: self._load(serial),
                  lambda payload, err: self._loaded(token, serial, payload, err))

    def _load(self, serial: str) -> dict:
        """Worker side: reads and derives plain data only, never touching a widget."""
        stats: dict = {}
        sessions = dh.list_sessions(self.store.dir, serial, limit=50, stats=stats)
        return {
            "serial": serial,
            "sessions": sessions,
            "trends": dh.trends(sessions),
            "recurring": dh.recurring(sessions, min_runs=3),
            "stats": stats,
        }

    def shutdown(self):
        """Invalidate an in-flight load so a late result cannot touch a closing window."""
        self._load_token += 1
        self._loading = False
        self.refresh_btn.setEnabled(True)

    def _loaded(self, token, serial, payload, err):
        if token != self._load_token or serial != self.serial:
            return                      # superseded: the page now shows another request
        self._loading = False
        self.refresh_btn.setEnabled(True)
        if err is not None:             # unreadable history is reported, never hidden
            self.sessions = []          # stale rows must not pass for the current history
            self.table.setRowCount(0)
            self.table.hide()
            self._clear()
            self.serial_badge.set_tone("muted", "history unavailable")
            self.empty.setText(f"Could not read the history: {err}")
            self.empty.show()
            return
        payload = payload or {}
        self.sessions = list(payload.get("sessions") or [])
        self.serial_badge.set_tone("info", f"{len(self.sessions)} sessions · {self.serial}")
        notice = self._skipped_text(payload.get("stats"))
        if not self.sessions:
            self.table.setRowCount(0)
            self.table.hide()
            self.empty.setText("No sessions yet for this device. Run diagnostics; every run is "
                               "saved automatically under its serial.")
            self.empty.show()
            self._clear()
            # after _clear(): skipped files are the whole story when nothing could be shown
            self.notice.setText(notice)
            return
        self.empty.hide()
        self.table.show()
        rows = []
        for s in self.sessions:
            health = s.get("health") or {}
            result = s.get("result") or {}
            findings = sum(len(v) for v in (result.get("findings") or {}).values())
            rows.append([_session_stamp(s),
                         str(health.get("status", "unknown")).lower(),
                         "-" if health.get("score") is None else health.get("score"),
                         "-" if health.get("coverage") is None else f"{health['coverage']}%",
                         "-" if health.get("confidence") is None else f"{health['confidence']}%",
                         findings])
        fill_table(self.table, rows)
        self.table.selectRow(0)
        self._render_trends(payload.get("trends"))
        self._render_recurring(payload.get("recurring"))
        self.notice.setText(notice)

    def _clear(self):
        self.notice.setText("")
        self.compare_title.setText("Select a session" if self.sessions else "No session selected")
        self.compare.setText("")
        self.new_findings.setText("")
        self.metrics.setText("")
        for key, spark in self.trend_sparks.items():
            spark.clear()
            self.trend_labels[key].setText("no data")
        self.recurring.setText("Recurring problems appear after at least three sessions.")

    def _render_trends(self, series=None):
        series = series if series is not None else dh.trends(self.sessions)
        for key in TREND_ORDER:
            spark, value_label = self.trend_sparks[key], self.trend_labels[key]
            spark.clear()
            data = series.get(key)
            if not data or not data["points"]:
                value_label.setText("not recorded")
                continue
            for point in data["points"]:
                spark.push(point["value"])
            last = data["points"][-1]["value"]
            unit = data["unit"]
            shown = f"{last:.1f}" if isinstance(last, float) else str(last)
            count = len(data["points"])
            value_label.setText(f"latest {shown}{unit} · {count} session{'s' if count != 1 else ''}")

    def _render_recurring(self, items=None):
        items = items if items is not None else dh.recurring(self.sessions, min_runs=3)
        if not items:
            need = max(0, 3 - min(len(self.sessions), 3))
            self.recurring.setText(
                "No problem has appeared in three saved sessions yet."
                + (f" {need} more session(s) needed for the earliest comparison." if need else ""))
            return
        self.recurring.setText("\n".join(
            f"• {it['condition']} [{it['category']}] — seen in {it['runs']} sessions"
            for it in items[:8]))

    @staticmethod
    def _skipped_text(stats) -> str:
        """What could not be shown from the stored files, or ``""`` when nothing was skipped."""
        stats = stats or {}
        bits = []
        unreadable = int(stats.get("unreadable") or 0)
        foreign = int(stats.get("foreign") or 0)
        if unreadable:
            bits.append(f"{unreadable} stored session file(s) could not be read and are not "
                        "shown; they are left on disk unchanged.")
        if foreign:
            bits.append(f"{foreign} file(s) in this folder belong to another device and were "
                        "skipped.")
        return " ".join(bits)

    def _show_selected(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self.sessions):
            return
        current = self.sessions[row]
        previous = self.sessions[row + 1] if row + 1 < len(self.sessions) else None
        self.compare_title.setText(f"Session {_session_stamp(current)}")
        if previous is None:
            self.compare.setText("This is the oldest saved session for this device, so there is "
                                 "nothing older to compare with.")
            self.new_findings.setText("")
            self.metrics.setText("")
            return
        diff = dh.compare(previous, current)
        bits = [f"previous {_session_stamp(previous)}"]
        for key, label_text in (("score", "health"), ("coverage", "coverage"),
                                ("confidence", "confidence")):
            item = diff["summary_deltas"].get(key)
            if item:
                bits.append(f"{label_text} {dh.format_delta(item['delta'])}")
        self.compare.setText(" · ".join(bits))
        new = diff["new"]
        resolved = diff["resolved"]
        changed = diff["changed"]
        lines = []
        new_names = [name for name in (_condition(row) for row in new[:6]) if name]
        if new_names:
            lines.append("New findings: " + "; ".join(new_names))
        resolved_names = [name for name in (_condition(row) for row in resolved[:6]) if name]
        if resolved_names:
            lines.append("Resolved: " + "; ".join(resolved_names))
        changed_text = [text for text in (_change_text(entry) for entry in changed[:6]) if text]
        if changed_text:
            lines.append("Changed: " + "; ".join(changed_text))
        self.new_findings.setText("\n".join(lines) or "No finding-level changes since the previous session.")
        metric_bits = [f"{m['label']}: {m['previous']} → {m['current']} "
                       f"({dh.format_delta(m['delta'], m['unit'])})"
                       for m in diff["metric_deltas"].values()]
        self.metrics.setText("\n".join(metric_bits) if metric_bits
                             else "No comparable live metrics in these two sessions.")
