"""Runtime theme engine.

`ui.tokens` holds the verified palette and `ui.theme` makes it live: a preset
theme, an accent colour and a base font size can be applied while the app is
running, without rebuilding the pages.

The mechanism is deliberately simple so the existing pages did not have to be
rewritten:

1. Palette values are written back into `ui.tokens`, which every painter reads
   at paint time (sidebar rows, rings, sparklines, icon tiles).
2. The application stylesheet is regenerated from those tokens.
3. Every widget stylesheet is re-derived from its *design-time* stylesheet:
   palette hexes are translated to the current palette and px font sizes are
   scaled by the current base-font ratio. A widget that restyles itself later
   is picked up on the next pass (its stylesheet no longer matches the one we
   wrote, so it becomes the new base).
4. Custom-painted widgets expose `retint()`; every widget is then asked to
   update so its paint pass uses the new tokens.

Colours that are not part of the palette (semantic state colours inside a page,
chart tints) are left alone - they are either semantic or intentionally outside
the token set. A widget can opt out completely with the dynamic property
`_uacc_keep_colors` (the accent swatch buttons do: they must always show their
own colour, not the active accent).

`STYLE` keeps its old contract: it is the stylesheet for the current palette.
"""
from __future__ import annotations

import re

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QWidget

from . import tokens as T

# ---------------------------------------------------------------- palettes
# figma-derived midnight palette is the default; the other presets only remap
# the same token names so every widget keeps working in each theme.
THEMES = {
    "Dark (default)": {"bg": "#0A0E17", "surface": "#111827", "sidebar": "#0C111C",
                       "text": "#F1F5F9", "muted": "#8A93A6", "accent": "#0F84FF",
                       "hover": "#3B99FF", "success": "#3BD68B", "danger": "#F26D6D",
                       "warning": "#F2B44B", "info": "#6EA8FF", "border": "#1C2739",
                       "track": "#1B2436", "nav_active": "#102B49", "field": "#0F1622"},
    "Darker": {"bg": "#050810", "surface": "#0A1019", "sidebar": "#070B12",
               "text": "#F0F4F8", "muted": "#7A8498", "accent": "#0F84FF",
               "hover": "#3B99FF", "success": "#3BD68B", "danger": "#F26D6D",
               "warning": "#F2B44B", "info": "#6EA8FF", "border": "#141E2B",
               "track": "#101825", "nav_active": "#0D2138", "field": "#0A1019"},
    "Light": {"bg": "#F5F7FA", "surface": "#FFFFFF", "sidebar": "#E8ECF1",
              "text": "#1A2332", "muted": "#5A6478", "accent": "#0F84FF",
              "hover": "#C5D6F0", "success": "#2E8B57", "danger": "#C53030",
              "warning": "#D4880F", "info": "#2B6CB0", "border": "#D1D8E0",
              "track": "#E2E8F0", "nav_active": "#E2E8F0", "field": "#FAFBFC"},
    "High contrast": {"bg": "#000000", "surface": "#1A1A1A", "sidebar": "#000000",
                      "text": "#FFFFFF", "muted": "#AAAAAA", "accent": "#00FF00",
                      "hover": "#00CC00", "success": "#00FF00", "danger": "#FF0000",
                      "warning": "#FFFF00", "info": "#00FFFF", "border": "#444444",
                      "track": "#333333", "nav_active": "#003300", "field": "#1A1A1A"},
}

ACCENT_COLORS = [
    ("Blue (default)", "#0F84FF"),
    ("Green", "#3BD68B"),
    ("Purple", "#A78BFA"),
    ("Orange", "#F2B44B"),
    ("Red", "#F26D6D"),
    ("Cyan", "#22D3EE"),
    ("Pink", "#F472B6"),
]

FONT_SIZES = [
    ("Small", 12),
    ("Medium (default)", 13),
    ("Large", 14),
    ("X-Large", 15),
]

DENSITIES = [
    ("Compact", "compact"),
    ("Balanced (default)", "balanced"),
    ("Wide", "wide"),
]

SIDE_SPACINGS = [
    ("Tight", 8),
    ("Normal (default)", 12),
    ("Loose", 16),
]

DASHBOARD_CARDS = [
    ("Battery", "battery"),
    ("Memory", "memory"),
    ("Storage", "storage"),
    ("Connection", "connection"),
    ("Health overview", "health"),
    ("CPU activity", "cpu"),
    ("Network (ADB session)", "network"),
    ("Quick actions", "quick_actions"),
    ("Recent activity", "recent_activity"),
]

CARD_KEYS = tuple(key for _, key in DASHBOARD_CARDS)

DEFAULT_THEME = "Dark (default)"
DEFAULT_ACCENT = "#0F84FF"
DEFAULT_FONT_PX = 13
DEFAULT_SIDEBAR_W = T.SIDEBAR_W
DEFAULT_SIDEBAR_SPACING = 12
DEFAULT_DENSITY = "balanced"

