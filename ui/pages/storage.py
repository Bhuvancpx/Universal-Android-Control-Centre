"""Storage Analyzer page: read-only storage diagnostics from the LIVE parser.

Sections
--------
Header        title, description, device-connection indicator, Refresh.
Overview      large capacity donut, usage assessment, total / used / available.
Breakdown     per-category sizes, shown only when the device reports them.
Internal      the /data filesystem: capacity rows, readable bar, warnings.
External      SD card detection, mount state and capacity when readable.
Information   filesystem, mount point and the raw values behind the summary.

Nothing here is estimated. The parser reports one `df -k /data` tuple, so that
is the only capacity the page claims; category sizes and an external volume are
optional sample keys (`storage_categories`, `external`) that the page renders
when present and explicitly reports as unavailable when not. A missing reading
is never shown as 0 % usage or as a healthy state.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QPushButton, QVBoxLayout, QWidget)

from core import parsers as P
from .. import tokens as T
from ..components.card import Card
from ..components.pills import Pill, tone_color
from ..components.storage_parts import FREE_DANGER, FREE_WARNING, StorageBar, StorageDonut, storage_tone
from ..widgets import run_async

# Category order and colour token for the breakdown bar. Android's own storage
# settings use these buckets; the data behind them is optional (see module doc).
CATEGORY_ORDER = (
    ("Applications", "ACCENT"),
    ("Images", "INFO"),
    ("Videos", "SUCCESS"),
    ("Audio", "WARNING"),
    ("Documents", "MUTED"),
    ("Other", "HOVER"),
)

CATEGORY_UNAVAILABLE = (
    "Per-category sizes were not reported by this build, so no breakdown is "
    "shown. The /data totals above are still measured."
)

SD_UNAVAILABLE = (
    "No SD card or external volume was reported by this build. Removable storage "
    "is not exposed to the shell user on every device, so this is expected."
)

SD_NOT_EXPOSED = (
    "SD card information is not exposed to the shell user on non-rooted "
    "Android devices. This is expected behaviour, not an error."
)


def _text(text: str, *, size: int = 12, weight: int | None = None,
          muted: bool = False, wrap: bool = False, mono: bool = False) -> QLabel:
    label = QLabel(text)
    css = [f"color: {T.MUTED if muted else T.TEXT}", f"font-size: {size}px"]
    if weight:
        css.append(f"font-weight: {weight}")
    if mono:
        css.append("font-family: Consolas, 'Cascadia Mono', monospace")
    label.setStyleSheet("; ".join(css) + ";")
    label.setWordWrap(wrap)
    return label


def _section_header(title: str, caption: str = "") -> QWidget:
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(2)
    v.addWidget(_text(title, size=13, weight=600))
    cap = _text(caption, size=11, muted=True, wrap=True)
    cap.setVisible(bool(caption))
    v.addWidget(cap)
    return w


def _divider() -> QFrame:
    line = QFrame()
    line.setFixedWidth(1)
    line.setStyleSheet(f"background: {T.BORDER}; border: none;")
    return line


def _gb(kb: float) -> float:
    return kb / (1024 * 1024)


def _size(kb: float) -> str:
    """Human size for a 1K-block count: GB keeps one decimal, MB/KB none."""
    if kb >= 1024 * 1024:
        return f"{kb / (1024 * 1024):.1f} GB"
    if kb >= 1024:
        return f"{kb / 1024:.0f} MB"
    return f"{kb:.0f} KB"


def _swatch(attr: str) -> QFrame:
    dot = QFrame()
    dot.setFixedSize(8, 8)
    dot.setStyleSheet(
        f"background: {getattr(T, attr, T.MUTED)}; border: none; border-radius: 2px;")
    return dot


class StoragePage(QWidget):
    """Read-only storage information page."""

    refresh_requested = Signal()

    def __init__(self, parent=None, adb=None):
        super().__init__(parent)
        self.setObjectName("page")
        self.sample = {}
        self._adb = adb
        self._running = False
        self._connected = bool(isinstance(getattr(adb, "serial", None), str)
                               and getattr(adb, "serial", None))
        self._has_categories = False
        self._category_values: dict[str, str] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 14, 22, 18)
        outer.setSpacing(12)

        outer.addWidget(self._header())
        outer.addWidget(self._overview_card())
        outer.addWidget(self._breakdown_card())
        outer.addWidget(self._internal_card())
        outer.addWidget(self._external_card())
        outer.addWidget(self._information_card())
        outer.addStretch(1)

        self._apply_empty_state()
        self.set_connection(self._connected)

    # ------------------------------------------------------------ header
    def _header(self) -> QWidget:
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(2, 0, 2, 0)
        h.setSpacing(12)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        col.addWidget(_text("Storage analyzer", size=17, weight=700))
        col.addWidget(_text(
            "Capacity and free space on this device, read live from df. "
            "Read-only — no file is deleted, moved or cached.",
            size=12, muted=True, wrap=True))

        self._conn_pill = Pill("No device", "muted")
        self._conn_pill.setAccessibleName("Device connection")
        self._refresh_btn = QPushButton("Refresh")
        self._refresh_btn.setObjectName("primary")
        self._refresh_btn.setCursor(Qt.PointingHandCursor)
        self._refresh_btn.setAccessibleName("Refresh storage readings")
        self._refresh_btn.clicked.connect(self._refresh)

        h.addLayout(col, 1)
        h.addWidget(self._conn_pill, 0, Qt.AlignVCenter)
        h.addWidget(self._refresh_btn, 0, Qt.AlignVCenter)
        return row

    # ------------------------------------------------------------ overview
    def _overview_card(self) -> Card:
        card = Card(padding=(16, 14, 16, 14), spacing=10)
        card.add(_section_header(
            "Storage overview",
            "Capacity reported by df for /data, with nothing estimated."))

        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(22)

        self._donut = StorageDonut()
        h.addWidget(self._donut, 0, Qt.AlignVCenter)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(4)
        self._summary_pill = Pill("", "muted")
        self._summary_value = _text("No data", size=20, weight=700, wrap=True)
        self._summary_sub = _text("", size=12, muted=True, wrap=True)
        col.addWidget(self._summary_pill, 0, Qt.AlignLeft)
        col.addWidget(self._summary_value)
        col.addWidget(self._summary_sub)
        col.addStretch(1)
        h.addLayout(col, 1)

        facts = QWidget()
        fh = QHBoxLayout(facts)
        fh.setContentsMargins(0, 0, 0, 0)
        fh.setSpacing(18)
        self._fact_total = self._fact(fh, "TOTAL")
        fh.addWidget(_divider())
        self._fact_used = self._fact(fh, "USED")
        fh.addWidget(_divider())
        self._fact_available = self._fact(fh, "AVAILABLE")
        h.addWidget(facts, 0, Qt.AlignVCenter)

        card.add(row)

        self._usage_bar = StorageBar()
        self._usage_bar.setMinimumWidth(200)
        card.add(self._usage_bar)
        return card

    def _fact(self, layout: QHBoxLayout, caption: str) -> QLabel:
        block = QWidget()
        v = QVBoxLayout(block)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(2)
        v.addWidget(_text(caption, size=9, weight=600, muted=True))
        value = _text("—", size=17, weight=700)
        v.addWidget(value)
        layout.addWidget(block, 0, Qt.AlignVCenter)
        return value

    # ------------------------------------------------------------ breakdown
    def _breakdown_card(self) -> Card:
        card = Card(padding=(16, 14, 16, 14), spacing=8)
        card.add(_section_header(
            "Storage breakdown",
            "Per-category sizes appear only when this device reports them."))

        self._cat_bar = StorageBar(height=8)
        card.add(self._cat_bar)

        self._cat_note = _text(CATEGORY_UNAVAILABLE, size=11, muted=True, wrap=True)
        card.add(self._cat_note)

        self._cat_legend = QWidget()
        self._cat_legend_layout = QGridLayout(self._cat_legend)
        self._cat_legend_layout.setContentsMargins(0, 0, 0, 0)
        self._cat_legend_layout.setHorizontalSpacing(24)
        self._cat_legend_layout.setVerticalSpacing(4)
        card.add(self._cat_legend)
        return card

    # ------------------------------------------------------------ internal
    def _internal_card(self) -> Card:
        card = Card(padding=(16, 14, 16, 14), spacing=10)
        card.add(_section_header(
            "Internal storage",
            "/data — the volume applications and the system share."))

        self._int_rows = _Rows()
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(20)
        grid.setVerticalSpacing(12)
        for i, key in enumerate(("Total", "Used", "Available", "Usage", "Free space")):
            grid.addWidget(self._int_rows.cell(key), i // 3, i % 3)
        holder = QWidget()
        holder.setLayout(grid)
        card.add(holder)

        self._warnings_body = _text("", size=12, wrap=True)
        self._warnings_body.setAccessibleName("Storage warnings")
        card.add(self._warnings_body)

        self._usage_note = _text(
            f"Healthy while at least {FREE_WARNING:.0f}% is free · low below "
            f"{FREE_WARNING:.0f}% · critical below {FREE_DANGER:.0f}%.",
            size=10, muted=True, wrap=True)
        card.add(self._usage_note)
        return card

    # ------------------------------------------------------------ external
    def _external_card(self) -> Card:
        card = Card(padding=(16, 14, 16, 14), spacing=8)
        card.add(_section_header(
            "External storage",
            "SD card detection is best-effort: Android does not expose removable "
            "storage to the shell user on every build."))

        head = QWidget()
        h = QHBoxLayout(head)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(10)
        self._sd_body = _text("", size=12, muted=True, wrap=True)
        self._sd_pill = Pill("", "muted")
        self._sd_pill.setAccessibleName("External storage state")
        h.addWidget(self._sd_body, 1)
        h.addWidget(self._sd_pill, 0, Qt.AlignTop)
        card.add(head)

        self._sd_rows = _Rows()
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(28)
        grid.setVerticalSpacing(6)
        for i, key in enumerate(("SD total", "SD used", "SD available", "Mount point")):
            grid.addWidget(self._sd_rows.row(key), i // 2, i % 2)
        holder = QWidget()
        holder.setLayout(grid)
        card.add(holder)
        return card

    # ------------------------------------------------------------ information
    def _information_card(self) -> Card:
        card = Card(padding=(16, 14, 16, 14), spacing=10)
        card.add(_section_header(
            "Storage information",
            "Raw values as reported by the device. Missing fields stay blank "
            "rather than being estimated."))

        self._tech_rows = _Rows()
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(28)
        grid.setVerticalSpacing(6)
        fields = ("Filesystem", "Mount point", "Reported total", "Reported used",
                  "Reported available", "Use reported by df")
        for i, key in enumerate(fields):
            grid.addWidget(self._tech_rows.row(key), i // 2, i % 2)
        holder = QWidget()
        holder.setLayout(grid)
        card.add(holder)
        # The raw rows are full-width: they are long lines, not short values.
        card.add(self._tech_rows.block("Raw df row"))
        card.add(self._tech_rows.block("External volume"))
        return card

    # ------------------------------------------------------------ state
    def _apply_empty_state(self) -> None:
        """Neutral state: nothing has been read yet."""
        self._donut.set_usage(None, None)
        self._summary_value.setText("No data")
        self._summary_value.setStyleSheet(f"color: {T.TEXT}; font-size: 20px; font-weight: 700;")
        self._summary_sub.setText("Connect the device and press Refresh.")
        self._summary_pill.set_tone("muted")
        self._summary_pill.set_text("No device")
        for fact in (self._fact_total, self._fact_used, self._fact_available):
            fact.setText("—")
        self._usage_bar.set_segments([], None)
        self._int_rows.set_all("—")
        self._warnings_body.setText("")
        self._warnings_body.setStyleSheet(f"color: {T.MUTED}; font-size: 12px;")
        self._sd_body.setText(SD_NOT_EXPOSED)
        self._sd_pill.set_tone("muted")
        self._sd_pill.set_text("N/A")
        self._sd_rows.set_all("—")
        self._set_categories(None, None)
        self._tech_rows.set_all("—")

    def clear(self) -> None:
        """Drop every reading (used when the device disconnects)."""
        self.sample = {}
        self._apply_empty_state()
        self.set_connection(False)

    def set_connection(self, connected: bool, detail: str = "") -> None:
        """Update the device-connection indicator in the header."""
        self._connected = bool(connected)
        self._conn_pill.set_tone("success" if connected else "muted")
        self._conn_pill.set_text("Device connected" if connected else "No device")
        self._conn_pill.setToolTip(detail if connected and detail else "No ADB session")

    def set_sample(self, sample: dict):
        """Update the page from a live sample."""
        self.sample = sample or {}
        s = self.sample
        self._set_external(s.get("external"))
        self._set_technical(s)

        disk = s.get("disk")
        if disk is None:
            self._show_unavailable(
                "Storage usage was not exposed by the device "
                "(/data usage was not readable from df).")
            self._set_categories(s.get("storage_categories"), None)
            return

        total_kb, used_kb, free_kb = disk
        if total_kb <= 0:
            self._show_unavailable("The device reported unusable storage numbers.")
            self._set_categories(s.get("storage_categories"), None)
            return

        total_gb, used_gb, free_gb = _gb(total_kb), _gb(used_kb), _gb(free_kb)
        used_pct = 100 * used_kb / total_kb
        free_pct = 100 * free_kb / total_kb

        # -- Overview
        self._donut.set_usage(used_pct, free_pct)
        self._summary_value.setText(f"{used_pct:.0f}% used")
        self._summary_sub.setText(
            f"{used_gb:.1f} GB used of {total_gb:.1f} GB · "
            f"{free_gb:.1f} GB free ({free_pct:.0f}%)")

        if free_pct < FREE_DANGER:
            tone, label = "danger", "Critical"
        elif free_pct < FREE_WARNING:
            tone, label = "warning", "Low space"
        else:
            tone, label = "success", "Healthy"
        self._summary_pill.set_tone(tone)
        self._summary_pill.set_text(label)
        self._summary_value.setStyleSheet(
            f"color: {tone_color(tone)}; font-size: 20px; font-weight: 700;")

        self._fact_total.setText(f"{total_gb:.1f} GB")
        self._fact_used.setText(f"{used_gb:.1f} GB")
        self._fact_available.setText(f"{free_gb:.1f} GB")
        self._usage_bar.set_segments(
            [("Used", used_kb, storage_tone(free_pct)), ("Free", free_kb, "TRACK")],
            total_kb)

        # -- Internal storage rows (same figures the page always showed)
        self._int_rows.set("Total", f"{total_gb:.1f} GB")
        self._int_rows.set("Used", f"{used_gb:.1f} GB")
        self._int_rows.set("Available", f"{free_gb:.1f} GB")
        self._int_rows.set("Usage", f"{used_pct:.0f}%")
        self._int_rows.set("Free space", f"{free_gb:.1f} GB ({free_pct:.0f}%)")

        # -- Breakdown and warnings
        self._set_categories(s.get("storage_categories"), used_kb)
        self._set_warnings(free_pct, free_gb, total_gb)

    def _show_unavailable(self, reason: str) -> None:
        """Disk data is missing: say so, never render it as 0 % usage."""
        self._donut.set_usage(None, None)
        self._summary_value.setText("Not available")
        self._summary_value.setStyleSheet(
            f"color: {T.MUTED}; font-size: 20px; font-weight: 700;")
        self._summary_sub.setText(reason)
        self._summary_pill.set_tone("muted")
        self._summary_pill.set_text("Unavailable")
        for fact in (self._fact_total, self._fact_used, self._fact_available):
            fact.setText("—")
        self._usage_bar.set_segments([], None)
        self._int_rows.set_all("—")
        self._warnings_body.setText("")
        self._warnings_body.setStyleSheet(f"color: {T.MUTED}; font-size: 12px;")

    def _set_warnings(self, free_pct: float, free_gb: float, total_gb: float) -> None:
        parts: list[str] = []
        tone = "success"
        if free_pct < FREE_DANGER:
            tone = "danger"
            parts.append(
                f"Critical: Only {free_gb:.1f} GB free ({free_pct:.0f}% of "
                f"{total_gb:.1f} GB). Very little free space remains; this can "
                "affect performance and system updates.")
        elif free_pct < FREE_WARNING:
            tone = "warning"
            parts.append(
                f"Warning: Only {free_gb:.1f} GB free ({free_pct:.0f}% of "
                f"{total_gb:.1f} GB). Free space is getting low.")
        if total_gb < 8:
            if tone == "success":
                tone = "warning"
            parts.append(
                f"Note: Internal storage is small ({total_gb:.1f} GB total). "
                "Manage storage carefully.")
        if parts:
            self._warnings_body.setText(" · ".join(parts))
        else:
            self._warnings_body.setText("No storage warnings.")
        self._warnings_body.setStyleSheet(
            f"color: {tone_color(tone)}; font-size: 12px;")

    # -- breakdown ---------------------------------------------------
    def _set_categories(self, categories, used_kb: float | None) -> None:
        while self._cat_legend_layout.count():
            item = self._cat_legend_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._category_values = {}
        self._has_categories = False

        if not isinstance(categories, dict) or not categories:
            self._cat_note.setText(CATEGORY_UNAVAILABLE)
            self._cat_note.setVisible(True)
            self._cat_bar.setVisible(False)
            return

        found: list[tuple[str, float, str]] = []
        used_keys = set()
        for name, attr in CATEGORY_ORDER:
            for key, value in categories.items():
                if str(key).lower() == name.lower() and isinstance(value, (int, float)) \
                        and not isinstance(value, bool) and value > 0:
                    found.append((name, float(value), attr))
                    used_keys.add(key)
        for key, value in categories.items():
            if key in used_keys:
                continue
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
                found.append((str(key), float(value), "MUTED"))

        if not found:
            self._cat_note.setText(CATEGORY_UNAVAILABLE)
            self._cat_note.setVisible(True)
            self._cat_bar.setVisible(False)
            return

        self._has_categories = True
        self._cat_note.setVisible(False)
        self._cat_bar.setVisible(True)
        # Measure the segments against the used total when it is known, so an
        # unreported remainder stays as an empty part of the bar instead of
        # being stretched into a misleading full-width composition.
        known = sum(value for _, value, _ in found)
        total = used_kb if used_kb and known <= used_kb else known
        self._cat_bar.set_segments(found, total)

        for i, (name, value, attr) in enumerate(found):
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(8)
            h.addWidget(_swatch(attr))
            h.addWidget(_text(name, size=12))
            h.addStretch(1)
            share = f" · {value / used_kb * 100:.0f}% of used" if used_kb else ""
            size_text = _text(_size(value) + share, size=12, weight=600)
            h.addWidget(size_text)
            self._cat_legend_layout.addWidget(row, i // 2, i % 2)
            self._category_values[name] = size_text.text()

    # -- external ----------------------------------------------------
    def _set_external(self, external) -> None:
        """Render the external volume only when the sample carries one."""
        for key in ("SD total", "SD used", "SD available", "Mount point"):
            self._sd_rows.set(key, "—")

        if not external:
            self._sd_body.setText(SD_UNAVAILABLE)
            self._sd_pill.set_tone("muted")
            self._sd_pill.set_text("Not detected")
            return

        if not isinstance(external, dict):
            self._sd_body.setText("The external volume report could not be read.")
            self._sd_pill.set_tone("muted")
            self._sd_pill.set_text("Unreadable")
            return

        label = external.get("label") or "SD card"
        path = external.get("path") or external.get("mount") or ""
        mounted = external.get("mounted", True)
        readable = external.get("readable", True)

        if not mounted:
            self._sd_body.setText(
                f"{label} was detected{' at ' + path if path else ''} but is not "
                "mounted, so its capacity cannot be read.")
            self._sd_pill.set_tone("warning")
            self._sd_pill.set_text("Not mounted")
            return

        total = external.get("total_kb")
        used = external.get("used_kb")
        free = external.get("free_kb")
        if not readable or not isinstance(total, (int, float)) or total <= 0:
            self._sd_body.setText(
                f"{label} is mounted{' at ' + path if path else ''} but its "
                "capacity was not readable.")
            self._sd_pill.set_tone("warning")
            self._sd_pill.set_text("Unreadable")
            return

        self._sd_pill.set_tone("success")
        self._sd_pill.set_text("Mounted")
        self._sd_body.setText(
            f"{label} is mounted{' at ' + path if path else ''}; capacity is "
            "reported by the device.")
        self._sd_rows.set("SD total", _size(total))
        if isinstance(used, (int, float)):
            self._sd_rows.set("SD used", _size(used))
        if isinstance(free, (int, float)):
            self._sd_rows.set("SD available", _size(free))
        self._sd_rows.set("Mount point", path or "—")

    # -- technical ---------------------------------------------------
    def _set_technical(self, s: dict) -> None:
        rows = [r for r in (s.get("df_raw") or []) if isinstance(r, str)]
        data = rows[-1] if rows else ""
        parts = data.split()
        if len(parts) >= 6:
            self._tech_rows.set("Filesystem", parts[0])
            self._tech_rows.set("Mount point", parts[-1])
            self._tech_rows.set("Reported total", f"{parts[1]} KB")
            self._tech_rows.set("Reported used", f"{parts[2]} KB")
            self._tech_rows.set("Reported available", f"{parts[3]} KB")
            self._tech_rows.set("Use reported by df", parts[4])
            self._tech_rows.set("Raw df row", data)
        else:
            for key in ("Filesystem", "Mount point", "Reported total",
                        "Reported used", "Reported available",
                        "Use reported by df", "Raw df row"):
                self._tech_rows.set(key, "—")

        ext = s.get("external")
        if isinstance(ext, dict):
            bits = [str(ext.get("path") or ext.get("mount") or "external volume")]
            for key in ("total_kb", "used_kb", "free_kb"):
                value = ext.get(key)
                if isinstance(value, (int, float)):
                    bits.append(f"{key.split('_')[0]} {_size(value)}")
            if ext.get("mounted") is False:
                bits.append("not mounted")
            if ext.get("readable") is False:
                bits.append("not readable")
            self._tech_rows.set("External volume", " · ".join(bits))
        else:
            self._tech_rows.set("External volume", "not reported")

    # ------------------------------------------------------------ refresh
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
                self._summary_sub.setText(f"Refresh failed: {err}")
                return
            if res is None:
                self._apply_empty_state()
                return
            self.set_sample(res)

        run_async(lambda: self._fetch_sample(), done)

    def _fetch_sample(self):
        """Fetch a fresh live sample using the shared ADB instance."""
        from core.adb import Adb
        adb = self._adb
        if adb is None:
            adb = Adb()
        if not adb.path or not adb.serial:
            return None
        try:
            r = adb.sh(P.LIVE, check=False)
            sample, _ = P.parse_live(r.out, None)
            return sample
        except Exception:
            return None


class _Rows:
    """Registry of reading labels used by the page's card grids.

    `cell()` builds a caption + large value block, `row()` a compact technical
    key/value line. Both register their value label under the same key, so a
    caller (and the tests) can update a reading without knowing where it sits.
    """

    def __init__(self):
        self._values: dict[str, QLabel] = {}

    def cell(self, label: str) -> QWidget:
        block = QWidget()
        v = QVBoxLayout(block)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(2)
        v.addWidget(_text(label, size=10, weight=600, muted=True))
        value = _text("—", size=17, weight=600, wrap=True)
        v.addWidget(value)
        self._values[label] = value
        return block

    def row(self, label: str) -> QWidget:
        line = QWidget()
        h = QHBoxLayout(line)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(10)
        h.addWidget(_text(label, size=11, muted=True))
        h.addStretch(1)
        value = _text("—", size=11, mono=True)
        value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        value.setWordWrap(True)
        h.addWidget(value)
        self._values[label] = value
        return line

    def block(self, label: str) -> QWidget:
        """Caption above a left-aligned, wrapping raw value (long lines)."""
        holder = QWidget()
        v = QVBoxLayout(holder)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(2)
        v.addWidget(_text(label, size=11, muted=True))
        value = _text("—", size=11, mono=True, wrap=True)
        value.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        v.addWidget(value)
        self._values[label] = value
        return holder

    def set(self, label: str, value: str) -> None:
        widget = self._values.get(label)
        if widget is not None:
            widget.setText(value)

    def set_all(self, value: str) -> None:
        for widget in self._values.values():
            widget.setText(value)
