"""Design system for the control center: one dark theme, tokens and reusable QSS.

The palette is deliberately restrained (near-black surfaces, one blue accent, semantic status
colours) so severity colours and live data stand out. All selectors used by pages live here;
pages never carry inline style except for semantic status colours.

This module provides:
- Centralized semantic theme tokens (color constants).
- A Theme class for organizing tokens by appearance.
- Multiple named theme definitions (Midnight, Ocean, Violet, Sage, Ember, Rose).
- A default "Midnight/Solid" theme as the active theme.
- A mechanism to retrieve the active theme token dict.
- Runtime theme switching that regenerates the stylesheet.
- Backward-compatible module-level names (theme.BG, theme.OK, etc.) so no page or widget
  needs modification.
- The monolithic QSS stylesheet (STYLE) for full backward compatibility with main.py and tests.
- A stylesheet generator that builds QSS from active theme tokens.
"""
from __future__ import annotations

# ---------------------------------------------------------------------------
# Core color tokens — the default "Midnight/Solid" palette (also the base for all themes)
# ---------------------------------------------------------------------------

BG = "#0B0D12"
SURFACE = "#12151D"
SURFACE_2 = "#171B26"
SURFACE_3 = "#1C2130"
BORDER = "#242B3A"
BORDER_SOFT = "#1B202B"
TEXT = "#E8EBF2"
MUTED = "#8A93A6"
FAINT = "#5C6478"
ACCENT = "#4F7DFF"
ACCENT_HOVER = "#6B92FF"
SUCCESS = "#3BD68B"
WARNING = "#F2B44B"
DANGER = "#F26D6D"
INFO = "#6EA8FF"

#: Semantic aliases — kept for 100 % backward compatibility.
OK = SUCCESS
WARN = WARNING
BAD = DANGER
INFO_ALIAS = INFO  # explicit alias; ``theme.INFO`` and ``theme.INFO_ALIAS`` are the same hex

# ---------------------------------------------------------------------------
# Diagnostic / semantic colour maps (unchanged from the original module)
# ---------------------------------------------------------------------------

SEVERITY_COLORS = {
    "CRITICAL": DANGER,
    "HIGH": "#FB923C",
    "MEDIUM": WARNING,
    "LOW": "#60A5FA",
    "INFORMATIONAL": MUTED,
}

STATUS_COLORS = {
    "VERIFIED": SUCCESS,
    "REPORTED": "#7DD3FC",
    "ESTIMATED": WARNING,
    "RESTRICTED": "#C084FC",
    "UNAVAILABLE": MUTED,
    "UNSUPPORTED": MUTED,
    "FAILED": DANGER,
    "UNKNOWN": FAINT,
    "NOT_PROBED": FAINT,
}

HEALTH_TONE = {"critical": "bad", "unstable": "warn", "healthy": "ok", "unknown": "muted"}

# ---------------------------------------------------------------------------
# Theme definitions — each is a dict of token overrides relative to the Midnight base.
# A theme may omit tokens it does not intend to change; the Midnight baseline fills
# in any missing entries.  This keeps the token sets consistent across themes without
# requiring every token to be repeated in every theme.
# ---------------------------------------------------------------------------