DEFAULT_PREFS = {
    "theme": DEFAULT_THEME,
    "accent": DEFAULT_ACCENT,
    "font_size": DEFAULT_FONT_PX,
    "sidebar_width": DEFAULT_SIDEBAR_W,
    "sidebar_spacing": DEFAULT_SIDEBAR_SPACING,
    "density": DEFAULT_DENSITY,
    "dashboard_hidden": [],
}

# token attribute name for each palette key
_PALETTE_ATTRS = {
    "BG": "bg", "SURFACE": "surface", "SIDEBAR": "sidebar", "TEXT": "text",
    "MUTED": "muted", "ACCENT": "accent", "HOVER": "hover", "SUCCESS": "success",
    "DANGER": "danger", "WARNING": "warning", "INFO": "info", "BORDER": "border",
    "TRACK": "track", "NAV_ACTIVE": "nav_active", "FIELD": "field",
}

# The design-time palette. Widget stylesheets captured at any later point are
# translated from these values to the active palette, so switching back and
# forth never drifts.
_BASELINE = {attr: getattr(T, attr) for attr in _PALETTE_ATTRS}
_BASELINE_FONT = T.FONT_PX

_state = {"theme": DEFAULT_THEME, "accent": DEFAULT_ACCENT, "font_px": DEFAULT_FONT_PX}

_HEX_RE = re.compile(r"#[0-9A-Fa-f]{6}\b")
_FONT_RE = re.compile(r"font-size:\s*(\d+)px")
_HEX_ONLY_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


class _ThemeBus(QObject):
    """Notifies listeners (the main window) that the palette was re-applied."""

    changed = Signal()


bus = _ThemeBus()


# ------------------------------------------------------------------ helpers
def is_hex(value) -> bool:
    return isinstance(value, str) and bool(_HEX_ONLY_RE.match(value.strip()))


def palette_for(theme_name: str | None, accent: str | None = None) -> dict:
    """Token values for a preset, with the chosen accent applied over it."""
    pal = dict(THEMES.get(theme_name or DEFAULT_THEME, THEMES[DEFAULT_THEME]))
    if is_hex(accent):
        pal["accent"] = accent.strip()
    return pal


def normalize_prefs(raw) -> dict:
    """Sanitise a config dict into the preferences this app understands.

    Unknown keys are ignored here (the store keeps them untouched) and malformed
    or missing values fall back to the defaults instead of raising.
    """
    raw = raw if isinstance(raw, dict) else {}

    theme = raw.get("theme")
    if theme not in THEMES:
        theme = DEFAULT_THEME

    accent = raw.get("accent")
    accent = accent.strip() if isinstance(accent, str) else DEFAULT_ACCENT
    if not is_hex(accent):
        accent = DEFAULT_ACCENT

    font = raw.get("font_size")
    if isinstance(font, bool) or not isinstance(font, int) or not 10 <= font <= 20:
        font = DEFAULT_FONT_PX

    width = raw.get("sidebar_width")
    if isinstance(width, bool) or not isinstance(width, int) or not 120 <= width <= 300:
        width = DEFAULT_SIDEBAR_W

    spacing = raw.get("sidebar_spacing")
    if isinstance(spacing, bool) or not isinstance(spacing, int) or not 4 <= spacing <= 24:
        spacing = DEFAULT_SIDEBAR_SPACING

    density = raw.get("density")
    if density not in ("compact", "balanced", "wide"):
        density = DEFAULT_DENSITY

    hidden = raw.get("dashboard_hidden")
    if isinstance(hidden, (list, tuple, set)):
        hidden = [k for k in hidden if isinstance(k, str) and k in CARD_KEYS]
    else:
        hidden = []

    return {
        "theme": theme,
        "accent": accent,
        "font_size": font,
        "sidebar_width": width,
        "sidebar_spacing": spacing,
        "density": density,
        "dashboard_hidden": sorted(set(hidden)),
    }


def current() -> dict:
    return dict(_state)


def scaled(px: float) -> int:
    """Scale a design px size by the active base font ratio."""
    return max(7, int(round(px * T.FONT_PX / _BASELINE_FONT)))


def translate(color: str | None) -> str:
    """Map a design-palette colour to the active palette (identity if unknown)."""
    if not isinstance(color, str):
        return color
    low = color.lower()
    for attr, base in _BASELINE.items():
        if base.lower() == low:
            return getattr(T, attr)
    return color


