"""Personalization regression: live theme, accent, font, sidebar, dashboard.

Every test runs offscreen, uses a throwaway data folder (never the user's
config) and mocked ADB. These prove behaviour, not native rendering.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox  # noqa: E402

from ui import theme  # noqa: E402
from ui import tokens as T  # noqa: E402
from ui.pages.dashboard import DashboardPage  # noqa: E402
from ui.pages.settings import SettingsPage  # noqa: E402

APP = QApplication.instance() or QApplication([])

SAMPLE = dict(batt_level=87, batt_temp=31.2, batt_status="Charging",
              thermal_status=1, psi_some10=0.5, cpu_pct=42.0, policies=[],
              ram_total=2_800_000, ram_avail=1_000_000, ram_used_pct=64.3,
              disk=(51_000_000, 30_000_000, 20_500_000), cores=[],
              zram_used=0, zram_size=0, cached_kb=0, swap_total=0, swap_free=0,
              psi_full10=0.0, zones=[], batt_mv=4000, cur_ma=100, powered=[])


def _adb():
    adb = MagicMock()
    adb.serial = "TEST123"
    adb.transport = "usb"
    adb.sh.return_value = MagicMock(out="", ok=False, rc=1)
    return adb


class PrefsCase(unittest.TestCase):
    """Isolated config folder + default theme for every test."""

    def setUp(self):
        self._old_env = os.environ.get("UACC_DATA_DIR")
        self.dir = tempfile.mkdtemp(prefix="uacc-prefs-")
        os.environ["UACC_DATA_DIR"] = self.dir
        # Theme changes restyle every live widget, so widgets from the previous
        # test must really die instead of piling up as deferred deletions.
        self._purge()
        theme.reset()
        self._windows = []

    @staticmethod
    def _purge():
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        APP.processEvents()

    def tearDown(self):
        for win in self._windows:
            try:
                win.mon.stop()
                win.close()
                win.deleteLater()
            except Exception:
                pass
        theme.reset()
        self._purge()
        if self._old_env is None:
            os.environ.pop("UACC_DATA_DIR", None)
        else:
            os.environ["UACC_DATA_DIR"] = self._old_env
        shutil.rmtree(self.dir, ignore_errors=True)

    # helpers
    def make_store(self):
        from core.store import Store
        return Store()

    def make_page(self, store=None):
        page = SettingsPage(store=store if store is not None else self.make_store())
        self.addCleanup(page.deleteLater)
        return page

    def make_window(self, store=None):
        from ui.main_window import MainWindow
        win = MainWindow(_adb(), store if store is not None else self.make_store())
        self._windows.append(win)
        return win

    def read_cfg(self):
        from pathlib import Path
        path = Path(self.dir) / "config.json"
        return json.loads(path.read_text(encoding="utf-8"))


class ThemeControlTests(PrefsCase):
    def test_theme_control_changes_palette_and_stylesheet(self):
        page = self.make_page()
        idx = page._theme_combo.findText("Light")
        page._theme_combo.setCurrentIndex(idx)

        self.assertEqual(T.BG, "#F5F7FA")
        self.assertEqual(T.SURFACE, "#FFFFFF")
        self.assertEqual(theme.current()["theme"], "Light")
        self.assertIn("#F5F7FA", APP.styleSheet())
        self.assertEqual(page._pill.text_value(), "Theme: Light")

    def test_theme_is_persisted(self):
        page = self.make_page()
        page._theme_combo.setCurrentIndex(page._theme_combo.findText("Darker"))
        self.assertEqual(self.read_cfg()["theme"], "Darker")
        self.assertEqual(self.make_store().cfg["theme"], "Darker")

    def test_theme_restored_on_startup(self):
        store = self.make_store()
        page = self.make_page(store)
        page._theme_combo.setCurrentIndex(page._theme_combo.findText("High contrast"))

        store2 = self.make_store()
        theme.apply_prefs(store2.cfg)
        self.assertEqual(theme.current()["theme"], "High contrast")
        self.assertEqual(T.BG, "#000000")

        win = self.make_window(store2)
        self.assertEqual(win.prefs["theme"], "High contrast")

    def test_accent_restored_on_startup(self):
        store = self.make_store()
        page = self.make_page(store)
        page._set_accent("#A78BFA")

        store2 = self.make_store()
        theme.apply_prefs(store2.cfg)
        self.assertEqual(T.ACCENT, "#A78BFA")
        self.assertIn("#A78BFA", APP.styleSheet())

    def test_font_restored_on_startup(self):
        store = self.make_store()
        page = self.make_page(store)
        page._font_combo.setCurrentIndex(3)      # X-Large = 15 px

        store2 = self.make_store()
        theme.apply_prefs(store2.cfg)
        self.assertEqual(T.FONT_PX, 15)
        self.assertIn("font-size: 15px", APP.styleSheet())

    def test_font_scales_existing_widget_stylesheets(self):
        label = QLabel("sample")
        label.setStyleSheet("color: #F1F5F9; font-size: 13px;")
        label.show()                                 # only live windows are retinted
        self.addCleanup(label.deleteLater)
        theme.apply_palette("Dark (default)")        # capture the base stylesheet
        theme.apply_palette("Light", "#0F84FF", 15)  # theme + font together
        self.assertIn("font-size: 15px", label.styleSheet())
        self.assertIn("#1A2332", label.styleSheet())  # light TEXT, not the old one

    def test_card_and_pill_retint_with_the_theme(self):
        from ui.components.card import Card
        from ui.components.pills import Pill
        card, pill = Card(), Pill("ok", "success")
        card.show()
        pill.show()
        self.addCleanup(card.deleteLater)
        self.addCleanup(pill.deleteLater)
        theme.apply_palette("Light")
        self.assertIn("#FFFFFF", card.styleSheet())
        self.assertIn(T.SUCCESS, pill.styleSheet())

    def test_pill_text_updates_on_every_control(self):
        page = self.make_page()
        page._set_accent("#22D3EE")
        self.assertEqual(page._pill.text_value(), "Accent: #22D3EE")
        page._on_font_changed(2)
        self.assertEqual(page._pill.text_value(), "Font size: 14px")


class SidebarControlTests(PrefsCase):
    def test_width_and_spacing_are_applied_and_persisted(self):
        win = self.make_window()
        page = win.settings_page

        page._sidebar_w_spin.setValue(240)
        self.assertEqual(win.side.width(), 240)
        self.assertEqual(win.side.rail_width, 240)

        page._spacing_combo.setCurrentIndex(2)      # Loose = 16
        self.assertEqual(win.side._nav_layout.spacing(), 16)

        cfg = self.read_cfg()
        self.assertEqual(cfg["sidebar_width"], 240)
        self.assertEqual(cfg["sidebar_spacing"], 16)

    def test_width_and_spacing_restored_by_a_new_window(self):
        win = self.make_window()
        win.settings_page._sidebar_w_spin.setValue(230)
        win.settings_page._spacing_combo.setCurrentIndex(0)   # Tight = 8

        store2 = self.make_store()
        win2 = self.make_window(store2)
        self.assertEqual(win2.side.width(), 230)
        self.assertEqual(win2.side._nav_layout.spacing(), 8)
        self.assertEqual(win2.settings_page._sidebar_w_spin.value(), 230)
        self.assertEqual(win2.settings_page._spacing_combo.currentIndex(), 0)

    def test_width_is_clamped(self):
        win = self.make_window()
        win.side.set_rail_width(10)
        self.assertEqual(win.side.width(), 120)
        win.side.set_rail_width(9999)
        self.assertEqual(win.side.width(), 300)


class DashboardPresetTests(PrefsCase):
    def test_presets_produce_different_geometry(self):
        page = DashboardPage()
        self.addCleanup(page.deleteLater)

        page.apply_preset("compact")
        compact = (page._outer.contentsMargins().left(), page._outer.spacing(),
                   page.card_battery.height(), page.card_battery.minimumHeight())
        page.apply_preset("balanced")
        balanced = (page._outer.contentsMargins().left(), page._outer.spacing(),
                    page.card_battery.height(), page.card_battery.minimumHeight())
        page.apply_preset("wide")
        wide = (page._outer.contentsMargins().left(), page._outer.spacing(),
                page.card_battery.height(), page.card_battery.minimumHeight())

        self.assertNotEqual(compact, balanced)
        self.assertNotEqual(balanced, wide)
        self.assertNotEqual(compact, wide)
        self.assertLess(compact[0], balanced[0])
        self.assertLess(balanced[0], wide[0])
        self.assertLess(compact[2], wide[2])

    def test_preset_from_settings_applies_to_the_window(self):
        win = self.make_window()
        win.settings_page._preset_combo.setCurrentIndex(2)   # Wide
        self.assertEqual(win.dash.preset, "wide")
        self.assertEqual(win.dash._outer.contentsMargins().left(), 46)
        self.assertEqual(self.read_cfg()["density"], "wide")

    def test_preset_restored_by_a_new_window(self):
        win = self.make_window()
        win.settings_page._preset_combo.setCurrentIndex(2)
        win2 = self.make_window(self.make_store())
        self.assertEqual(win2.dash.preset, "wide")
        self.assertEqual(win2.settings_page._preset_combo.currentIndex(), 2)

    def test_dashboard_data_survives_preset_changes(self):
        page = DashboardPage()
        self.addCleanup(page.deleteLater)
        page.set_link(True, "Connected: TEST123", "TEST123")
        page.update_sample(dict(SAMPLE))
        page.apply_preset("compact")
        page.apply_preset("wide")
        self.assertEqual(page.card_battery.value.text(), "87%")
        self.assertEqual(page.ring.score, 100)


class DashboardVisibilityTests(PrefsCase):
    def test_hidden_cards_disappear_and_return(self):
        win = self.make_window()
        page = win.settings_page

        page._card_checkboxes["battery"].setChecked(False)
        page._card_checkboxes["health"].setChecked(False)
        self.assertTrue(win.dash.card_battery.isHidden())
        self.assertTrue(win.dash.health_card.isHidden())
        self.assertFalse(win.dash.cpu_card.isHidden())
        self.assertFalse(win.dash._middle_row.isHidden())
        self.assertIn("battery", win.dash.hidden)

        page._card_checkboxes["battery"].setChecked(True)
        page._card_checkboxes["health"].setChecked(True)
        self.assertFalse(win.dash.card_battery.isHidden())
        self.assertFalse(win.dash.health_card.isHidden())

    def test_hiding_everything_empties_the_rows(self):
        page = DashboardPage()
        self.addCleanup(page.deleteLater)
        page.apply_visibility([key for _, key in theme.DASHBOARD_CARDS])
        self.assertTrue(page._metrics_row.isHidden())
        self.assertTrue(page._middle_row.isHidden())
        self.assertTrue(page._bottom_row.isHidden())
        page.apply_visibility([])
        self.assertFalse(page._metrics_row.isHidden())
        self.assertFalse(page._middle_row.isHidden())
        self.assertFalse(page._bottom_row.isHidden())

    def test_visibility_is_persisted_and_restored(self):
        win = self.make_window()
        win.settings_page._card_checkboxes["recent_activity"].setChecked(False)
        self.assertEqual(self.read_cfg()["dashboard_hidden"], ["recent_activity"])

        win2 = self.make_window(self.make_store())
        self.assertTrue(win2.dash.activity_card.isHidden())
        self.assertFalse(win2.settings_page._card_checkboxes["recent_activity"].isChecked())

    def test_restore_default_brings_all_cards_back(self):
        win = self.make_window()
        page = win.settings_page
        page._card_checkboxes["battery"].setChecked(False)
        page._card_checkboxes["quick_actions"].setChecked(False)
        page._preset_combo.setCurrentIndex(0)

        page._apply_restore_dashboard_default()

        self.assertTrue(all(cb.isChecked() for cb in page._card_checkboxes.values()))
        self.assertFalse(win.dash.card_battery.isHidden())
        self.assertFalse(win.dash.quick_card.isHidden())
        self.assertEqual(page._preset_combo.currentIndex(), 1)
        self.assertEqual(self.read_cfg()["dashboard_hidden"], [])
        self.assertEqual(self.read_cfg()["density"], "balanced")

    def test_restore_default_cancelled_changes_nothing(self):
        page = self.make_page()
        page._card_checkboxes["battery"].setChecked(False)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            page._restore_dashboard_default()
        self.assertFalse(page._card_checkboxes["battery"].isChecked())

    def test_restore_default_confirmed_resets(self):
        page = self.make_page()
        page._card_checkboxes["battery"].setChecked(False)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            page._restore_dashboard_default()
        self.assertTrue(page._card_checkboxes["battery"].isChecked())


class ResetAndConfigTests(PrefsCase):
    def test_reset_all_defaults_and_keeps_unrelated_keys(self):
        store = self.make_store()
        store.cfg["adb_path"] = "C:/adb.exe"
        store.cfg["future_key"] = {"keep": True}
        store.save_cfg()

        page = self.make_page(store)
        page._theme_combo.setCurrentIndex(page._theme_combo.findText("Light"))
        page._font_combo.setCurrentIndex(3)
        page._sidebar_w_spin.setValue(260)
        page._spacing_combo.setCurrentIndex(2)
        page._preset_combo.setCurrentIndex(2)
        page._card_checkboxes["battery"].setChecked(False)

        page._apply_reset_all()

        self.assertEqual(T.BG, "#0A0E17")
        self.assertEqual(T.FONT_PX, 13)
        self.assertEqual(page._theme_combo.currentText(), "Dark (default)")
        self.assertEqual(page._font_combo.currentIndex(), 1)
        self.assertEqual(page._sidebar_w_spin.value(), 199)
        self.assertEqual(page._spacing_combo.currentIndex(), 1)
        self.assertEqual(page._preset_combo.currentIndex(), 1)
        self.assertTrue(all(cb.isChecked() for cb in page._card_checkboxes.values()))

        cfg = self.read_cfg()
        self.assertEqual(cfg["theme"], "Dark (default)")
        self.assertEqual(cfg["accent"], "#0F84FF")
        self.assertEqual(cfg["font_size"], 13)
        self.assertEqual(cfg["dashboard_hidden"], [])
        self.assertEqual(cfg["adb_path"], "C:/adb.exe")
        self.assertEqual(cfg["future_key"], {"keep": True})

    def test_reset_all_cancelled_keeps_settings(self):
        page = self.make_page()
        page._theme_combo.setCurrentIndex(page._theme_combo.findText("Light"))
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            page._reset_all()
        self.assertEqual(theme.current()["theme"], "Light")
        self.assertEqual(page._theme_combo.currentText(), "Light")

    def test_reset_all_confirmed(self):
        page = self.make_page()
        page._theme_combo.setCurrentIndex(page._theme_combo.findText("Light"))
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            page._reset_all()
        self.assertEqual(theme.current()["theme"], "Dark (default)")
        self.assertEqual(T.BG, "#0A0E17")

    def test_malformed_config_falls_back_to_defaults(self):
        from pathlib import Path
        Path(self.dir, "config.json").write_text("{not json", encoding="utf-8")
        store = self.make_store()
        self.assertEqual(store.cfg, {})
        prefs = theme.normalize_prefs(store.cfg)
        self.assertEqual(prefs["theme"], "Dark (default)")
        self.assertEqual(prefs["accent"], "#0F84FF")
        page = self.make_page(store)
        self.assertEqual(page._theme_combo.currentText(), "Dark (default)")

    def test_non_dict_config_is_ignored(self):
        from pathlib import Path
        Path(self.dir, "config.json").write_text("[1, 2, 3]", encoding="utf-8")
        store = self.make_store()
        self.assertIsInstance(store.cfg, dict)
        store.cfg["theme"] = "Light"
        store.save_cfg()
        self.assertEqual(json.loads(Path(self.dir, "config.json").read_text())["theme"], "Light")

    def test_partial_and_malformed_values_use_defaults(self):
        from pathlib import Path
        Path(self.dir, "config.json").write_text(json.dumps({
            "theme": "Light",
            "font_size": "huge",
            "sidebar_width": 9999,
            "dashboard_hidden": ["battery", "nonsense", 42],
        }), encoding="utf-8")
        prefs = theme.normalize_prefs(self.make_store().cfg)
        self.assertEqual(prefs["theme"], "Light")
        self.assertEqual(prefs["font_size"], 13)
        self.assertEqual(prefs["sidebar_width"], 199)
        self.assertEqual(prefs["dashboard_hidden"], ["battery"])

    def test_unknown_keys_survive_setting_changes(self):
        store = self.make_store()
        store.cfg["unknown_setting"] = "keep me"
        store.save_cfg()
        page = self.make_page(store)
        page._set_accent("#3BD68B")
        cfg = self.read_cfg()
        self.assertEqual(cfg["unknown_setting"], "keep me")
        self.assertEqual(cfg["accent"], "#3BD68B")

    def test_repeated_changes_stay_consistent(self):
        page = self.make_page()
        names = ["Light", "Darker", "High contrast", "Dark (default)"]
        for i in range(4):
            page._theme_combo.setCurrentIndex(page._theme_combo.findText(names[i % 4]))
            page._set_accent(theme.ACCENT_COLORS[i % len(theme.ACCENT_COLORS)][1])
            page._font_combo.setCurrentIndex(i % len(theme.FONT_SIZES))
            page._preset_combo.setCurrentIndex(i % 3)
            page._sidebar_w_spin.setValue(200 + i)
            APP.processEvents()

        prefs = theme.normalize_prefs(self.read_cfg())
        self.assertEqual(prefs["theme"], page._theme_name)
        self.assertEqual(prefs["font_size"], page._font_size)
        self.assertEqual(prefs["density"], page._density)
        self.assertEqual(prefs["sidebar_width"], page._sidebar_w)
        self.assertEqual(theme.current()["theme"], page._theme_name)
        self.assertEqual(T.FONT_PX, page._font_size)


class RuntimeRegressionTests(PrefsCase):
    def test_navigation_after_theme_change(self):
        from ui.main_window import PAGE_TITLES
        win = self.make_window()
        win.settings_page._set_accent("#A78BFA")
        win.settings_page._theme_combo.setCurrentIndex(
            win.settings_page._theme_combo.findText("Light"))

        for route in PAGE_TITLES:
            with self.subTest(route=route):
                win.on_nav(route)
                self.assertEqual(win.current_key, route)
                self.assertEqual(win.stack.currentIndex(), win.page_index[route])
                self.assertEqual(win.header.title.text(), PAGE_TITLES[route][0])
                pixmap = win.stack.currentWidget().grab()
                self.assertFalse(pixmap.isNull())
        self.assertEqual(win.stack.count(), len(PAGE_TITLES))

    def test_dashboard_and_memory_data_after_theme_change(self):
        win = self.make_window()
        win.dash.set_link(True, "Connected: TEST123", "TEST123")
        win.dash.update_sample(dict(SAMPLE))
        win.on_nav("memory")
        win.memory_page.set_processes([(412.4, "com.example.app", 4242)])
        win.memory_page.set_sample(dict(SAMPLE))

        theme.apply_palette("Light", "#A78BFA", 14)

        self.assertEqual(win.dash.card_battery.value.text(), "87%")
        self.assertEqual(win.memory_page._proc_table.rowCount(), 1)
        self.assertEqual(win.memory_page._proc_table.item(0, 1).text(), "com.example.app")
        self.assertNotEqual(win.memory_page._summary_value.text(), "")

    def test_reports_and_legacy_pages_after_theme_change(self):
        from core.tweaks import TWEAKS
        win = self.make_window()
        win.store.add_history("apply", "perf", "old", "new", True, "detail")
        theme.apply_palette("Darker", "#22D3EE", 12)

        win.on_nav("reports")
        win.reports_page._refresh_history()
        self.assertGreaterEqual(win.reports_page._hist_table.rowCount(), 1)

        win.on_nav("safety")
        win.refresh_history()
        self.assertGreaterEqual(win.hist_table.rowCount(), 1)

        win.on_nav("opt")
        self.assertEqual(win.tw_table.rowCount(), len(TWEAKS))
        for route in ("hardware_dash", "perf", "audio", "caps"):
            win.on_nav(route)
            self.assertEqual(win.current_key, route)

    def test_sidebar_stays_single_settings_row_after_changes(self):
        win = self.make_window()
        for name in ("Light", "Darker", "Dark (default)"):
            win.settings_page._theme_combo.setCurrentIndex(
                win.settings_page._theme_combo.findText(name))
        rows = [i for i in win.side.order if i.key == "settings"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(win.page_index), 17)


if __name__ == "__main__":
    unittest.main()