_themes = {
    "midnight": {
        # Baseline — all tokens are the Midnight values defined above.
    },
    "ocean": {
        "BG": "#0C1824",
        "SURFACE": "#14202e",
        "TEXT": "#c0d8ff",
        "ACCENT": "#00d4aa",  # cyan-teal accent
        "ACCENT_HOVER": "#33e8bb",
        "SUCCESS": "#6fd5c0",
        "WARNING": "#f2b44b",  # keep diagnostic semantics
        "DANGER": "#f87171",
        "INFO": "#6ea8ff",
    },
    "violet": {
        "BG": "#1a0c2e",
        "SURFACE": "#25153f",
        "TEXT": "#d8c0e8",
        "ACCENT": "#a97fff",  # violet accent
        "ACCENT_HOVER": "#c6a3ff",
        "SUCCESS": "#a8e6cf",
        "WARNING": "#f2b44b",  # keep diagnostic semantics
        "DANGER": "#f87171",
        "INFO": "#6ea8ff",
    },
    "sage": {
        "BG": "#181e14",
        "SURFACE": "#1f281a",
        "TEXT": "#d0e8d0",
        "ACCENT": "#6cc26c",  # soft green accent
        "ACCENT_HOVER": "#8fd68f",
        "SUCCESS": "#6cc26c",
        "WARNING": "#f2b44b",  # keep diagnostic semantics
        "DANGER": "#f87171",
        "INFO": "#6ea8ff",
    },
    "ember": {
        "BG": "#1a140e",
        "SURFACE": "#251d0f",
        "TEXT": "#e8d0a0",
        "ACCENT": "#ff9500",  # warm orange accent
        "ACCENT_HOVER": "#ffaa33",
        "SUCCESS": "#3bd68b",
        "WARNING": "#f2b44b",  # keep diagnostic semantics
        "DANGER": "#f26d6d",
        "INFO": "#6ea8ff",
    },
    "rose": {
        "BG": "#2a0d1e",
        "SURFACE": "#351520",
        "TEXT": "#f8c8d0",
        "ACCENT": "#e6507e",  # rose/pink accent
        "ACCENT_HOVER": "#f07199",
        "SUCCESS": "#3bd68b",
        "WARNING": "#f2b44b",  # keep diagnostic semantics
        "DANGER": "#f26d6d",
        "INFO": "#6ea8ff",
    },
}

# ---------------------------------------------------------------------------
# Helper: merge two token dicts (base + overrides, neither mutated)
# ---------------------------------------------------------------------------


def _merge_theme(base: dict, overrides: dict) -> dict:
    """Return a new dict composed of *base* with *overrides* applied on top.

    Neither *base* nor *overrides* is mutated.
    """
    merged = dict(base)  # shallow copy — enough since values are strings
    merged.update(overrides)
    return merged


# ---------------------------------------------------------------------------
# Stylesheet generator — builds QSS from a token dictionary
# ---------------------------------------------------------------------------