def _qss() -> str:
    return f"""
* {{ font-family: 'Segoe UI', 'Inter', sans-serif; font-size: {T.FONT_PX}px; color: {T.TEXT}; }}
QWidget {{ background: transparent; }}
QLabel {{ background: transparent; }}
QMainWindow, QDialog {{ background: {T.BG}; }}
QWidget#page {{ background: {T.BG}; }}

#side {{ background: {T.SIDEBAR}; border-right: 1px solid {T.BORDER}; }}
#brand {{ font-size: 15px; font-weight: 700; color: {T.TEXT}; }}
#conn {{ color: {T.MUTED}; }}

#card {{ background: {T.SURFACE}; border: 1px solid {T.BORDER}; border-radius: {T.CARD_RADIUS}px; }}
#cardTitle {{ color: {T.MUTED}; font-size: {T.TYPE_CAPTION}px; font-weight: 600; }}
#big {{ font-size: {T.TYPE_METRIC}px; font-weight: 700; color: {T.TEXT}; }}
#sub {{ color: {T.MUTED}; font-size: 12px; }}
#h1 {{ font-size: {T.TYPE_TITLE}px; font-weight: 700; color: {T.TEXT}; }}
#note {{ color: {T.MUTED}; font-size: 12px; }}

QListWidget {{ background: transparent; border: none; outline: none; }}
QListWidget::item {{ padding: 9px 16px; border-left: 3px solid transparent; color: {T.MUTED}; }}
QListWidget::item:selected {{ background: {T.NAV_ACTIVE}; border-left: 3px solid {T.ACCENT}; color: {T.TEXT}; }}
QListWidget::item:hover {{ background: {T.rgba(T.HOVER, 0.10)}; }}

QPushButton {{ background: transparent; border: 1px solid {T.BORDER}; border-radius: 8px;
  padding: 7px 14px; color: {T.TEXT}; }}
QPushButton:hover {{ background: {T.rgba(T.HOVER, 0.12)}; border-color: {T.HOVER}; }}
QPushButton:disabled {{ color: {T.rgba(T.MUTED, 0.55)}; border-color: {T.BORDER}; }}
QPushButton#primary {{ background: {T.ACCENT}; border: 1px solid {T.ACCENT}; color: #FFFFFF; font-weight: 600; }}
QPushButton#primary:hover {{ background: {T.HOVER}; border-color: {T.HOVER}; }}
QPushButton#danger {{ border-color: {T.rgba(T.DANGER, 0.45)}; color: {T.DANGER}; }}
QPushButton#danger:hover {{ background: {T.rgba(T.DANGER, 0.12)}; }}
QPushButton#link {{ border: none; background: transparent; color: {T.MUTED};
  font-size: {T.TYPE_CAPTION}px; text-align: left; padding: 6px 18px; }}
QPushButton#link:hover {{ color: {T.HOVER}; background: transparent; }}

QProgressBar {{ background: {T.TRACK}; border: none; border-radius: 4px; }}
QProgressBar::chunk {{ background: {T.ACCENT}; border-radius: 4px; }}

QTableWidget {{ background: {T.BG}; alternate-background-color: {T.FIELD};
  border: 1px solid {T.BORDER}; gridline-color: {T.BORDER}; selection-background-color: {T.NAV_ACTIVE};
  selection-color: {T.TEXT}; color: {T.TEXT}; }}
QHeaderView::section {{ background: {T.SURFACE}; padding: 6px; border: none;
  border-right: 1px solid {T.BORDER}; color: {T.MUTED}; font-weight: 600; }}

QPlainTextEdit, QLineEdit, QComboBox, QSpinBox {{ background: {T.FIELD}; border: 1px solid {T.BORDER};
  border-radius: 8px; padding: 5px 8px; font-family: Consolas, monospace; color: {T.TEXT}; }}
QComboBox QAbstractItemView {{ background: {T.SURFACE}; color: {T.TEXT};
  border: 1px solid {T.BORDER}; selection-background-color: {T.NAV_ACTIVE};
  selection-color: {T.TEXT}; outline: none; }}
QCheckBox {{ color: {T.TEXT}; spacing: 6px; }}
QCheckBox::indicator {{ width: 14px; height: 14px; border-radius: 4px;
  border: 1px solid {T.BORDER}; background: {T.FIELD}; }}
QCheckBox::indicator:checked {{ background: {T.ACCENT}; border-color: {T.ACCENT}; }}

#actionTile {{ background: {T.FIELD}; border: 1px solid {T.BORDER}; border-radius: 10px; }}
#actionTile:hover, #actionTile:focus {{ border-color: {T.HOVER}; background: {T.rgba(T.HOVER, 0.08)}; }}
QToolTip {{ background: {T.SURFACE}; color: {T.TEXT}; border: 1px solid {T.BORDER};
  padding: 4px 8px; font-size: {T.TYPE_CAPTION}px; }}

QStatusBar {{ background: {T.SIDEBAR}; color: {T.MUTED}; }}

QScrollArea {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: {T.BG}; width: 10px; }}
QScrollBar::handle:vertical {{ background: {T.rgba(T.MUTED, 0.55)}; border-radius: 5px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
"""


