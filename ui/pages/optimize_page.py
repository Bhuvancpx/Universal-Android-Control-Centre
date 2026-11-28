"""Optimization center: every change is classed, explained, confirmed, backed up and reversible."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QGridLayout, QMessageBox, QWidget

from core.tweaks import (ACTIONS, TWEAKS, UNSUPPORTED, describe_change, safety_reason, tweak_safety)
from .. import theme
from ..widgets import (Badge, Card, ResponsiveSplitter, button, fill_table, fit_table, hbox, label,
                       make_table, run_async, scrollable, vbox)


class OptimizePage(QWidget):
    status = Signal(str, str)
    changed = Signal()

    def __init__(self, engine, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.sdk = 0
        self.current = {}

        self.run_advice = label("Waiting for device information.", "note")
        self.advice_card = Card("What this device needs")
        self.advice_card.add(self.run_advice)

        self.intel_badge = Badge("no analysis", "muted")
        self.intel_note = label(
            "Run diagnostics to derive evidence-based recommendations with a risk class.", "note")
        self.intel_table = make_table(
            ["Risk", "Recommendation", "Benefit", "Drawback", "Reversible", "Permission"])
        fit_table(self.intel_table, stretch_col=1)
        self._recommendations: list = []
        intel_card = Card("Intelligence recommendations")
        intel_card.add(hbox(self.intel_badge, None, spacing=8))
        intel_card.add(self.intel_table)
        intel_card.add(self.intel_note)

        self.safety_filter = QComboBox()
        self.safety_filter.addItem("All safety classes", None)
        for name in ("Safe", "Reversible", "Advanced", "Unsupported", "Restricted"):
            self.safety_filter.addItem(name, name.lower())
        self.safety_filter.currentIndexChanged.connect(lambda _i: self._render())
        self.shown_count = label("", "faint")

        self.table = make_table(["Change", "Safety", "Recommended", "Current", "State"])
        self._shown_tweaks: list = []
        self.table.itemSelectionChanged.connect(self._show_selected)
        table_card = Card("Verified settings changes")
        table_card.add(hbox(self.safety_filter, None, self.shown_count, spacing=8))
        table_card.add(self.table, 1)

        self.apply_btn = button("Apply selected", self._apply, "primary")
        self.revert_btn = button("Revert selected", self._revert)
        self.reset_btn = button("Reset to Android default", self._reset, "ghost")
        self.reload_btn = button("Re-read values", self._reload, "ghost")
        buttons = hbox(self.apply_btn, self.revert_btn, self.reset_btn, self.reload_btn, None)

        self.d_title = label("Select a change", "h2")
        self.d_meta = label("", "note")
        self.d_change = label("", "note")
        self.d_effect = label("", "note")
        self.d_downside = label("", "note")
        self.d_state = label("", "mono")
        self.d_backup = label("", "note")
        detail_card = Card("What exactly will happen")
        detail_card.add(self.d_title)
        detail_card.add(self.d_meta)
        detail_card.add(self.d_change)
        detail_card.add(self.d_effect)
        detail_card.add(self.d_downside)
        detail_card.add(self.d_backup)
        detail_card.add(self.d_state)
        detail_card.add_stretch()

        split = ResponsiveSplitter((600, 480), threshold=900)
        split.addWidget(table_card)
        split.addWidget(scrollable(detail_card))
        split.setMinimumHeight(300)

        # safe actions
        self.actions = make_table(["Action", "Safety", "What it does", "Note"])
        self.actions.itemSelectionChanged.connect(self._show_action)
        action_card = Card("One-off maintenance actions (nothing is written to settings)")
        action_card.add(self.actions)
        self.action_run_btn = button("Run selected action", self._run_action)
        action_card.add(hbox(self.action_run_btn, None))

        # snapshots
        self.snapshot_info = label("No snapshot taken in this session.", "note")
        backup_buttons = QGridLayout()
        backup_buttons.setHorizontalSpacing(8)
        backup_buttons.setVerticalSpacing(8)
        backup_buttons.addWidget(button("Snapshot current settings", self._snapshot, "primary"), 0, 0)
        backup_buttons.addWidget(button("Restore newest snapshot", self._restore_snapshot), 0, 1)
        backup_buttons.addWidget(button("Revert everything this app changed", self._restore_all, "danger"), 1, 0)
        backup_buttons.setColumnStretch(2, 1)
        snapshot_card = Card("Backups")
        snapshot_card.add(self.snapshot_info)
        snapshot_card.add(backup_buttons)

        content = QWidget()
        root = vbox(margins=(22, 18, 22, 18), spacing=12)
        root.addWidget(self.advice_card)
        root.addWidget(intel_card)
        root.addWidget(split, 1)
        root.addLayout(buttons)
        root.addWidget(action_card)
        root.addWidget(snapshot_card)
        content.setLayout(root)
        self.setLayout(vbox(scrollable(content), margins=(0, 0, 0, 0)))
        self._render()          # show the registry before the first device read

    # ------------------------------------------------------------- data in
    def set_intelligence(self, optimization):
        """Show the risk-classified recommendations from the intelligence layer."""
        if optimization is None:
            self._recommendations = []
            self.intel_table.setRowCount(0)
            self.intel_badge.set_tone("muted", "no analysis")
            self.intel_note.setText(
                "Run diagnostics to derive evidence-based recommendations with a risk class.")
            return
        self._recommendations = list(optimization.recommendations)
        rows = [[r.risk.value, r.title, r.expected_benefit, r.potential_drawback,
                 "yes" if r.reversible else "no", r.requires_permission]
                for r in self._recommendations]
        fill_table(self.intel_table, rows or [["-", "No recommendation could be derived",
                                               "-", "-", "-", "-"]])
        safe = optimization.safe
        self.intel_badge.set_tone("info" if self._recommendations else "ok",
                                  f"{len(self._recommendations)} recommendation"
                                  f"{'s' if len(self._recommendations) != 1 else ''}"
                                  f" · {safe} safe/low risk")
        self.intel_note.setText(
            "Recommendations never run automatically. Applying one still uses the confirmed "
            "flow below, which backs up the previous value and can be reverted. Root, security "
            "bypasses and destructive actions are never proposed.")

    def set_sdk(self, sdk: int):
        self.sdk = sdk or 0

    def _row_tweaks(self):
        return list(TWEAKS)

    def set_current(self, values: dict):
        self.current = dict(values or {})
        self._render()

    def _render(self):
        rows, colors, advice = [], {}, []
        want = self.safety_filter.currentData()
        shown = [t for t in TWEAKS if want is None or tweak_safety(t, self.sdk) == want]
        self._shown_tweaks = shown
        for t in shown:
            state = tweak_safety(t, self.sdk)
            keys = [f"{ns}/{k}" for ns, k, _, _ in t.settings]
            cur = [self.current.get(k) for k in keys]
            rec = [r for _, _, r, _ in t.settings]
            if state == UNSUPPORTED:
                label_text, tone = "Unsupported", theme.MUTED
            elif all(c == r for c, r in zip(cur, rec)) and self.current:
                label_text, tone = "At recommended", theme.OK
            elif not self.current:
                label_text, tone = "Not read", theme.MUTED
            else:
                label_text, tone = "Available", theme.INFO
            rows.append([t.title, state, " / ".join(rec),
                         " / ".join("unset" if c is None else str(c) for c in cur) if self.current else "-",
                         label_text])
            colors[(len(rows) - 1, 1)] = tone
            if label_text == "Available":
                advice.append(f"• {t.title}: {safety_reason(t, self.sdk)}")
        fill_table(self.table, rows, colors)
        fit_table(self.table, stretch_col=0)
        if rows and self.table.currentRow() < 0:
            self.table.selectRow(0)
        self.shown_count.setText(f"{len(shown)} of {len(TWEAKS)} changes")
        self._advice_rows = advice
        if not self.current:
            self.run_advice.setText("Read the current values to see which changes are relevant.")
        elif advice:
            self.run_advice.setText("Applicable changes on this device:\n" + "\n".join(advice))
        else:
            self.run_advice.setText("This device is already at every recommended value in the registry.")

        fill_table(self.actions, [[a.title, a.safety, a.purpose, a.note] for a in ACTIONS])

    def _selected_tweak(self):
        row = self.table.currentRow()
        return self._shown_tweaks[row] if 0 <= row < len(self._shown_tweaks) else None

    def _selected_action(self):
        row = self.actions.currentRow()
        return ACTIONS[row] if 0 <= row < len(ACTIONS) else None

    def _show_selected(self):
        t = self._selected_tweak()
        if t is None:
            return
        state = tweak_safety(t, self.sdk)
        self.d_title.setText(t.title)
        self.d_meta.setText(f"{t.category} · Safety: {state} · {safety_reason(t, self.sdk)}")
        self.d_change.setText("Writes: " + describe_change(t))
        self.d_effect.setText(f"Purpose: {t.purpose} Effect: {t.impact}")
        self.d_downside.setText(f"Possible downside: {t.downside or 'none stated'}")
        saved = self._original_values(t.id)
        if saved:
            self.d_backup.setText("Backed-up original value(s) for this device: "
                                  + ", ".join(f"{k}={v}" for k, v in saved.items()))
        elif t.settings:
            self.d_backup.setText("No backup yet: applying this change saves the original value "
                                  "for this device before writing anything.")
        else:
            self.d_backup.setText("No setting is written by this entry.")
        keys = [f"{ns}/{k}" for ns, k, _, _ in t.settings]
        self.d_state.setText("Current: " + ", ".join(
            f"{k}={'unset' if self.current.get(k) is None else self.current.get(k)}" for k in keys)
            + f". Backups are stored per device; verification: {t.verify}.")

    def _original_values(self, tweak_id: str) -> dict:
        try:
            serial = self.engine.adb.serial
            if not serial:
                return {}
            originals = self.engine.store.device_state(serial).get("originals") or {}
            return dict(originals.get(tweak_id) or {})
        except Exception:
            return {}

    def _show_action(self):
        a = self._selected_action()
        if a is None:
            return
        self.d_title.setText(a.title)
        self.d_meta.setText(f"One-off action · Safety: {a.safety}")
        self.d_change.setText("Runs: " + a.script)
        self.d_effect.setText(a.purpose)
        self.d_downside.setText(a.note)
        self.d_state.setText("This action does not change a setting, so there is no value to roll back.")

    # ------------------------------------------------------------ operations
    def _reload(self):
        self.status.emit("info", "Reading current settings from the device...")
        run_async(lambda: self.engine.read_all(), self._loaded)

    def _loaded(self, values, err):
        if err is not None:
            self.status.emit("err", f"Could not read settings: {err}")
            return
        self.set_current(values)
        self.status.emit("ok", "Current settings read from the device.")

    def _confirm(self, title: str, text: str) -> bool:
        res = QMessageBox.question(self, title, text,
                                   QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                   QMessageBox.StandardButton.No)
        return res == QMessageBox.StandardButton.Yes

    def _apply(self):
        t = self._selected_tweak()
        if t is None:
            self.status.emit("warn", "Select a change first.")
            return
        state = tweak_safety(t, self.sdk)
        if state == UNSUPPORTED:
            QMessageBox.warning(self, "Unsupported", safety_reason(t, self.sdk))
            return
        if not self._confirm("Apply change", (
                f"{t.title}\n\nSafety: {state}\n\nWrites:\n{describe_change(t)}\n\n"
                f"Purpose: {t.purpose}\n\nPossible downside:\n{t.downside or 'none stated'}\n\n"
                "The original value is backed up first and the write is verified by reading it back.\n"
                "Continue?")):
            return
        self.status.emit("info", f"Applying {t.title}...")
        run_async(lambda: self.engine.apply(t, sdk_version=self.sdk or None), self._op_done)

    def _revert(self):
        t = self._selected_tweak()
        if t is None:
            self.status.emit("warn", "Select a change first.")
            return
        self.status.emit("info", f"Reverting {t.title}...")
        run_async(lambda: self.engine.revert(t), self._op_done)

    def _reset(self):
        t = self._selected_tweak()
        if t is None:
            self.status.emit("warn", "Select a change first.")
            return
        if not self._confirm("Reset to Android default",
                             f"Set {t.title} back to the Android default value?\n\n"
                             f"Writes: {'; '.join(f'{ns}/{k} = {d}' for ns, k, _, d in t.settings)}"):
            return
        run_async(lambda: self.engine.reset_default(t), self._op_done)

    def _op_done(self, res, err):
        if err is not None:
            self.status.emit("err", f"Operation failed: {err}")
            return
        ok, msg = res
        self.status.emit("ok" if ok else "err", msg)
        self.changed.emit()
        self._reload()

    def _run_action(self):
        a = self._selected_action()
        if a is None:
            self.status.emit("warn", "Select an action first.")
            return
        if not self._confirm("Run action", f"{a.title}\n\n{a.purpose}\n\n{a.note}\n\nRun it now?"):
            return
        self.status.emit("info", f"Running {a.title}...")
        run_async(lambda: self.engine.run_action(a), self._action_done)

    def _action_done(self, res, err):
        if err is not None:
            self.status.emit("err", f"Action failed: {err}")
            return
        ok, msg = res
        self.status.emit("ok" if ok else "err", msg)

    def _snapshot(self):
        self.status.emit("info", "Saving a device snapshot...")
        run_async(lambda: self.engine.snapshot("manual"), self._snapshot_done)

    def _snapshot_done(self, path, err):
        if err is not None:
            self.status.emit("err", f"Snapshot failed: {err}")
            return
        self.snapshot_info.setText(f"Snapshot saved: {path}")
        self.status.emit("ok", "Snapshot saved for this device.")

    def _restore_snapshot(self):
        try:
            path = self.engine.latest_snapshot()
        except Exception as ex:
            self.status.emit("err", f"Could not read snapshots: {ex}")
            return
        if not path:
            QMessageBox.information(self, "No snapshot",
                                    "No snapshot exists for the selected device yet.")
            return
        if not self._confirm("Restore snapshot",
                             f"Restore every setting in this snapshot?\n\n{path}\n\n"
                             "Only values saved by this app are written, and only to this device."):
            return
        run_async(lambda: self.engine.restore_snapshot(path), self._op_done)

    def _restore_all(self):
        if not self._confirm("Restore everything",
                             "Revert every setting and app restriction this app changed on the "
                             "selected device?\n\nOnly values backed up from this device are restored."):
            return
        self.status.emit("info", "Restoring all changes...")
        run_async(lambda: self.engine.restore_all(), self._restore_all_done)

    def _restore_all_done(self, res, err):
        if err is not None:
            self.status.emit("err", f"Restore failed: {err}")
            return
        failed = [row for row in res if not row[1]]
        self.status.emit("ok" if not failed else "warn",
                         f"Restored {len(res) - len(failed)} item(s)"
                         + (f"; {len(failed)} need attention" if failed else ""))
        self.changed.emit()
        self._reload()