def _stylesheet_from_tokens(tokens: dict) -> str:
    """Build the QSS stylesheet string from a token dictionary.

    This is the heart of the runtime-switching mechanism.  The returned string has the
    exact same selector structure as the original hard-coded STYLE; only the colour
    values are pulled from *tokens*.  Adding or rearranging selectors is a single‑point
    change in this function — pages and widgets continue to use ``theme.BG``, ``theme.OK``
    etc. unchanged.
    """
    # Colours pulled from the active theme.
    bg = tokens.get("BG", "#0b0d12")
    surface = tokens.get("SURFACE", "#12151d")
    surface_2 = tokens.get("SURFACE_2", "#171b26")
    surface_3 = tokens.get("SURFACE_3", "#1c2130")
    border = tokens.get("BORDER", "#242b3a")
    border_soft = tokens.get("BORDER_SOFT", "#1b202b")
    text = tokens.get("TEXT", "#e8ebf2")
    muted = tokens.get("MUTED", "#8a93a6")
    faint = tokens.get("FAINT", "#5c6478")
    accent = tokens.get("ACCENT", "#4f7dff")
    accent_hover = tokens.get("ACCENT_HOVER", "#6b92ff")
    success_hex = tokens.get("SUCCESS", "#3bd68b")
    warning_hex = tokens.get("WARNING", "#f2b44b")
    danger_hex = tokens.get("DANGER", "#f26d6d")
    ok_hex = tokens.get("OK", "#3bd68b")
    warn_hex = tokens.get("WARN", "#f2b44b")
    bad_hex = tokens.get("BAD", "#f26d6d")
    info_hex = tokens.get("INFO", "#6ea8ff")

    # --- Base fonts and page background ---
    qss = f"* {{ font-family: 'Segoe UI', -apple-system, sans-serif; font-size: 13px; color: {text}; }}"
    qss += f"QMainWindow, QWidget {{ background: {bg}; }}"
    qss += "QLabel { background: transparent; }"
    qss += f"QToolTip {{ background: {surface_3}; color: {text}; border: 1px solid {border}; padding: 6px 8px; border-radius: 6px; }}"

    # --- Sidebar ---
    qss += f"#side {{ background: {surface}; border-right: 1px solid {border_soft}; }}"
    qss += f"#brand {{ font-size: 12px; font-weight: 800; color: {text}; padding: 16px 14px 0 18px; letter-spacing: 0.1px; }}"
    qss += f"#brandMark {{ color: {accent}; font-size: 16px; font-weight: 800; padding: 16px 0 0 18px; }}"
    qss += f"#brandSub {{ color: {faint}; font-size: 11px; padding: 0 18px 10px 18px; }}"
    qss += f"#sideFoot {{ color: {faint}; font-size: 11px; padding: 8px 18px 10px 18px; }}"
    qss += "QListWidget#nav { background: transparent; border: none; outline: none; padding: 0 8px; }"
    qss += "QListWidget#nav::item { padding: 5px 10px; margin: 0; border-radius: 7px; border-left: 2px solid transparent; color: {muted}; }".replace("{muted}", muted)
    qss += "QListWidget#nav::item:selected { background: {surface_3}; border-left: 2px solid {accent}; color: {text}; font-weight: 600; }".replace("{surface_3}", surface_3).replace("{accent}", accent).replace("{text}", text)
    qss += "QListWidget#nav::item:hover { background: {surface_2}; color: {text}; }".replace("{surface_2}", surface_2).replace("{text}", text)
    qss += "QListWidget#nav::item:disabled { color: {faint}; font-size: 10px; font-weight: 700; letter-spacing: 1.1px; padding: 10px 10px 3px 10px; background: transparent; }".replace("{faint}", faint)

    # --- Top bar ---
    qss += f"#topbar {{ background: {surface}; border-bottom: 1px solid {border_soft}; }}"
    qss += f"#pageTitle {{ font-size: 15px; font-weight: 700; color: {text}; }}"
    qss += f"#conn {{ color: {muted}; font-size: 12px; }}"

    # --- Surfaces ---
    qss += f"#card {{ background: {surface}; border: 1px solid {border_soft}; border-radius: 12px; }}"
    qss += f"#cardTitle {{ color: {muted}; font-size: 10px; font-weight: 700; letter-spacing: 0.9px; }}"
    qss += f"#big {{ font-size: 26px; font-weight: 700; color: {text}; }}"
    qss += f"#sub {{ color: {muted}; font-size: 12px; }}"
    qss += f"#h1 {{ font-size: 20px; font-weight: 700; color: {text}; }}"
    qss += f"#h2 {{ font-size: 14px; font-weight: 700; color: {text}; }}"
    qss += f"#note {{ color: {muted}; font-size: 12px; }}"
    qss += f"#divider {{ background: {border_soft}; max-height: 1px; min-height: 1px; }}"
    qss += f"#empty {{ color: {faint}; font-size: 12px; padding: 18px 4px; }}"

    # --- Badge / chip ---
    qss += f"#badge {{ background: {surface_3}; border: 1px solid {border}; border-radius: 6px; padding: 3px 8px; font-weight: 600; font-size: 11px; color: {info_hex}; }}"
    qss += f"#chip {{ background: {surface_2}; border: 1px solid {border}; border-radius: 9px; padding: 4px 9px; color: {muted}; font-size: 11px; }}"

    # --- Score cards ---
    qss += f"#scoreCard {{ background: {surface}; border: 1px solid {border_soft}; border-radius: 12px; }}"
    qss += f"#scoreValue {{ font-size: 30px; font-weight: 800; color: {text}; }}"
    qss += f"#scoreSuffix {{ font-size: 12px; color: {faint}; font-weight: 600; }}"
    qss += f"#scoreNote {{ color: {muted}; font-size: 11px; }}"

    # --- Controls ---
    qss += f"QPushButton {{ background: {surface_2}; border: 1px solid {border}; border-radius: 8px; padding: 7px 13px; color: {text}; }}"
    qss += "QPushButton:hover { background: {surface_3}; border-color: #2f3850; }".replace("{surface_3}", surface_3)
    qss += "QPushButton:pressed { background: {bg}; }".replace("{bg}", bg)
    qss += "QPushButton:disabled { color: {faint}; background: {bg}; border-color: {border_soft}; }".replace("{faint}", faint).replace("{bg}", bg).replace("{border_soft}", border_soft)
    qss += f"QPushButton#primary {{ background: {accent}; border: 1px solid {accent}; font-weight: 600; color: #ffffff; }}"
    qss += f"QPushButton#primary:hover {{ background: {accent_hover}; border-color: {accent_hover}; }}"
    qss += f"QPushButton#danger {{ background: #3a1a20; border: 1px solid #6e2a34; color: {danger_hex}; }}"
    qss += f"QPushButton#danger:hover {{ background: #4a2028; }}"
    qss += f"QPushButton#ghost {{ background: transparent; border: 1px solid {border}; color: {muted}; }}"
    qss += f"QPushButton#ghost:hover {{ background: {surface_2}; color: {text}; }}"
    qss += f"QPushButton#quickAction {{ background: {surface_2}; border: 1px solid {border_soft}; border-radius: 9px; padding: 11px 12px; text-align: left; font-weight: 600; }}"
    qss += f"QPushButton#quickAction:hover {{ background: {surface_3}; border-color: #303a52; }}".replace("{surface_3}", surface_3)

    qss += f"QPushButton#link {{ background: transparent; border: none; color: {info_hex}; padding: 2px 0; text-align: left; font-size: 12px; }}"
    qss += f"QPushButton#link:hover {{ color: {accent_hover}; }}"

    # --- Combo boxes and inputs ---
    qss += f"QComboBox, QLineEdit {{ background: {surface_2}; border: 1px solid {border}; border-radius: 7px; padding: 6px 9px; min-height: 18px; }}"
    qss += "QComboBox:hover, QLineEdit:hover { border-color: #303a52; }"
    qss += f"QComboBox:focus, QLineEdit:focus {{ border-color: {accent}; }}"
    qss += "QComboBox::drop-down { border: none; width: 20px; }"
    qss += f"QComboBox QAbstractItemView {{ background: {surface_2}; border: 1px solid {border}; selection-background-color: #23345e; padding: 4px; outline: none; }}"
    qss += "QPlainTextEdit, QTextEdit { background: #0d1017; border: 1px solid {border_soft}; border-radius: 8px; padding: 8px; }".replace("{border_soft}", border_soft)
    qss += f"QProgressBar {{ background: {surface_3}; border: none; border-radius: 3px; min-height: 6px; max-height: 6px; text-align: center; }}"
    qss += f"QProgressBar::chunk {{ background: {accent}; border-radius: 3px; }}"

    # --- Tabs ---
    qss += "QTabWidget::pane { border: 1px solid {border_soft}; border-radius: 10px; top: -1px; }".replace("{border_soft}", border_soft)
    qss += "QTabBar::tab { background: transparent; border: none; border-bottom: 2px solid transparent; padding: 7px 13px; color: {muted}; }".replace("{muted}", muted)
    qss += "QTabBar::tab:selected { color: {text}; border-bottom: 2px solid {accent}; }".replace("{text}", text).replace("{accent}", accent)
    qss += "QTabBar::tab:hover { color: {text}; }".replace("{text}", text)
    qss += "QCheckBox { spacing: 7px; }"

    # --- Tables ---
    qss += f"QTableWidget {{ background: {surface}; alternate-background-color: {surface_2}; border: 1px solid {border_soft}; border-radius: 9px; gridline-color: {border_soft}; selection-background-color: #22315a; selection-color: #ffffff; }}"
    qss += "QTableWidget::item { padding: 5px 8px; border-bottom: 1px solid {border_soft}; }".replace("{border_soft}", border_soft)
    qss += "QTableWidget::item:selected { background: #22315a; }"
    qss += f"QHeaderView::section {{ background: {surface_2}; padding: 7px 8px; border: none; border-bottom: 1px solid {border}; font-weight: 600; color: {muted}; font-size: 11px; }}".replace("{border}", border)
    qss += f"QListWidget {{ background: {surface}; border: 1px solid {border_soft}; border-radius: 8px; outline: none; }}".replace("{surface}", surface).replace("{border_soft}", border_soft)
    qss += "QListWidget::item { padding: 6px 8px; }"
    qss += "QListWidget::item:selected { background: #22315a; color: {text}; }".replace("{text}", text)
    qss += "QListWidget::item:hover { background: {surface_2}; }".replace("{surface_2}", surface_2)

    # --- Status bar ---
    qss += f"QStatusBar {{ background: {surface}; color: {muted}; border-top: 1px solid {border_soft}; }}".replace("{surface}", surface).replace("{muted}", muted).replace("{border_soft}", border_soft)

    # --- Scroll bars ---
    qss += "QScrollArea { border: none; background: transparent; }"
    qss += "QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }"
    qss += "QScrollBar::handle:vertical { background: #2a3246; border-radius: 4px; min-height: 26px; }"
    qss += "QScrollBar::handle:vertical:hover { background: #364158; }"
    qss += "QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }"
    qss += "QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }"
    qss += "QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }"
    qss += "QScrollBar::handle:horizontal { background: #2a3246; border-radius: 4px; min-width: 26px; }"

    # --- Splitter ---
    qss += "QSplitter::handle { background: {border_soft}; }".replace("{border_soft}", border_soft)
    qss += "QSplitter::handle:horizontal { width: 6px; }"

    return qss