STYLE = _qss()


# ------------------------------------------------------------- application
_applied_style: str | None = None


def _apply_qt(style: str) -> None:
    global _applied_style
    app = QApplication.instance()
    if app is None:
        return
    # Re-applying an identical sheet forces Qt to restyle every widget for
    # nothing; the Settings page and the main window both apply preferences.
    if style == _applied_style and app.styleSheet() == style:
        return
    app.setStyleSheet(style)
    _applied_style = style


def _mapping(old_pal: dict, new_pal: dict) -> dict:
    """lower-case hex -> replacement, covering design->new and old->new."""
    mapping = {}
    for attr, key in _PALETTE_ATTRS.items():
        base, new = _BASELINE[attr], new_pal[key]
        if base.lower() != new.lower():
            mapping[base.lower()] = new
        old = old_pal.get(attr, base)
        if old.lower() != new.lower():
            mapping[old.lower()] = new
    return mapping


def _restyle(stylesheet: str, mapping: dict, ratio: float) -> str:
    def color(match):
        return mapping.get(match.group(0).lower(), match.group(0))

    def size(match):
        return f"font-size: {max(8, int(round(int(match.group(1)) * ratio)))}px"

    out = _HEX_RE.sub(color, stylesheet)
    if abs(ratio - 1.0) > 1e-6:
        out = _FONT_RE.sub(size, out)
    return out


def _retint(old_pal: dict, new_pal: dict, ratio: float) -> None:
    app = QApplication.instance()
    if app is None:
        return
    mapping = _mapping(old_pal, new_pal)
    # Only live windows need restyling. Walking every widget ever created would
    # touch closed pages and make each theme switch slower the longer the app
    # (or a test process) has been running.
    targets = []
    for top in app.topLevelWidgets():
        if not top.isVisible():
            continue
        targets.append(top)
        targets.extend(top.findChildren(QWidget))
    for widget in targets:
        if widget.property("_uacc_keep_colors"):
            # Own colours (accent swatches, pills): keep them and re-apply.
            retint = getattr(widget, "retint", None)
            if callable(retint):
                try:
                    retint()
                except Exception:
                    pass
            widget.update()
            continue
        current_ss = widget.styleSheet() or ""
        base = widget.property("_uacc_base_ss")
        last = widget.property("_uacc_last_ss")
        # A widget that restyled itself since our last pass becomes its own base.
        if base is None or (last is not None and current_ss != last):
            base = current_ss
            widget.setProperty("_uacc_base_ss", base)
        restyled = _restyle(base, mapping, ratio) if base else ""
        if restyled != current_ss:
            widget.setStyleSheet(restyled)

        retint = getattr(widget, "retint", None)
        if callable(retint):
            try:
                retint()
            except Exception:
                # A repaint helper must never take the whole theme switch down.
                pass
        widget.setProperty("_uacc_last_ss", widget.styleSheet() or "")
        widget.update()


def apply_palette(theme_name: str | None = None, accent: str | None = None,
                  font_px: int | None = None) -> str:
    """Apply a preset, accent and/or base font size to the running app."""
    global STYLE

    theme_name = theme_name if theme_name in THEMES else _state["theme"]
    accent = accent if is_hex(accent) else _state["accent"]
    if isinstance(font_px, bool) or not isinstance(font_px, int) or not 10 <= font_px <= 20:
        font_px = T.FONT_PX

    new_pal = palette_for(theme_name, accent)
    old_pal = {attr: getattr(T, attr) for attr in _PALETTE_ATTRS}
    old_font = T.FONT_PX

    changed = (font_px != old_font or
               any(old_pal[attr].lower() != new_pal[key].lower()
                   for attr, key in _PALETTE_ATTRS.items()))

    for attr, key in _PALETTE_ATTRS.items():
        setattr(T, attr, new_pal[key])
    T.FONT_PX = font_px
    _state.update(theme=theme_name, accent=accent, font_px=font_px)

    STYLE = _qss()
    _apply_qt(STYLE)
    if changed:
        _retint(old_pal, new_pal, font_px / _BASELINE_FONT)
    bus.changed.emit()
    return STYLE


def apply_prefs(cfg) -> dict:
    """Normalise a config dict and apply its appearance to the running app."""
    prefs = normalize_prefs(cfg)
    apply_palette(prefs["theme"], prefs["accent"], prefs["font_size"])
    return prefs


def reset() -> None:
    """Back to the verified defaults (used by tests and restore-defaults)."""
    apply_palette(DEFAULT_THEME, DEFAULT_ACCENT, DEFAULT_FONT_PX)


OK, WARN, BAD = T.SUCCESS, T.WARNING, T.DANGER
