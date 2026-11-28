"""App management: inventory, details, permissions and guarded operations."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QGridLayout, QLineEdit, QMessageBox, QWidget

from ..widgets import (Badge, Card, ResponsiveSplitter, button, fill_table, hbox, label, make_table,
                       run_async, scrollable, vbox)


class AppsPage(QWidget):
    status = Signal(str, str)

    def __init__(self, app_manager, parent=None):
        super().__init__(parent)
        self.mgr = app_manager
        self._apps = []
        self._shown = []

        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter by package or name...")
        self.search.textChanged.connect(lambda _t: self._render())
        self.kind = QComboBox()
        for text in ("User apps", "System apps", "All apps"):
            self.kind.addItem(text)
        self.kind.setCurrentIndex(0)
        self.kind.currentIndexChanged.connect(lambda _i: self._render())
        self.refresh_btn = button("Refresh app list", self.refresh, "primary")
        self.badge = Badge("not loaded", "muted")

        top = hbox(self.search, self.kind, self.badge, None, self.refresh_btn)

        self.table = make_table(["Package", "Type", "State", "Version"])
        self.table.itemSelectionChanged.connect(self._selected)
        table_card = Card("Installed applications")
        table_card.add(self.table, 1)

        self.d_title = label("Select an app", "h2")
        self.d_meta = label("", "note")
        self.d_info = label("", "mono")
        self.d_perms = label("", "note")
        self.d_actions = label("", "note")
        detail = Card("App details")
        detail.add(self.d_title)
        detail.add(self.d_meta)
        detail.add(self.d_info)
        detail.add(self.d_perms)
        detail.add(self.d_actions)
        detail.add_stretch()

        self.launch_btn = button("Launch", lambda: self._op("launch"))
        self.disable_btn = button("Disable (user apps)", lambda: self._op("disable"))
        self.enable_btn = button("Enable", lambda: self._op("enable"))
        self.restrict_btn = button("Restrict background", lambda: self._op("restrict"), "ghost")
        self.unrestrict_btn = button("Restore background", lambda: self._op("unrestrict"), "ghost")
        self.info_btn = button("Load permissions/size", lambda: self._op("details"), "ghost")
        self.uninstall_btn = button("Uninstall...", lambda: self._op("uninstall"), "danger")

        # A grid keeps the control row usable at the minimum window width.
        controls = QGridLayout()
        controls.setHorizontalSpacing(8)
        controls.setVerticalSpacing(8)
        for i, btn in enumerate((self.launch_btn, self.disable_btn, self.enable_btn, self.restrict_btn,
                                 self.unrestrict_btn, self.info_btn, self.uninstall_btn)):
            controls.addWidget(btn, i // 4, i % 4)
        controls.setColumnStretch(4, 1)

        split = ResponsiveSplitter((620, 420), threshold=900)
        split.addWidget(table_card)
        split.addWidget(scrollable(detail))

        self.note = label(
            "Disabling or uninstalling is refused for system apps: `pm disable-user` on a system "
            "package can break the device, and root is never used. Background restriction uses "
            "appops RUN_ANY_IN_BACKGROUND with a backup and read-back.", "note")
        content = QWidget()
        root = vbox(top, split, controls, self.note, margins=(22, 18, 22, 18), spacing=12)
        root.setStretch(1, 1)
        content.setLayout(root)
        outer = vbox(margins=(0, 0, 0, 0))
        outer.addWidget(scrollable(content))
        self.setLayout(outer)

    # -------------------------------------------------------------- listing
    def refresh(self):
        self.badge.set_tone("info", "loading...")
        run_async(self.mgr.list_apps, self._loaded)

    def _loaded(self, apps, err):
        if err is not None:
            self.badge.set_tone("bad", "failed")
            self.status.emit("err", f"Could not list apps: {err}")
            return
        self._apps = list(apps or [])
        self.badge.set_tone("ok", f"{len(self._apps)} packages")
        self.status.emit("ok", f"{len(self._apps)} packages listed.")
        self._render()

    def _render(self):
        want = self.kind.currentText()
        text = (self.search.text() or "").lower()
        rows, shown = [], []
        for app in self._apps:
            if want == "User apps" and app.system:
                continue
            if want == "System apps" and not app.system:
                continue
            if text and text not in app.package.lower() and text not in (app.label or "").lower():
                continue
            rows.append([app.package, app.kind, "Enabled" if app.enabled else "Disabled",
                         app.version_name or "-"])
            shown.append(app)
        fill_table(self.table, rows or [["-", "-", "No packages match", "-"]])
        self._shown = shown

    def _current(self):
        row = self.table.currentRow()
        return self._shown[row] if 0 <= row < len(self._shown) else None

    def _selected(self):
        app = self._current()
        if app is None:
            return
        self.d_title.setText(app.package)
        self.d_meta.setText(f"{app.kind} app · {'enabled' if app.enabled else 'disabled'}")
        bits = [
            f"version {app.version_name or 'not loaded'}",
            f"target SDK {app.target_sdk or 'not loaded'}",
            f"data dir {app.data_dir or 'not loaded'}",
            f"installed {app.first_install or 'not reported'}",
            f"updated {app.last_update or 'not reported'}",
            f"background appop {app.background or 'not read'}",
        ]
        if app.size_bytes is not None:
            bits.append(f"size {app.size_bytes / 1024 ** 2:.1f} MB")
        elif app.size_note:
            bits.append(f"size not obtainable: {app.size_note}")
        self.d_info.setText("\n".join(bits))
        self.d_perms.setText(f"{len(app.permissions)} requested permissions"
                             + (": " + ", ".join(app.permissions[:12]) if app.permissions else ""))
        self.d_actions.setText("Select an operation below. Every change is verified by reading it back.")
        self.uninstall_btn.setEnabled(not app.system)

    # ------------------------------------------------------------ operations
    def _op(self, kind: str):
        app = self._current()
        if app is None:
            self.status.emit("warn", "Select an app first.")
            return
        if kind == "uninstall":
            if app.system:
                QMessageBox.warning(self, "Refused", "System apps cannot be uninstalled without root.")
                return
            if not self._confirm("Uninstall app",
                                 f"Uninstall {app.package}?\n\nApp data is removed. This cannot be undone "
                                 "from this tool (the APK would have to be installed again)."):
                return
            self._run(lambda: self.mgr.uninstall(app.package), f"Uninstalling {app.package}...")
        elif kind == "disable":
            if app.system:
                QMessageBox.warning(self, "Refused",
                                    "Only user-installed apps can be disabled without root. "
                                    "Disabling a system package can break the device.")
                return
            if not self._confirm("Disable app",
                                 f"Disable {app.package}?\n\nThe app stops running and disappears from the "
                                 "launcher until enabled again. Reversible with 'Enable'."):
                return
            self._run(lambda: self.mgr.set_enabled(app.package, False), f"Disabling {app.package}...")
        elif kind == "enable":
            self._run(lambda: self.mgr.set_enabled(app.package, True), f"Enabling {app.package}...")
        elif kind == "restrict":
            if not self._confirm("Restrict background activity",
                                 f"Set RUN_ANY_IN_BACKGROUND to 'ignore' for {app.package}?\n\n"
                                 "The app can no longer run in the background (notifications may be delayed). "
                                 "The previous value is backed up and 'Restore background' reverts it."):
                return
            self._run(lambda: self.mgr.restrict_background(app.package), "Restricting background...")
        elif kind == "unrestrict":
            self._run(lambda: self.mgr.restore_background(app.package), "Restoring background...")
        elif kind == "details":
            self._run(lambda: self._load_details(app), f"Reading details for {app.package}...")
        elif kind == "launch":
            self._run(lambda: self.mgr.launch(app.package), f"Launching {app.package}...")

    def _load_details(self, app):
        detail = self.mgr.details(app.package)
        perms = self.mgr.permissions(app.package)
        size, note = self.mgr.size_of(app.package)
        if detail is not None:
            app.version_name = detail.version_name
            app.version_code = detail.version_code
            app.data_dir = detail.data_dir
            app.first_install = detail.first_install
            app.last_update = detail.last_update
            app.target_sdk = detail.target_sdk
            app.background = detail.background
            app.permissions = detail.permissions or perms
            app.enabled = detail.enabled
        if size is not None:
            app.size_bytes, app.size_note = size, note
        else:
            app.size_bytes, app.size_note = None, note
        return app

    def _confirm(self, title: str, text: str) -> bool:
        res = QMessageBox.question(self, title, text,
                                   QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                   QMessageBox.StandardButton.No)
        return res == QMessageBox.StandardButton.Yes

    def _run(self, fn, message: str):
        self.status.emit("info", message)
        run_async(fn, self._done)

    def _done(self, res, err):
        if err is not None:
            self.status.emit("err", f"Operation failed: {err}")
            return
        ok, msg = res
        self.status.emit("ok" if ok else "err", msg)
        self._selected()
        if ok:
            self.refresh()