# ---------------------------------------------------------------------------
# Active theme management
# ---------------------------------------------------------------------------

#: The currently active theme — initially the default "Midnight/Solid" theme.
current_theme = None

#: The default theme populated with every token that the original module exports.
default_theme = type("Theme", (object,), {
    "name": "default",
    "tokens": {
        "BG": BG,
        "SURFACE": SURFACE,
        "SURFACE_2": SURFACE_2,
        "SURFACE_3": SURFACE_3,
        "BORDER": BORDER,
        "BORDER_SOFT": BORDER_SOFT,
        "TEXT": TEXT,
        "MUTED": MUTED,
        "FAINT": FAINT,
        "ACCENT": ACCENT,
        "ACCENT_HOVER": ACCENT_HOVER,
        "SUCCESS": SUCCESS,
        "WARNING": WARNING,
        "DANGER": DANGER,
        "INFO": INFO,
        "OK": OK,
        "WARN": WARN,
        "BAD": BAD,
        "HEALTH_TONE": HEALTH_TONE,
        "SEVERITY_COLORS": SEVERITY_COLORS,
        "STATUS_COLORS": STATUS_COLORS,
    },
})()

#: Initialise the global active theme to the default.
current_theme = default_theme


def get_theme_tokens() -> dict:
    """Return the *active* theme's token dictionary.

    New widget/code can read ``tokens = get_theme_tokens()`` and access
    ``tokens["BG"]``, ``tokens["ACCENT"]``, etc.  Existing code that uses
    ``theme.BG``, ``theme.OK``, ``theme.HEALTH_TONE`` etc. continues to work
    unchanged because those are module‑level names.

    Returns
    -------
    dict
        Mapping of token name -> HEX string for the currently active theme.
    """
    return current_theme.tokens


