"""Settings and Personalization page.

Every control here changes the running application and is saved to the data
folder's config.json. Nothing on this page touches the phone.

- Appearance: theme preset, accent colour, base font size.
- Sidebar: rail width and row spacing.
- Dashboard: Compact / Balanced / Wide presets and per-card visibility.
- Data folders, restore-dashboard-default and reset-all-preferences, both
  behind a confirmation.

Values are sanitised on load (ui.theme.normalize_prefs), and saving merges into
the existing config so unrelated keys (adb_path, future settings) survive.
"""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLabel,
                               QMessageBox, QPushButton, QSpinBox, QVBoxLayout,
                               QWidget)

from .. import theme as THEME
from ..components.card import Card
from ..components.pills import Pill
# Re-exported for callers that imported the option lists from this page.
from ..theme import (ACCENT_COLORS, DASHBOARD_CARDS, DENSITIES, FONT_SIZES,
                     SIDE_SPACINGS, THEMES)


class SettingsPage(QWidget):
    """Personalization, appearance, sidebar, dashboard and persistence settings."""

    settings_changed = Signal()

    def __init__(self, parent=None, adb=None, store=None):
        super().__init__(parent)
        self.setObjectName("page")
        self._adb = adb
        self._store = store
        self._cfg = store.cfg if store is not None else {}

        prefs = THEME.normalize_prefs(self._cfg)
        self._theme_name = prefs["theme"]
        self._accent = prefs["accent"]
        self._font_size = prefs["font_size"]
        self._sidebar_w = prefs["sidebar_width"]
        self._sidebar_spacing = prefs["sidebar_spacing"]
        self._density = prefs["density"]
        self._dashboard_order = self._cfg.get("dashboard_order") if isinstance(self._cfg, dict) else None
        self._dashboard_hidden = set(prefs["dashboard_hidden"])

        self._pill = Pill("Ready", "muted")
        self._sidebar_pill = Pill("Ready", "muted")
        self._dashboard_pill = Pill("Ready", "muted")
        self._data_pill = Pill("Ready", "muted")
        self._reset_pill = Pill("Ready", "muted")
        self._status_pill = Pill("Ready", "muted")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.setSpacing(12)

        outer.addWidget(self._header())
        outer.addWidget(self._appearance_card())
        outer.addWidget(self._sidebar_card())
        outer.addWidget(self._dashboard_card())
        outer.addWidget(self._data_card())
        outer.addWidget(self._reset_card())
        outer.addWidget(self._status_card())
        outer.addStretch(1)

        self._sync_controls()
        self._connect_controls()
        self._apply_current_settings()

    # ------------------------------------------------------------ header
    def _header(self):
        card = Card(padding=(18, 14, 18, 14), spacing=6)
        title = QLabel("Settings & Personalization")
        title.setObjectName("cardTitle")
        sub = QLabel(
            "Appearance, sidebar layout, dashboard layout and personalization "
            "preferences. All settings are saved and survive restarts. "
            "Your data folder contents are never touched."
        )
        sub.setObjectName("sub")
        sub.setWordWrap(True)
        card.add(title)
        card.add(sub)
        return card

    # ------------------------------------------------------------ appearance
    def _appearance_card(self):
        card = Card(spacing=8)
        card_title = QLabel("Appearance")
        card_title.setObjectName("cardTitle")
        card.add(card_title)

        # Theme
        theme_row = QWidget()
        h = QHBoxLayout(theme_row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        h.addWidget(QLabel("Theme:"))
        self._theme_combo = QComboBox()
        self._theme_combo.addItems(list(THEMES.keys()))
        h.addWidget(self._theme_combo, 1)
        card.add(theme_row)

        # Accent
        accent_row = QWidget()
        h2 = QHBoxLayout(accent_row)
        h2.setContentsMargins(0, 0, 0, 0)
        h2.setSpacing(6)
        h2.addWidget(QLabel("Accent colour:"))
        self._accent_buttons = []
        for name, color in ACCENT_COLORS:
            btn = QPushButton(name)
            btn.setProperty("_uacc_keep_colors", True)   # always show its own swatch
            btn.setFixedSize(88, 30)
            btn.setStyleSheet(f"background: {color}; color: white; border: 1px solid {color};"
                              f" border-radius: 6px;")
            btn.clicked.connect(lambda checked=False, c=color: self._set_accent(c))
            self._accent_buttons.append(btn)
            h2.addWidget(btn)
        h2.addStretch(1)
        card.add(accent_row)

        # Font size
        font_row = QWidget()
        h3 = QHBoxLayout(font_row)
        h3.setContentsMargins(0, 0, 0, 0)
        h3.setSpacing(8)
        h3.addWidget(QLabel("Font size:"))
        self._font_combo = QComboBox()
        self._font_combo.addItems([f[0] for f in FONT_SIZES])
        h3.addWidget(self._font_combo, 1)
        card.add(font_row)

        # Live preview of the current appearance
        preview = QWidget()
        pv = QVBoxLayout(preview)
        pv.setContentsMargins(0, 0, 0, 0)
        pv.setSpacing(4)
        pv_lbl = QLabel("Preview:")
        pv_lbl.setObjectName("sub")
        self._preview_box = Card(padding=(10, 10, 10, 10), spacing=2)
        pv_title = QLabel("Preview card title")
        pv_title.setObjectName("cardTitle")
        self._preview_value = QLabel("—")
        self._preview_value.setObjectName("big")
        pv_sub = QLabel("Preview description text")
        pv_sub.setObjectName("sub")
        pv_sub.setWordWrap(True)
        self._preview_badge = Pill("Accent sample", "accent")
        for w in (pv_title, self._preview_value, pv_sub, self._preview_badge):
            self._preview_box.add(w)
        pv.addWidget(pv_lbl)
        pv.addWidget(self._preview_box)
        card.add(preview)

        card.add(self._pill)
        return card

    # ------------------------------------------------------------ sidebar
    def _sidebar_card(self):
        card = Card(spacing=8)
        card_title = QLabel("Sidebar")
        card_title.setObjectName("cardTitle")
        card.add(card_title)

        # Width
        width_row = QWidget()
        h = QHBoxLayout(width_row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        h.addWidget(QLabel("Width:"))
        self._sidebar_w_spin = QSpinBox()
        self._sidebar_w_spin.setRange(120, 300)
        self._sidebar_w_spin.setSingleStep(4)
        self._sidebar_w_spin.setSuffix(" px")
        h.addWidget(self._sidebar_w_spin)
        h.addStretch(1)
        card.add(width_row)

        # Spacing
        spacing_row = QWidget()
        h2 = QHBoxLayout(spacing_row)
        h2.setContentsMargins(0, 0, 0, 0)
        h2.setSpacing(8)
        h2.addWidget(QLabel("Spacing:"))
        self._spacing_combo = QComboBox()
        self._spacing_combo.addItems([f[0] for f in SIDE_SPACINGS])
        h2.addWidget(self._spacing_combo, 1)
        card.add(spacing_row)

        card.add(self._sidebar_pill)
        return card

    # ------------------------------------------------------------ dashboard
    def _dashboard_card(self):
        card = Card(spacing=8)
        card_title = QLabel("Dashboard layout")
        card_title.setObjectName("cardTitle")
        card.add(card_title)

        # Presets
        preset_row = QWidget()
        h = QHBoxLayout(preset_row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        h.addWidget(QLabel("Preset:"))
        self._preset_combo = QComboBox()
        self._preset_combo.addItems([f[0] for f in DENSITIES])
        h.addWidget(self._preset_combo, 1)
        card.add(preset_row)

        # Visible cards
        visible_row = QWidget()
        h2 = QHBoxLayout(visible_row)
        h2.setContentsMargins(0, 0, 0, 0)
        h2.setSpacing(8)
        h2.addWidget(QLabel("Visible cards:"))
        self._card_checkboxes = {}
        for label, key in DASHBOARD_CARDS:
            cb = QCheckBox(label)
            self._card_checkboxes[key] = cb
            h2.addWidget(cb)
        h2.addStretch(1)
        card.add(visible_row)

        # Restore default
        restore_row = QWidget()
        h3 = QHBoxLayout(restore_row)
        h3.setContentsMargins(0, 0, 0, 0)
        h3.setSpacing(8)
        self._restore_default_btn = QPushButton("Restore dashboard default layout")
        self._restore_default_btn.setObjectName("secondary")
        self._restore_default_btn.clicked.connect(self._restore_dashboard_default)
        h3.addWidget(self._restore_default_btn)
        h3.addStretch(1)
        card.add(restore_row)

        card.add(self._dashboard_pill)
        return card

    # ------------------------------------------------------------ data
    def _data_card(self):
        card = Card(spacing=8)
        card_title = QLabel("Data & folders")
        card_title.setObjectName("cardTitle")
        card.add(card_title)

        info_row = QWidget()
        h = QHBoxLayout(info_row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        h.addWidget(QLabel("Data folder:"))
        self._data_info = QLabel("—")
        self._data_info.setObjectName("sub")
        self._data_info.setWordWrap(True)
        h.addWidget(self._data_info, 1)
        card.add(info_row)

        report_row = QWidget()
        h2 = QHBoxLayout(report_row)
        h2.setContentsMargins(0, 0, 0, 0)
        h2.setSpacing(8)
        h2.addWidget(QLabel("Report folder:"))
        self._report_info = QLabel("—")
        self._report_info.setObjectName("sub")
        self._report_info.setWordWrap(True)
        h2.addWidget(self._report_info, 1)
        card.add(report_row)

        card.add(self._data_pill)
        return card

    # ------------------------------------------------------------ reset
    def _reset_card(self):
        card = Card(spacing=8)
        card_title = QLabel("Reset preferences")
        card_title.setObjectName("cardTitle")
        card.add(card_title)

        reset_row = QWidget()
        h = QHBoxLayout(reset_row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        self._reset_btn = QPushButton("Reset all preferences to defaults")
        self._reset_btn.setObjectName("danger")
        self._reset_btn.clicked.connect(self._reset_all)
        h.addWidget(self._reset_btn)
        h.addStretch(1)
        card.add(reset_row)

        card.add(self._reset_pill)
        return card

    # ------------------------------------------------------------ status
    def _status_card(self):
        card = Card(spacing=8)
        card_title = QLabel("Status")
        card_title.setObjectName("cardTitle")
        card.add(card_title)

        self._status_value = QLabel("Ready")
        self._status_value.setObjectName("big")
        self._status_detail = QLabel("Your preferences are saved in the data folder.")
        self._status_detail.setObjectName("sub")
        self._status_detail.setWordWrap(True)
        card.add(self._status_value)
        card.add(self._status_detail)
        card.add(self._status_pill)
        return card

    # ------------------------------------------------------------ wiring
    def _connect_controls(self):
        self._theme_combo.currentTextChanged.connect(self._on_theme_changed)
        self._font_combo.currentIndexChanged.connect(self._on_font_changed)
        self._sidebar_w_spin.valueChanged.connect(self._on_sidebar_width_changed)
        self._spacing_combo.currentIndexChanged.connect(self._on_spacing_changed)
        self._preset_combo.currentIndexChanged.connect(self._on_preset_changed)
        for cb in self._card_checkboxes.values():
            cb.stateChanged.connect(self._on_card_visibility_changed)

    def _sync_controls(self):
        """Copy the in-memory preferences into the controls without firing signals."""
        widgets = (self._theme_combo, self._font_combo, self._sidebar_w_spin,
                   self._spacing_combo, self._preset_combo, *self._card_checkboxes.values())
        for widget in widgets:
            widget.blockSignals(True)
        try:
            if self._theme_name in THEMES:
                self._theme_combo.setCurrentIndex(list(THEMES).index(self._theme_name))
            sizes = [size for _, size in FONT_SIZES]
            self._font_combo.setCurrentIndex(sizes.index(self._font_size)
                                             if self._font_size in sizes else 1)
            self._sidebar_w_spin.setValue(int(self._sidebar_w))
            spacings = [px for _, px in SIDE_SPACINGS]
            self._spacing_combo.setCurrentIndex(spacings.index(self._sidebar_spacing)
                                                if self._sidebar_spacing in spacings else 1)
            dens = [key for _, key in DENSITIES]
            self._preset_combo.setCurrentIndex(dens.index(self._density)
                                               if self._density in dens else 1)
            for key, cb in self._card_checkboxes.items():
                cb.setChecked(key not in self._dashboard_hidden)
        finally:
            for widget in widgets:
                widget.blockSignals(False)
        self._mark_accent_selection()

    def _mark_accent_selection(self):
        for (_, color), btn in zip(ACCENT_COLORS, self._accent_buttons):
            selected = color.upper() == self._accent.upper()
            border = "2px solid #F1F5F9" if selected else f"1px solid {color}"
            btn.setStyleSheet(f"background: {color}; color: white; border: {border};"
                              f" border-radius: 6px;")

    # ------------------------------------------------------------ persistence
    def _persist(self):
        """Merge the current preferences into the config and save it."""
        if self._store is None:
            return
        if not isinstance(self._store.cfg, dict):
            self._store.cfg = {}
        self._store.cfg.update({
            "theme": self._theme_name,
            "accent": self._accent,
            "font_size": self._font_size,
            "sidebar_width": self._sidebar_w,
            "sidebar_spacing": self._sidebar_spacing,
            "density": self._density,
            "dashboard_hidden": sorted(self._dashboard_hidden),
        })
        self._store.save_cfg()

    def _notify(self, text: str) -> None:
        self._status_detail.setText(text)
        self.settings_changed.emit()

    # ------------------------------------------------------------ state
    def _apply_current_settings(self):
        """Refresh the read-only information labels from the store."""
        self._data_info.setText(str(self._store.dir) if self._store else "Not available")
        self._report_info.setText(str(self._store.dir / "reports") if self._store else "Not available")

    def _on_theme_changed(self, name):
        if name not in THEMES:
            return
        self._theme_name = name
        self._persist()
        THEME.apply_palette(name, self._accent, self._font_size)
        self._pill.set_tone("success")
        self._pill.set_text(f"Theme: {name}")
        self._status_value.setText("Theme updated")
        self._notify(f"Applied the {name} theme with the current accent.")
        self._update_preview_badge()

    def _apply_font_size(self, size):
        """Apply and persist a base font size (kept for callers/tests)."""
        try:
            size = int(size)
        except (TypeError, ValueError):
            return
        self._font_size = max(10, min(20, size))
        self._persist()
        THEME.apply_palette(self._theme_name, self._accent, self._font_size)
        self._pill.set_tone("success")
        self._pill.set_text(f"Font size: {self._font_size}px")
        self._status_value.setText("Font size updated")
        self._notify(f"Applied {self._font_size}px as the base font size. "
                     "Text without an explicit size scales with it; the design's "
                     "captions and metric figures scale too.")
        self._update_preview_badge()

    def _on_font_changed(self, index):
        if not 0 <= index < len(FONT_SIZES):
            return
        self._apply_font_size(FONT_SIZES[index][1])

    def _set_accent(self, color):
        if not THEME.is_hex(color):
            return
        self._accent = color
        self._apply_accent(color)

    def _apply_accent(self, color):
        """Apply and persist an accent colour (kept for callers/tests)."""
        if not THEME.is_hex(color):
            return
        self._accent = color
        self._persist()
        THEME.apply_palette(self._theme_name, color, self._font_size)
        self._mark_accent_selection()
        self._pill.set_tone("success")
        self._pill.set_text(f"Accent: {color}")
        self._status_value.setText("Accent colour updated")
        self._notify(f"Applied {color} as the accent colour.")
        self._update_preview_badge()

    def _update_preview_badge(self):
        if hasattr(self, "_preview_badge"):
            self._preview_badge.set_tone("accent")
            self._preview_badge.set_text("Accent sample")

    def _on_sidebar_width_changed(self, value):
        self._sidebar_w = int(value)
        self._persist()
        self._sidebar_pill.set_tone("success")
        self._sidebar_pill.set_text(f"Width: {self._sidebar_w}px")
        self._status_value.setText("Sidebar width updated")
        self._notify(f"Sidebar width set to {self._sidebar_w}px and saved.")

    def _on_spacing_changed(self, index):
        if not 0 <= index < len(SIDE_SPACINGS):
            return
        label, px = SIDE_SPACINGS[index]
        self._sidebar_spacing = px
        self._persist()
        self._sidebar_pill.set_tone("success")
        self._sidebar_pill.set_text(f"Spacing: {label}")
        self._status_value.setText("Sidebar spacing updated")
        self._notify(f"Sidebar spacing set to {label.lower()} ({px}px) and saved.")

    def _on_preset_changed(self, index):
        keys = [key for _, key in DENSITIES]
        if not 0 <= index < len(keys):
            return
        self._density = keys[index]
        self._apply_dashboard_preset(self._density)

    def _apply_dashboard_preset(self, preset):
        """Persist and announce a dashboard preset (main window applies it)."""
        keys = [key for _, key in DENSITIES]
        self._density = preset if preset in keys else "balanced"
        self._persist()
        self._dashboard_pill.set_tone("success")
        self._dashboard_pill.set_text(f"Dashboard: {self._density}")
        self._status_value.setText("Dashboard preset applied")
        self._notify(f"Applied the {self._density} dashboard layout.")

    def _on_card_visibility_changed(self, state=None):
        """Recompute the hidden-card set from the checkboxes and save it."""
        self._dashboard_hidden = {key for key, cb in self._card_checkboxes.items()
                                  if not cb.isChecked()}
        self._persist()
        total = len(self._card_checkboxes)
        self._dashboard_pill.set_tone("success")
        self._dashboard_pill.set_text(f"Visible: {total - len(self._dashboard_hidden)} cards")
        self._status_value.setText("Card visibility updated")
        self._notify(f"{total - len(self._dashboard_hidden)} of {total} dashboard cards are visible.")

    # ------------------------------------------------------------ restore / reset
    def _restore_dashboard_default(self):
        """Restore dashboard layout with confirmation."""
        ret = QMessageBox.question(
            self, "Restore default dashboard",
            "Restore the dashboard to its default layout?\n\n"
            "This will:\n"
            "- Show all cards\n"
            "- Reset to the Balanced preset\n\n"
            "Your other preferences are kept.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        if ret != QMessageBox.Yes:
            return
        self._apply_restore_dashboard_default()

    def _apply_restore_dashboard_default(self):
        """The confirmed action: all cards visible, Balanced preset."""
        for _, key in DASHBOARD_CARDS:
            self._dashboard_hidden.discard(key)
        self._density = "balanced"
        self._sync_controls()
        self._persist()
        self._dashboard_pill.set_tone("success")
        self._dashboard_pill.set_text("Dashboard restored to default")
        self._status_value.setText("Dashboard restored")
        self._notify("Dashboard layout restored: all cards visible, Balanced preset.")
        return True

    def _reset_all(self):
        """Reset all preferences to defaults with confirmation."""
        ret = QMessageBox.question(
            self, "Reset all preferences",
            "Reset ALL preferences to their default values?\n\n"
            "This will:\n"
            "- Reset theme to Dark (default)\n"
            "- Reset accent to Blue\n"
            "- Reset font size to 13px\n"
            "- Reset sidebar width to 199px and spacing to Normal\n"
            "- Reset the dashboard to Balanced and show all cards\n\n"
            "Your data folder and other settings (such as the ADB path)\n"
            "will NOT be affected.\n\n"
            "This cannot be undone.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        if ret != QMessageBox.Yes:
            return
        self._apply_reset_all()

    def _apply_reset_all(self):
        """The confirmed action: defaults for preferences only, merged on save."""
        prefs = dict(THEME.DEFAULT_PREFS)
        self._theme_name = prefs["theme"]
        self._accent = prefs["accent"]
        self._font_size = prefs["font_size"]
        self._sidebar_w = prefs["sidebar_width"]
        self._sidebar_spacing = prefs["sidebar_spacing"]
        self._density = prefs["density"]
        self._dashboard_hidden = set(prefs["dashboard_hidden"])

        self._sync_controls()
        self._persist()
        THEME.apply_palette(self._theme_name, self._accent, self._font_size)

        self._pill.set_tone("success")
        self._pill.set_text("All preferences reset")
        self._sidebar_pill.set_tone("success")
        self._sidebar_pill.set_text("Reset: 199px, Normal")
        self._dashboard_pill.set_tone("success")
        self._dashboard_pill.set_text("Reset: Balanced, all cards")
        self._reset_pill.set_tone("success")
        self._reset_pill.set_text("Defaults restored")
        self._status_value.setText("Preferences reset")
        self._status_detail.setText("All appearance preferences are back at their defaults. "
                                    "Data folders and unrelated settings were left untouched.")
        self.settings_changed.emit()
        return True


def _register_page(main):
    """Register the Settings page in MainWindow (registration lives in main_window)."""
    pass
