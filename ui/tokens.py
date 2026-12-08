"""Verified UACC palette and geometry.

Palette values were sampled from the recovered Figma Make render and are
confirmed in the recovery report. Geometry was measured on the 1280x1080
render and carries +-2 px. Values marked *derived* were NOT measured: they are
the shades needed to draw borders, tracks and state fills on top of the
verified surfaces, so keep them out of any pixel-parity claim.

Nothing here may be changed to make a screen "look nicer" - the dashboard is
reconstructed from the recovered design, not redesigned.
"""
from __future__ import annotations

# ------------------------------------------------------------------ palette
BG = "#0A0E17"          # application background (dominant in the render)
SURFACE = "#111827"     # cards
SIDEBAR = "#0C111C"     # app shell / sidebar
TEXT = "#F1F5F9"        # primary text
MUTED = "#8A93A6"       # secondary text, group headings, inactive nav
ACCENT = "#0F84FF"      # brand tile, bars, active indicator
HOVER = "#3B99FF"       # hover / interactive accent
SUCCESS = "#3BD68B"     # healthy pills, health ring, good meters
DANGER = "#F26D6D"      # error states (not depicted in the recovered screen)
WARNING = "#F2B44B"     # warning states (trace only in the recovered screen)
INFO = "#6EA8FF"        # informational accents

# derived (not measured)
BORDER = "#1C2739"      # 1 px card / shell border
TRACK = "#1B2436"       # progress track behind a meter
NAV_ACTIVE = "#102B49"  # measured fill of the active nav row (accent ~20% over the sidebar)
FIELD = "#0F1622"       # input / text-edit background

# ----------------------------------------------------------------- geometry
CANVAS_W, CANVAS_H = 1280, 1080     # recovered render size
WINDOW_W, WINDOW_H = 1246, 778      # application frame inside that canvas
SIDEBAR_W = 199
CONTENT_PAD_L = 31                  # content column starts 31 px after the sidebar
CONTENT_PAD_R = 31
CONTENT_PAD_T = 20
HEADER_H = 63
GUTTER = 24                         # column gutter
CARD_RADIUS = 12
BANNER_H = 74
CONTENT_GAP = 16            # vertical gap between dashboard rows
# Heights below are the measured native heights on the 1246x778 capture, not
# the Figma-derived values: 120 px cannot hold label + value + meter + footer
# (it clipped), and the health card's content needs 193 px.
METRIC_CARD_H = 136
HEALTH_H = 193

# Widths from the design that the stretch layout does NOT apply; the rendered
# widths differ (health card ~577, metric cards ~239 at 1246 px). Kept as
# reference only - never use them in a parity claim.
METRIC_CARD_W_MIN, METRIC_CARD_W_MAX = 239, 247
HEALTH_W = 582
SIDE_CARD_W = 369                   # CPU / network cards
QUICK_W = 399                       # quick actions card
DIAG_W = 570                        # recent activity card

NAV_ITEM_H = 32             # measured pitch ~35 px; 32 fits all 16 rows at 778 px tall
NAV_ROW_INSET_L = 10
NAV_ROW_INSET_R = 8
NAV_ICON_X = 26             # icon left edge, measured from the rail edge
NAV_LABEL_X = 51            # label left edge, measured from the rail edge
NAV_ACTIVE_BAR = 3
BRAND_TILE = 34

# --------------------------------------------------------------- type scale
# INFERRED from the raster: the Make file exposes no fonts or text styles.
FONT_PX = 13
TYPE_TITLE = 21        # page title
TYPE_METRIC = 27       # card metric value
TYPE_ROW = 13          # row / card titles
TYPE_CAPTION = 11      # captions, footers, pills
TYPE_GROUP = 9         # sidebar group headings, wide letter spacing


def rgba(hex_color: str, alpha: float) -> str:
    """'#RRGGBB' + 0..1 alpha -> 'rgba(r, g, b, a)' for Qt stylesheets."""
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r}, {g}, {b}, {alpha:.3f})"