def set_theme(theme_name: str | None = None, theme: object | None = None,
              cfg: dict | None = None) -> object:
    """Switch the active theme.

    Exactly one of *theme_name* or *theme* must be provided.

    - If *theme_name* is given, the named theme from the internal ``_themes`` registry
      is activated.  The theme name is case‑insensitive; unknown names fall back to
      ``"midnight"``.
    - If *theme* is given, its ``tokens`` dict becomes the active set.

    After switching, the global stylesheet ``STYLE`` is regenerated from the active
    tokens so the entire UI updates immediately without an application restart.

    An optional *cfg* dict (typically the application's config/preferences dict) is
    updated with the selected theme name so the choice persists across restarts.

    Parameters
    ----------
    theme_name : str, optional
        Name of a predefined theme (``"midnight"``, ``"ocean"``, ``"violet"``,
        ``"sage"``, ``"ember"``, ``"rose"``).
    theme : object, optional
        A theme-like object whose ``tokens`` dict will be used as the active set.
    cfg : dict, optional
        Application config dict to update with the selected theme name.

    Returns
    -------
    object
        The active theme-like instance.
    """
    global current_theme, STYLE

    if theme is not None:
        chosen = theme
    elif theme_name is not None:
        name = theme_name.lower()
        # Grab the override dict for this theme; fall back to midnight baseline.
        override = _themes.get(name, {})
        # Start from the midnight baseline and apply overrides.
        merged = _merge_theme(
            {
                "BG": BG,
                "SURFACE": SURFACE,
                "SURFACE_2": SURFACE_2,
                "SURFACE_3": SURFACE_3,
                "BORDER": BORDER,
                "BORDER_SOFT": BORDER_SOFT,
                "TEXT": TEXT,
                "MUTED": MUTED,
                "FAINT": FAINT,
                "ACCENT": ACCENT,
                "ACCENT_HOVER": ACCENT_HOVER,
                "SUCCESS": SUCCESS,
                "WARNING": WARNING,
                "DANGER": DANGER,
                "INFO": INFO,
                "OK": OK,
                "WARN": WARN,
                "BAD": BAD,
                "HEALTH_TONE": HEALTH_TONE,
                "SEVERITY_COLORS": SEVERITY_COLORS,
                "STATUS_COLORS": STATUS_COLORS,
            },
            override,
        )
        chosen = type("Theme", (object,), {"name": name, "tokens": merged})()
    else:
        raise ValueError("Either theme_name or theme must be provided")

    # Build a lightweight theme object that holds the merged tokens.
    current_theme = chosen

    # Regenerate the global stylesheet so the UI updates immediately.
    STYLE = _stylesheet_from_tokens(chosen.tokens)

    # Persist the theme name in the provided config dict, if any.
    if cfg is not None:
        cfg["theme"] = chosen.name

    return current_theme


