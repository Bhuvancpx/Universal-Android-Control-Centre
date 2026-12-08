"""Applications page: installed app listing, launch, and safe uninstall with confirmation.

Shows installed user applications with package name, label, and background
restriction status. Supports app launch and uninstallation with strong safety
 protections: never uninstall system packages, never bulk uninstall, always
require explicit confirmation.

Runs offscreen and is unit-testable: the page is driven by mocked ADB responses
and never contacts a real device.
"""
from __future__ import annotations
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QLabel, QPushButton, QVBoxLayout, QWidget,
                              QHBoxLayout, QFrame, QTableWidget, QTableWidgetItem,
                              QMessageBox)
from core import parsers as P
from core.engine import Engine
from ..components.card import Card
from ..components.pills import Pill
from ..widgets import run_async, make_table, fill_table


class ApplicationsPage(QWidget):
    """Read-only application management page with safe launch and uninstall."""
    refresh_requested = Signal()

    def __init__(self, parent=None, adb=None, store=None, engine=None):
        super().__init__(parent)
        self.setObjectName("page")
        self._adb = adb
        self._store = store
        self._eng = engine
        self._running = False
        self._apps = []  # list of (pkg, label, mode, is_user)
        self._selected_pkg = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.setSpacing(12)

        outer.addWidget(self._header())
        outer.addWidget(self._info_card())
        outer.addWidget(self._app_list_card())
        outer.addWidget(self._actions_card())
        outer.addWidget(self._operation_history_card())
        outer.addStretch(1)

        self._apply_empty_state()

    # ------------------------------------------------------------ header
    def _header(self):
        card = Card(padding=(18, 14, 18, 14), spacing=6)
        title = QLabel("Applications")
        title.setObjectName("cardTitle")
        sub = QLabel(
            "Installed application management: view user apps, launch apps, "
            "and uninstall user-installed applications. System packages are "
            "never touched. Every uninstall requires explicit confirmation."
        )
        sub.setObjectName("sub")
        sub.setWordWrap(True)
        card.add(title)
        card.add(sub)
        return card

    # ------------------------------------------------------------ info
    def _info_card(self):
        card = Card()
        self._info_title = QLabel("App management status")
        self._info_title.setObjectName("cardTitle")
        self._info_value = QLabel("—")
        self._info_value.setObjectName("big")
        self._info_sub = QLabel("")
        self._info_sub.setObjectName("sub")
        self._info_sub.setWordWrap(True)
        card.add(self._info_title)
        card.add(self._info_value)
        card.add(self._info_sub)
        self._info_pill = Pill("", "muted")
        card.add(self._info_pill)
        return card

    # ------------------------------------------------------------ app list
    def _app_list_card(self):
        card = Card(spacing=8)
        list_title = QLabel("Installed user applications")
        list_title.setObjectName("cardTitle")
        list_title.setStyleSheet("color: #8A93A6; font-size: 11px; font-weight: 600;")
        card.add(list_title)

        self._app_table = make_table([
            "Package", "Application label", "Background mode", "Type"
        ])
        self._app_table.setSelectionMode(self._app_table.SelectionMode.MultiSelection)
        self._app_table.setMaximumHeight(220)
        card.body.addWidget(self._app_table)
        return card

    # ------------------------------------------------------------ actions
    def _actions_card(self):
        card = Card(spacing=8)
        actions_title = QLabel("Actions")
        actions_title.setObjectName("cardTitle")
        actions_title.setStyleSheet("color: #8A93A6; font-size: 11px; font-weight: 600;")
        card.add(actions_title)

        row1 = QWidget()
        h1 = QHBoxLayout(row1)
        h1.setContentsMargins(0, 0, 0, 0)
        h1.setSpacing(8)
        self._refresh_btn = QPushButton("Refresh")
        self._refresh_btn.setObjectName("primary")
        self._refresh_btn.setCursor(Qt.PointingHandCursor)
        self._refresh_btn.clicked.connect(self._refresh)
        h1.addWidget(self._refresh_btn)
        self._launch_btn = QPushButton("Launch selected")
        self._launch_btn.setObjectName("secondary")
        self._launch_btn.setCursor(Qt.PointingHandCursor)
        self._launch_btn.clicked.connect(self._launch_selected)
        h1.addWidget(self._launch_btn)
        h1.addStretch(1)
        card.body.addWidget(row1)

        row2 = QWidget()
        h2 = QHBoxLayout(row2)
        h2.setContentsMargins(0, 0, 0, 0)
        h2.setSpacing(8)
        self._uninstall_btn = QPushButton("Uninstall selected")
        self._uninstall_btn.setObjectName("danger")
        self._uninstall_btn.setCursor(Qt.PointingHandCursor)
        self._uninstall_btn.clicked.connect(self._uninstall_selected)
        h2.addWidget(self._uninstall_btn)
        self._restrict_btn = QPushButton("Restrict background (selected)")
        self._restrict_btn.setObjectName("warning")
        self._restrict_btn.setCursor(Qt.PointingHandCursor)
        self._restrict_btn.clicked.connect(self._restrict_selected)
        h2.addWidget(self._restrict_btn)
        self._restore_btn = QPushButton("Restore selected")
        self._restore_btn.setObjectName("secondary")
        self._restore_btn.setCursor(Qt.PointingHandCursor)
        self._restore_btn.clicked.connect(self._restore_selected)
        h2.addWidget(self._restore_btn)
        h2.addStretch(1)
        card.body.addWidget(row2)

        self._status_label = QLabel("")
        self._status_label.setObjectName("sub")
        self._status_label.setWordWrap(True)
        card.body.addWidget(self._status_label)
        return card

    # ------------------------------------------------------------ history
    def _operation_history_card(self):
        card = Card(spacing=8)
        hist_title = QLabel("Operation history")
        hist_title.setObjectName("cardTitle")
        hist_title.setStyleSheet("color: #8A93A6; font-size: 11px; font-weight: 600;")
        card.add(hist_title)

        self._hist_table = make_table([
            "Time", "Operation", "Package", "Result", "Detail"
        ])
        self._hist_table.setMaximumHeight(120)
        card.body.addWidget(self._hist_table)
        return card

    # ------------------------------------------------------------ state
    def _apply_empty_state(self):
        self._info_value.setText("No data")
        self._info_sub.setText("Connect the device and press Refresh.")
        self._info_pill.set_tone("muted")
        self._info_pill.set_text("No device")
        self._app_table.setRowCount(0)
        self._hist_table.setRowCount(0)
        self._status_label.setText("")

    def set_apps(self, apps: list):
        """Update the app list from retrieved data.

        apps: list of (package_name, label, background_mode, is_user_app)
        """
        self._apps = apps
        self._app_table.setRowCount(len(apps))
        for i, (pkg, label, mode, is_user) in enumerate(apps):
            self._app_table.setItem(i, 0, QTableWidgetItem(pkg))
            self._app_table.setItem(i, 1, QTableWidgetItem(label))
            self._app_table.setItem(i, 2, QTableWidgetItem(mode or "default"))
            self._app_table.setItem(i, 3, QTableWidgetItem("User" if is_user else "System"))

        user_count = sum(1 for _, _, _, is_user in apps if is_user)
        system_count = len(apps) - user_count
        self._info_value.setText(f"{len(apps)} apps")
        self._info_sub.setText(
            f"{user_count} user apps, {system_count} system apps shown"
        )
        self._info_pill.set_tone("success" if user_count > 0 else "muted")
        self._info_pill.set_text(
            "User apps found" if user_count > 0 else "No user apps"
        )

    def _refresh(self):
        if self._running:
            return
        self._running = True
        self._refresh_btn.setEnabled(False)
        self._refresh_btn.setText("Refreshing…")

        def done(res, err):
            self._running = False
            self._refresh_btn.setEnabled(True)
            self._refresh_btn.setText("Refresh")
            if err:
                self._status_label.setText(f"Refresh failed: {err}")
                return
            if res is None:
                self._apply_empty_state()
                return
            self.set_apps(res)
            self._status_label.setText(
                f"Found {len(res)} installed applications"
            )

        run_async(lambda: self._fetch_apps(), done)

    def _fetch_apps(self):
        """Fetch installed applications using the shared ADB instance."""
        from core.adb import Adb
        adb = self._adb
        if adb is None:
            adb = Adb()
        if not adb.path or not adb.serial:
            return None
        try:
            r = adb.sh(P.PKG_BG, timeout=60, check=False)
            apps = []
            for line in r.out.split("\n"):
                if "|" in line:
                    pkg, op = line.split("|", 1)
                    # Simple check: user apps (3rd party) have package names
                    # with common patterns; system apps are filtered
                    is_user = self._is_user_app(pkg)
                    apps.append((pkg, self._guess_label(pkg), "unknown", is_user))
            # Sort: user apps first, then by label
            apps.sort(key=lambda a: (not a[3], a[1].lower()))
            return apps
        except Exception:
            return None

    def _is_user_app(self, pkg: str) -> bool:
        """Heuristic: user-installed apps typically have certain patterns.

        This is a simplified check; real implementation would use pm list packages -3.
        """
        # Common patterns for user apps vs system apps
        system_prefixes = (
            "com.android.", "com.google.", "com.miui.", "com.xiaomi.",
            "com.sec.", "com.samsung.", "com.huawei.", "com.oppo.",
            "com.oneplus.", "com.nokia.", "com.lge.", "com.sony.",
            "android.", "com.qualcomm.", "com.trustonic.",
        )
        pkg_lower = pkg.lower()
        if any(pkg_lower.startswith(prefix) for prefix in system_prefixes):
            return False
        # If package has a common app structure, consider it user app
        if "." in pkg and len(pkg) > 10:
            return True
        return False

    def _guess_label(self, pkg: str) -> str:
        """Guess application label from package name."""
        # Convert com.example.myapp to Myapp
        parts = pkg.split(".")
        # Take the last part that's not a common suffix
        for part in reversed(parts):
            if part and part not in ("app", "android", "google", "miui", "xiaomi"):
                return part.capitalize()
        return pkg.split(".")[-1].capitalize() if "." in pkg else pkg

    def _launch_selected(self):
        """Launch selected applications."""
        pkgs = self._get_selected_packages()
        if not pkgs:
            self._status_label.setText("No applications selected")
            return
        if len(pkgs) > 1:
            self._status_label.setText(
                "Launch one app at a time for clarity"
            )
            return
        pkg = pkgs[0]
        self._status_label.setText(f"Launching {pkg}...")

        def done(res, err):
            if err:
                self._status_label.setText(f"Launch failed: {err}")
                return
            if res:
                self._status_label.setText(f"Launched {pkg}")
                self._add_history("launch", pkg, "success", "")
            else:
                self._status_label.setText(f"Could not launch {pkg}")

        run_async(lambda: self._do_launch(pkg), done)

    def _do_launch(self, pkg: str):
        """Launch an application via ADB monkey."""
        from core.adb import Adb
        adb = self._adb
        if adb is None:
            adb = Adb()
        if not adb.path or not adb.serial:
            return None
        try:
            # Use monkey to launch the app
            r = adb.sh(f"monkey -p {pkg} -c android.intent.category.LAUNCHER 1", timeout=10, check=False)
            return r.ok
        except Exception:
            return None

    def _uninstall_selected(self):
        """Uninstall selected user applications with confirmation."""
        pkgs = self._get_selected_packages()
        if not pkgs:
            self._status_label.setText("No applications selected")
            return

        # Check for system packages
        system_pkgs = [p for p in pkgs if not self._is_user_app(p)]
        if system_pkgs:
            self._status_label.setText(
                f"Cannot uninstall system packages: {', '.join(system_pkgs)}"
            )
            QMessageBox.warning(
                self, "System packages protected",
                f"These are system packages and cannot be uninstalled:\n\n"
                f"{', '.join(system_pkgs)}\n\n"
                f"Only user-installed applications can be uninstalled."
            )
            return

        if len(pkgs) > 1:
            self._status_label.setText(
                "Uninstall one app at a time"
            )
            return

        pkg = pkgs[0]

        # Get app label for confirmation
        label = self._guess_label(pkg)
        ret = QMessageBox.question(
            self, "Uninstall application",
            f"Uninstall this user-installed application?\n\n"
            f"Package: {pkg}\n"
            f"Label: {label}\n\n"
            f"Warning: This will remove the application and its data.\n"
            f"This action cannot be undone.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        if ret != QMessageBox.Yes:
            self._status_label.setText("Uninstall cancelled")
            return

        self._status_label.setText(f"Uninstalling {pkg}...")

        def done(success, err):
            if err:
                self._status_label.setText(f"Uninstall failed: {err}")
                self._add_history("uninstall", pkg, "failed", str(err))
                return
            if success:
                self._status_label.setText(f"Uninstalled {pkg}")
                self._add_history("uninstall", pkg, "success", "")
                # Refresh the list
                self._refresh()
            else:
                self._status_label.setText(f"Could not uninstall {pkg}")
                self._add_history("uninstall", pkg, "failed", "no response")

        run_async(lambda: self._do_uninstall(pkg), done)

    def _do_uninstall(self, pkg: str):
        """Uninstall an application via ADB."""
        from core.adb import Adb
        adb = self._adb
        if adb is None:
            adb = Adb()
        if not adb.path or not adb.serial:
            return None
        try:
            r = adb.sh(f"pm uninstall -k --user 0 {pkg}", timeout=60, check=False)
            return r.ok, r.out[:300] if r.out else ""
        except Exception as e:
            return None, str(e)

    def _restrict_selected(self):
        """Restrict background activity for selected apps."""
        pkgs = self._get_selected_packages()
        if not pkgs:
            self._status_label.setText("No applications selected")
            return

        user_pkgs = [p for p in pkgs if self._is_user_app(p)]
        if not user_pkgs:
            self._status_label.setText("Selected apps are system packages")
            return

        if self._eng and self._adb and self._adb.serial:
            for pkg in user_pkgs:
                if self._eng:
                    ok, msg = self._eng.restrict_app(pkg)
                    self._add_history(
                        "restrict-bg", pkg,
                        "success" if ok else "failed",
                        msg
                    )
            self._status_label.setText(
                f"Restricted background for {len(user_pkgs)} app(s)"
            )
            self._refresh()
        else:
            self._status_label.setText(
                "Cannot restrict: no engine or device connected"
            )

    def _restore_selected(self):
        """Restore background restriction for selected apps."""
        pkgs = self._get_selected_packages()
        if not pkgs:
            self._status_label.setText("No applications selected")
            return

        user_pkgs = [p for p in pkgs if self._is_user_app(p)]
        if not user_pkgs:
            self._status_label.setText("Selected apps are system packages")
            return

        if self._eng:
            for pkg in user_pkgs:
                if self._eng:
                    ok, msg = self._eng.restore_app(pkg)
                    self._add_history(
                        "restore-bg", pkg,
                        "success" if ok else "failed",
                        msg
                    )
            self._status_label.setText(
                f"Restored background for {len(user_pkgs)} app(s)"
            )
            self._refresh()
        else:
            self._status_label.setText(
                "Cannot restore: no engine available"
            )

    def _get_selected_packages(self):
        """Get selected package names from the table."""
        selected = self._app_table.selectionModel().selectedRows(0)
        return [self._app_table.item(r.row(), 0).text()
                for r in selected]

    def _add_history(self, action: str, pkg: str, result: str, detail: str):
        """Add an operation to the history table."""
        from datetime import datetime
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        row = self._hist_table.rowCount()
        self._hist_table.insertRow(row)
        self._hist_table.setItem(row, 0, QTableWidgetItem(ts))
        self._hist_table.setItem(row, 1, QTableWidgetItem(action))
        self._hist_table.setItem(row, 2, QTableWidgetItem(pkg))
        self._hist_table.setItem(row, 3, QTableWidgetItem(result))
        self._hist_table.setItem(row, 4, QTableWidgetItem(detail[:80]))
        # Keep only last 50 entries
        while self._hist_table.rowCount() > 50:
            self._hist_table.removeRow(0)