# ---------------------------------------------------------------------------
# Pre-generated stylesheet for the default (Midnight) theme, for backward compat.
# ---------------------------------------------------------------------------

# The STYLE below is the *initial* Midnight stylesheet — it is generated from the
# default_theme tokens at import time so that ``from ui.theme import STYLE`` works
# exactly as it did before this change.  Subsequent calls to ``set_theme()`` will
# overwrite this global with a new stylesheet built from the newly active theme.
STYLE = _stylesheet_from_tokens(
    {
        "BG": BG,
        "SURFACE": SURFACE,
        "SURFACE_2": SURFACE_2,
        "SURFACE_3": SURFACE_3,
        "BORDER": BORDER,
        "BORDER_SOFT": BORDER_SOFT,
        "TEXT": TEXT,
        "MUTED": MUTED,
        "FAINT": FAINT,
        "ACCENT": ACCENT,
        "ACCENT_HOVER": ACCENT_HOVER,
        "SUCCESS": SUCCESS,
        "WARNING": WARNING,
        "DANGER": DANGER,
        "INFO": INFO,
        "OK": OK,
        "WARN": WARN,
        "BAD": BAD,
        "HEALTH_TONE": HEALTH_TONE,
        "SEVERITY_COLORS": SEVERITY_COLORS,
        "STATUS_COLORS": STATUS_COLORS,
    }
)

# ---------------------------------------------------------------------------
# Public API constants — kept at module level for 100 % backward compatibility.
# ---------------------------------------------------------------------------

#: Convenience: the currently active theme's token dict.
theme_tokens = property(get_theme_tokens)

#: Available theme names (case-insensitive).
available_themes = ["midnight", "ocean", "violet", "sage", "ember", "rose"]

#: Mapping of theme names to their override dicts (for introspection / UI).
theme_previews = _themes

# End of file