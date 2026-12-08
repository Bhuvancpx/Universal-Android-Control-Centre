"""Memory Monitor page: read-only memory diagnostics from the LIVE parser.

Sections
--------
Header        title, description, device-connection indicator, Refresh.
RAM overview  large usage donut, assessment, total / used / available / usage.
Breakdown     three non-overlapping buckets (in use, reclaimable cache, free),
              then the overlapping /proc/meminfo categories, reported only.
Swap & zRAM   swap total / used / available, zRAM size and allocation.
Pressure      PSI some / full avg10 with the level explained in words.
Processes     the top processes dumpsys reports, with PSS and PID.
Information   the raw /proc/meminfo values behind the readings.

Accounting rules
----------------
`used = MemTotal - MemAvailable` is the one measured "in use" figure; it already
excludes memory the kernel can reclaim. The breakdown therefore splits the
total into three disjoint buckets:

    in use            = MemTotal - MemAvailable
    reclaimable cache = MemAvailable - MemFree
    free              = MemFree

which add up to MemTotal with no page counted twice. Active / Inactive /
Cached / Buffers / Slab / Shmem overlap each other, so they are listed as the
device reported them and never summed into the bar.

Nothing here is estimated: a missing reading is shown as unavailable, never as
0 % used or a healthy state. The page runs offscreen, never contacts a device
on its own, and is driven by the live sample the monitor already produces.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QPushButton, QVBoxLayout, QWidget)

from core import parsers as P
from .. import tokens as T
from ..components.card import Card
from ..components.memory_parts import (USED_DANGER, USED_WARNING, MemoryBar,
                                       MemoryDonut, memory_tone)
from ..components.pills import Pill, tone_color
from ..widgets import make_table, run_async

# /proc/pressure/memory "some avg10" bands, as used by core.health and
# core.diagnostics: below 1 quiet, 1-5 elevated, 5 and above severe.
PSI_WARNING, PSI_DANGER = 1.0, 5.0

CATEGORY_NOTE = (
    "Linux reports these categories with overlapping contents, so they are "
    "shown as reported and never added together."
)

PROCESS_NOTE = (
    "PSS from dumpsys meminfo. Shared pages are counted inside every process "
    "that maps them, so per-process values do not add up to the system total."
)

PSI_NOTE = (
    "PSI some avg10 is the share of the last 10 seconds in which at least one "
    f"task stalled on memory: below {PSI_WARNING:.2f} is quiet, "
    f"{PSI_WARNING:.2f}–{PSI_DANGER:.2f} is elevated, {PSI_DANGER:.2f} and "
    "above is severe. PSI full is the same measured for every task at once."
)

PROCESS_LIMIT = 25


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


def _mb(kb: float) -> float:
    return kb / 1024


def _mb_text(kb: float | None) -> str:
    """Whole-megabyte label; a missing reading is an em dash, never 0 MB."""
    if not isinstance(kb, (int, float)) or isinstance(kb, bool):
        return "—"
    return f"{_mb(kb):.0f} MB"


def memory_split(total_kb, avail_kb, free_kb) -> dict | None:
    """Split total RAM into disjoint buckets, or None when it cannot be done.

    The three buckets never overlap and always add up to the reported total
    when MemFree is known; `reclaimable`/`free` are None when MemFree was not
    reported, and `used` is still the measured MemTotal - MemAvailable.
    """
    if not isinstance(total_kb, (int, float)) or isinstance(total_kb, bool) or total_kb <= 0:
        return None
    if not isinstance(avail_kb, (int, float)) or isinstance(avail_kb, bool):
        return None
    used = max(0.0, float(total_kb) - float(avail_kb))
    if not isinstance(free_kb, (int, float)) or isinstance(free_kb, bool):
        return {"used": used, "reclaimable": None, "free": None,
                "total": float(total_kb)}
    free = max(0.0, min(float(free_kb), float(avail_kb)))
    return {"used": used, "reclaimable": float(avail_kb) - free, "free": free,
            "total": float(total_kb)}


class MemoryPage(QWidget):
    """Read-only memory information page."""

    refresh_requested = Signal()

    def __init__(self, parent=None, adb=None):
        super().__init__(parent)
        self.setObjectName("page")
        self.sample = {}
        self._adb = adb
        self._running = False
        self._connected = bool(isinstance(getattr(adb, "serial", None), str)
                               and getattr(adb, "serial", None))

        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 14, 22, 18)
        outer.setSpacing(12)

        outer.addWidget(self._header())
        outer.addWidget(self._overview_card())
        outer.addWidget(self._breakdown_card())
        outer.addWidget(self._swap_zram_card())
        outer.addWidget(self._pressure_card())
        outer.addWidget(self._processes_card())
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
        col.addWidget(_text("Memory monitor", size=17, weight=700))
        col.addWidget(_text(
            "RAM, cache, swap and zRAM, memory pressure and the largest "
            "processes, read live from this device. Read-only — nothing is "
            "changed, cleared or killed.",
            size=12, muted=True, wrap=True))

        self._conn_pill = Pill("No device", "muted")
        self._conn_pill.setAccessibleName("Device connection")
        self._refresh_btn = QPushButton("Refresh")
        self._refresh_btn.setObjectName("primary")
        self._refresh_btn.setCursor(Qt.PointingHandCursor)
        self._refresh_btn.setAccessibleName("Refresh memory readings")
        self._refresh_btn.clicked.connect(self._refresh)

        h.addLayout(col, 1)
        h.addWidget(self._conn_pill, 0, Qt.AlignVCenter)
        h.addWidget(self._refresh_btn, 0, Qt.AlignVCenter)

        # Device-level memory notes (LMK props / vm limits) from the static probe.
        self._notes = _text("", size=11, muted=True, wrap=True)
        self._notes.setVisible(False)
        holder = QWidget()
        v = QVBoxLayout(holder)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)
        v.addWidget(row)
        v.addWidget(self._notes)
        return holder

    # ------------------------------------------------------------ overview
    def _overview_card(self) -> Card:
        card = Card(padding=(16, 14, 16, 14), spacing=10)
        card.add(_section_header(
            "RAM overview",
            "Physical memory as reported by /proc/meminfo. In use = total − "
            "available, so reclaimable cache is not counted as used."))

        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(22)

        self._donut = MemoryDonut()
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

        self._usage_bar = MemoryBar(height=10)
        self._usage_bar.setMinimumWidth(200)
        card.add(self._usage_bar)

        self._ram_rows = _Rows()
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(20)
        grid.setVerticalSpacing(12)
        for i, label in enumerate(("Total", "Used", "Available", "Usage", "Cached")):
            grid.addWidget(self._ram_rows.cell(label), i // 3, i % 3)
        holder = QWidget()
        holder.setLayout(grid)
        card.add(holder)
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
            "Memory breakdown",
            "Disjoint buckets that add up to total RAM. No page is counted twice."))

        self._bd_bar = MemoryBar(height=8)
        card.add(self._bd_bar)

        self._bd_rows = _Rows()
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(28)
        grid.setVerticalSpacing(6)
        for i, label in enumerate(("In use", "Reclaimable cache", "Free",
                                   "Reported categories")):
            grid.addWidget(self._bd_rows.row(label), i // 2, i % 2)
        holder = QWidget()
        holder.setLayout(grid)
        card.add(holder)

        self._bd_note = _text("", size=11, muted=True, wrap=True)
        self._bd_note.setAccessibleName("Memory breakdown note")
        card.add(self._bd_note)

        # Overlapping /proc/meminfo categories: reported, never summed.
        self._cat_rows = _Rows()
        cat_grid = QGridLayout()
        cat_grid.setContentsMargins(0, 0, 0, 0)
        cat_grid.setHorizontalSpacing(28)
        cat_grid.setVerticalSpacing(6)
        for i, label in enumerate(("Active", "Inactive", "Cached", "Buffers",
                                   "Slab", "Shared memory")):
            cat_grid.addWidget(self._cat_rows.row(label), i // 2, i % 2)
        cat_holder = QWidget()
        cat_holder.setLayout(cat_grid)
        card.add(cat_holder)
        card.add(_text(CATEGORY_NOTE, size=10, muted=True, wrap=True))
        return card

    # ------------------------------------------------------------ swap / zRAM
    def _swap_zram_card(self) -> Card:
        card = Card(padding=(16, 14, 16, 14), spacing=10)
        card.add(_section_header(
            "Swap and zRAM",
            "zRAM is the compressed block device behind swap on most Android "
            "devices; its size is part of the swap total, so the two are "
            "never added together."))

        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(20)

        swap_col = QVBoxLayout()
        swap_col.setContentsMargins(0, 0, 0, 0)
        swap_col.setSpacing(6)
        swap_col.addWidget(_text("Swap", size=12, weight=600))
        self._swap_rows = _Rows()
        for label in ("Total", "Used", "Free"):
            swap_col.addWidget(self._swap_rows.row(label))
        self._swap_summary = _text("", size=11, muted=True, wrap=True)
        swap_col.addWidget(self._swap_summary)
        h.addLayout(swap_col, 1)
        h.addWidget(_divider())

        zram_col = QVBoxLayout()
        zram_col.setContentsMargins(0, 0, 0, 0)
        zram_col.setSpacing(6)
        zram_col.addWidget(_text("zRAM", size=12, weight=600))
        self._zram_rows = _Rows()
        for label in ("Size", "Used", "Compression"):
            zram_col.addWidget(self._zram_rows.row(label))
        self._zram_note = _text("", size=11, muted=True, wrap=True)
        zram_col.addWidget(self._zram_note)
        h.addLayout(zram_col, 1)

        card.add(row)
        return card

    # ------------------------------------------------------------ pressure
    def _pressure_card(self) -> Card:
        card = Card(padding=(16, 14, 16, 14), spacing=8)
        card.add(_section_header(
            "Memory pressure (PSI)",
            "Stall time caused by memory, from /proc/pressure/memory."))

        head = QWidget()
        h = QHBoxLayout(head)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(10)
        self._psi_some = _text("—", size=14, weight=600, wrap=True)
        self._psi_pill = Pill("", "muted")
        self._psi_pill.setAccessibleName("Memory pressure level")
        h.addWidget(self._psi_some, 1)
        h.addWidget(self._psi_pill, 0, Qt.AlignTop)
        card.add(head)

        self._psi_full = _text("—", size=12, muted=True, wrap=True)
        card.add(self._psi_full)

        self._psi_state = _text("", size=12, wrap=True)
        self._psi_state.setAccessibleName("Memory pressure assessment")
        card.add(self._psi_state)

        card.add(_text(PSI_NOTE, size=10, muted=True, wrap=True))
        return card

    # ------------------------------------------------------------ processes
    def _processes_card(self) -> Card:
        card = Card(padding=(16, 14, 16, 14), spacing=8)
        card.add(_section_header(
            "Process information",
            "The largest processes dumpsys meminfo reports, by PSS."))

        self._proc_summary = _text("", size=12, muted=True, wrap=True)
        card.add(self._proc_summary)

        self._proc_table = make_table(["PSS MB", "Process", "PID"])
        self._proc_table.setMaximumHeight(200)
        card.body.addWidget(self._proc_table)

        card.add(_text(PROCESS_NOTE, size=10, muted=True, wrap=True))
        return card

    # ------------------------------------------------------------ information
    def _information_card(self) -> Card:
        card = Card(padding=(16, 14, 16, 14), spacing=10)
        card.add(_section_header(
            "Memory information",
            "Raw values as the device reported them. Missing fields stay blank "
            "rather than being estimated."))

        self._tech_rows = _Rows()
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(28)
        grid.setVerticalSpacing(6)
        fields = ("MemTotal", "MemFree", "MemAvailable", "Buffers", "Cached",
                  "Slab", "SwapTotal", "SwapFree", "zRAM size", "zRAM used",
                  "PSI some avg10", "PSI full avg10")
        for i, label in enumerate(fields):
            grid.addWidget(self._tech_rows.row(label), i // 2, i % 2)
        holder = QWidget()
        holder.setLayout(grid)
        card.add(holder)
        card.add(self._tech_rows.block("Raw /proc/meminfo"))
        return card

    # ------------------------------------------------------------ state
    def _apply_empty_state(self) -> None:
        """Neutral state: nothing has been read yet."""
        self._donut.set_usage(None)
        self._summary_value.setText("No data")
        self._summary_value.setStyleSheet(
            f"color: {T.TEXT}; font-size: 20px; font-weight: 700;")
        self._summary_sub.setText("Connect the device and press Refresh.")
        self._summary_pill.set_tone("muted")
        self._summary_pill.set_text("No device")
        for fact in (self._fact_total, self._fact_used, self._fact_available):
            fact.setText("—")
        self._usage_bar.set_segments([], None)
        self._ram_rows.set_all("—")
        self._bd_bar.set_segments([], None)
        self._bd_rows.set_all("—")
        self._bd_note.setText("")
        self._cat_rows.set_all("—")
        self._swap_rows.set_all("—")
        self._swap_summary.setText("Swap was not reported.")
        self._swap_summary.setStyleSheet(f"color: {T.MUTED}; font-size: 11px;")
        self._zram_rows.set_all("—")
        self._zram_note.setText("zRAM statistics were not reported.")
        self._zram_note.setStyleSheet(f"color: {T.MUTED}; font-size: 11px;")
        self._psi_some.setText("—")
        self._psi_full.setText("")
        self._psi_pill.set_tone("muted")
        self._psi_pill.set_text("N/A")
        self._psi_state.setText("Memory pressure was not read.")
        self._psi_state.setStyleSheet(f"color: {T.MUTED}; font-size: 12px;")
        self._proc_table.setRowCount(0)
        self._proc_summary.setText("No process information yet.")
        self._tech_rows.set_all("—")

    def clear(self) -> None:
        """Drop every reading so a disconnect cannot leave stale memory values."""
        self.sample = {}
        self._notes.setText("")
        self._notes.setVisible(False)
        self._apply_empty_state()
        self.set_connection(False)

    def set_connection(self, connected: bool, detail: str = "") -> None:
        """Update the device-connection indicator in the header."""
        self._connected = bool(connected)
        self._conn_pill.set_tone("success" if connected else "muted")
        self._conn_pill.set_text("Device connected" if connected else "No device")
        self._conn_pill.setToolTip(detail if connected and detail else "No ADB session")

    def set_notes(self, text: str):
        """Device-level memory notes (LMK properties, vm limits) from the probe."""
        self._notes.setText(text or "")
        self._notes.setVisible(bool(text))

    def set_processes(self, procs):
        """Show the top processes by PSS: list of (MB, name, pid)."""
        rows = [(f"{mb:.0f}", name, pid) for mb, name, pid in (procs or [])[:PROCESS_LIMIT]]
        while self._proc_table.rowCount():
            self._proc_table.removeRow(0)
        from ..widgets import fill_table
        fill_table(self._proc_table, rows)
        count = len(rows)
        if not count:
            self._proc_summary.setText(
                "The device did not report per-process memory for this build.")
            return
        total = sum(float(row[0]) for row in rows)
        shown = f"Top {count} process{'es' if count != 1 else ''}"
        self._proc_summary.setText(
            f"{shown} by PSS · {total:.0f} MB accounted · PID shown for reference.")

    # ------------------------------------------------------------ readings
    def set_sample(self, sample: dict):
        """Update the page from a live sample."""
        self.sample = sample or {}
        s = self.sample
        self._set_technical(s)

        total_kb = s.get("ram_total")
        if not isinstance(total_kb, (int, float)) or isinstance(total_kb, bool) \
                or total_kb <= 0:
            self._show_unavailable(
                "System memory was not exposed (/proc/meminfo was not readable).")
            return

        avail_kb = s.get("ram_avail")
        avail_ok = (isinstance(avail_kb, (int, float))
                    and not isinstance(avail_kb, bool))
        total_mb = _mb(total_kb)
        avail_mb = _mb(avail_kb) if avail_ok else None
        used_mb = (total_mb - avail_mb) if avail_ok else None
        used_pct = s.get("ram_used_pct")
        if isinstance(used_pct, bool) or not isinstance(used_pct, (int, float)):
            used_pct = None

        # -- Overview
        self._donut.set_usage(used_pct)
        if used_pct is not None:
            self._summary_value.setText(f"{used_pct:.0f}% used")
        elif used_mb is not None:
            self._summary_value.setText(f"{used_mb:.0f} MB used")
        else:
            self._summary_value.setText("Usage not reported")

        if used_mb is not None:
            self._summary_sub.setText(
                f"RAM: {used_mb:.0f} MB used of {total_mb:.0f} MB "
                f"({avail_mb:.0f} MB available)")
        else:
            self._summary_sub.setText(
                f"RAM: {total_mb:.0f} MB total · available memory was not reported.")

        if used_pct is None:
            tone, label = "muted", "Partial"
        elif used_pct >= USED_DANGER:
            tone, label = "danger", "Very high"
        elif used_pct >= USED_WARNING:
            tone, label = "warning", "High usage"
        else:
            tone, label = "success", "Normal"
        self._summary_pill.set_tone(tone)
        self._summary_pill.set_text(label)
        self._summary_value.setStyleSheet(
            f"color: {tone_color(tone) if used_pct is not None else T.TEXT}; "
            "font-size: 20px; font-weight: 700;")

        self._fact_total.setText(f"{total_mb:.0f} MB")
        self._fact_used.setText("—" if used_mb is None else f"{used_mb:.0f} MB")
        self._fact_available.setText(
            "—" if avail_mb is None else f"{avail_mb:.0f} MB")

        cached_kb = s.get("cached_kb")
        self._ram_rows.set("Total", f"{total_mb:.0f} MB")
        self._ram_rows.set("Used", "—" if used_mb is None else f"{used_mb:.0f} MB")
        self._ram_rows.set("Available", "—" if avail_mb is None else f"{avail_mb:.0f} MB")
        self._ram_rows.set("Usage", "—" if used_pct is None else f"{used_pct:.0f}%")
        self._ram_rows.set("Cached", _mb_text(cached_kb) if cached_kb else "—")

        # -- Composition (overview bar + breakdown)
        split = memory_split(total_kb, avail_kb, s.get("mem_free_kb"))
        tone_hex = memory_tone(used_pct if used_pct is not None else None)
        if split is not None:
            self._usage_bar.set_segments(
                [("In use", split["used"], tone_hex)] +
                ([("Free", split["free"], "TRACK")] if split["free"] else []),
                total_kb)
            self._bd_bar.set_segments(
                [("In use", split["used"], tone_hex),
                 ("Reclaimable", split["reclaimable"] or 0, "INFO"),
                 ("Free", split["free"] or 0, "TRACK")],
                total_kb)
            self._bd_rows.set("In use", self._bucket_text(split["used"], total_kb))
            if split["reclaimable"] is None:
                self._bd_rows.set("Reclaimable cache", "—")
                self._bd_rows.set("Free", "—")
                self._bd_note.setText(
                    "MemFree was not reported, so the composition cannot be "
                    "split further. In-use memory is still measured from "
                    "MemTotal − MemAvailable.")
            else:
                self._bd_rows.set(
                    "Reclaimable cache", self._bucket_text(split["reclaimable"], total_kb))
                self._bd_rows.set("Free", self._bucket_text(split["free"], total_kb))
                total_mb_sum = split["used"] + split["reclaimable"] + split["free"]
                self._bd_note.setText(
                    "In use + reclaimable cache + free = "
                    f"{total_mb_sum / 1024:.0f} MB, the reported total. "
                    "Reclaimable is memory the kernel can free when it needs to.")
        else:
            self._usage_bar.set_segments([], None)
            self._bd_bar.set_segments([], None)
            self._bd_rows.set_all("—")
            self._bd_note.setText(
                "The device did not report enough of MemTotal / MemAvailable / "
                "MemFree to split the total, so no composition is drawn.")

        # -- Overlapping categories, as reported
        self._cat_rows.set("Active", _mb_text(s.get("active_kb")))
        self._cat_rows.set("Inactive", _mb_text(s.get("inactive_kb")))
        self._cat_rows.set("Cached", _mb_text(cached_kb) if cached_kb else "—")
        self._cat_rows.set("Buffers", _mb_text(s.get("buffers_kb")))
        self._cat_rows.set("Slab", _mb_text(s.get("slab_kb")))
        self._cat_rows.set("Shared memory", _mb_text(s.get("shmem_kb")))
        self._bd_rows.set("Reported categories",
                          self._reported_summary(s))

        self._set_swap(s)
        self._set_zram(s)
        self._set_pressure(s)

    def _bucket_text(self, kb: float, total_kb: float) -> str:
        share = (kb / total_kb * 100) if total_kb else 0
        return f"{_mb(kb):.0f} MB · {share:.0f}%"

    def _reported_summary(self, s: dict) -> str:
        """A one-line hint of which overlapping categories were reported."""
        keys = (("Active", s.get("active_kb")), ("Inactive", s.get("inactive_kb")),
                ("Buffers", s.get("buffers_kb")), ("Slab", s.get("slab_kb")),
                ("Shmem", s.get("shmem_kb")))
        found = [name for name, value in keys
                 if isinstance(value, (int, float)) and not isinstance(value, bool)]
        if not found:
            return "none reported"
        return f"{len(found)} reported: " + ", ".join(found)

    def _show_unavailable(self, reason: str) -> None:
        """Memory data is missing: say so, never render it as 0 % usage."""
        self._donut.set_usage(None)
        self._summary_value.setText("Not available")
        self._summary_value.setStyleSheet(
            f"color: {T.MUTED}; font-size: 20px; font-weight: 700;")
        self._summary_sub.setText(reason)
        self._summary_pill.set_tone("muted")
        self._summary_pill.set_text("Unavailable")
        for fact in (self._fact_total, self._fact_used, self._fact_available):
            fact.setText("—")
        self._usage_bar.set_segments([], None)
        self._ram_rows.set_all("—")
        self._bd_bar.set_segments([], None)
        self._bd_rows.set_all("—")
        self._bd_note.setText("")
        self._cat_rows.set_all("—")
        self._set_swap({})
        self._set_zram({})
        self._set_pressure({})

    # -- swap / zRAM ---------------------------------------------------
    def _set_swap(self, s: dict) -> None:
        swap_total = s.get("swap_total")
        swap_free = s.get("swap_free")
        known = (isinstance(swap_total, (int, float))
                 and not isinstance(swap_total, bool) and swap_total > 0)
        if not known:
            self._swap_rows.set_all("—")
            self._swap_summary.setText(
                "No swap device was reported by this build, so swap usage is "
                "unavailable rather than 0 MB.")
            self._swap_summary.setStyleSheet(f"color: {T.MUTED}; font-size: 11px;")
            return

        free = swap_free if isinstance(swap_free, (int, float)) \
            and not isinstance(swap_free, bool) else None
        used = (swap_total - free) if free is not None else None
        self._swap_rows.set("Total", _mb_text(swap_total))
        self._swap_rows.set("Used", _mb_text(used))
        self._swap_rows.set("Free", _mb_text(free))
        if free is None:
            self._swap_summary.setText(
                "SwapFree was not reported, so swap usage cannot be measured.")
            self._swap_summary.setStyleSheet(f"color: {T.MUTED}; font-size: 11px;")
            return
        pct = used / swap_total * 100 if swap_total else 0
        self._swap_summary.setText(
            f"Available: {_mb(free):.0f} MB of {_mb(swap_total):.0f} MB free "
            f"({pct:.0f}% used).")
        self._swap_summary.setStyleSheet(
            f"color: {T.WARNING if pct >= 75 else T.MUTED}; font-size: 11px;")

    def _set_zram(self, s: dict) -> None:
        size = s.get("zram_size")
        used = s.get("zram_used")
        if not isinstance(size, (int, float)) or isinstance(size, bool) or size <= 0:
            self._zram_rows.set_all("—")
            self._zram_note.setText(
                "zRAM was not reported by this build. That is expected on "
                "devices that swap to a partition instead of compressed RAM.")
            self._zram_note.setStyleSheet(f"color: {T.MUTED}; font-size: 11px;")
            return
        used = used if isinstance(used, (int, float)) and not isinstance(used, bool) else None
        comp = (used / size * 100) if used is not None and size else None
        self._zram_rows.set("Size", _mb_text(size))
        self._zram_rows.set("Used", _mb_text(used))
        self._zram_rows.set("Compression", "—" if comp is None else f"{comp:.0f}%")
        if comp is None:
            self._zram_note.setText(
                "The zRAM device size was reported but its used blocks were not.")
            self._zram_note.setStyleSheet(f"color: {T.MUTED}; font-size: 11px;")
        else:
            self._zram_note.setText(
                f"{_mb(used):.0f} MB of {_mb(size):.0f} MB zRAM allocated. "
                "This space is also counted in the swap total above.")
            self._zram_note.setStyleSheet(
                f"color: {T.WARNING if comp >= 75 else T.MUTED}; font-size: 11px;")

    # -- pressure ------------------------------------------------------
    def _set_pressure(self, s: dict) -> None:
        some = s.get("psi_some10")
        full = s.get("psi_full10")
        some_ok = isinstance(some, (int, float)) and not isinstance(some, bool)
        full_ok = isinstance(full, (int, float)) and not isinstance(full, bool)

        if some_ok:
            self._psi_some.setText(f"PSI some avg10: {some:.2f}")
        elif isinstance(s, dict) and s:
            self._psi_some.setText("Memory pressure (PSI some) not exposed")
        else:
            self._psi_some.setText("—")

        # `_psi_full` carries the full reading only when some is unavailable;
        # otherwise the two are on one line and the second label stays empty.
        if some_ok and full_ok:
            self._psi_some.setText(
                f"PSI some avg10: {some:.2f} · full avg10: {full:.2f}")
            self._psi_full.setText("")
        elif not some_ok and full_ok:
            self._psi_full.setText(f"PSI full avg10: {full:.2f}")
        elif s:
            self._psi_full.setText("Memory pressure (PSI full) not exposed")
        else:
            self._psi_full.setText("")

        if some_ok:
            if some >= PSI_DANGER:
                tone, label = "danger", "Severe"
                state = ("Severe: tasks are stalling on memory for a large share "
                         "of the time. Background processes are being killed or "
                         "the device will feel unresponsive.")
            elif some >= PSI_WARNING:
                tone, label = "warning", "Elevated"
                state = ("Elevated: some tasks wait on memory reclaim. Normal "
                         "under heavy load; persistent readings suggest memory "
                         "is over-committed.")
            else:
                tone, label = "success", "Normal"
                state = ("Low: memory reclaim is rarely stalling a task, so the "
                         "system is keeping up with the current workload.")
            self._psi_pill.set_tone(tone)
            self._psi_pill.set_text(label)
            self._psi_state.setText(state)
            self._psi_state.setStyleSheet(f"color: {tone_color(tone)}; font-size: 12px;")
        elif full_ok:
            self._psi_pill.set_tone("muted")
            self._psi_pill.set_text("Partial")
            self._psi_state.setText(
                "Only the full PSI average was exposed, so no pressure level is "
                "claimed here.")
            self._psi_state.setStyleSheet(f"color: {T.MUTED}; font-size: 12px;")
        else:
            self._psi_pill.set_tone("muted")
            self._psi_pill.set_text("N/A")
            if s:
                self._psi_state.setText(
                    "This device does not expose PSI, so memory pressure is "
                    "unavailable. RAM usage above is still measured.")
            else:
                self._psi_state.setText("Memory pressure was not read.")
            self._psi_state.setStyleSheet(f"color: {T.MUTED}; font-size: 12px;")

    # -- technical -----------------------------------------------------
    def _set_technical(self, s: dict) -> None:
        for label, key in (("MemTotal", "ram_total"), ("MemFree", "mem_free_kb"),
                           ("MemAvailable", "ram_avail"), ("Buffers", "buffers_kb"),
                           ("Cached", "cached_kb"), ("Slab", "slab_kb"),
                           ("SwapTotal", "swap_total"), ("SwapFree", "swap_free"),
                           ("zRAM size", "zram_size"), ("zRAM used", "zram_used")):
            value = s.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                self._tech_rows.set(label, f"{int(value):,} kB")
            else:
                self._tech_rows.set(label, "—")

        for label, key in (("PSI some avg10", "psi_some10"),
                           ("PSI full avg10", "psi_full10")):
            value = s.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                self._tech_rows.set(label, f"{value:.2f}")
            else:
                self._tech_rows.set(label, "—")

        raw = [line for line in (s.get("meminfo_raw") or [])
               if isinstance(line, str) and line]
        if raw:
            shown = raw[:12]
            more = f"\n… {len(raw) - len(shown)} more lines" if len(raw) > len(shown) else ""
            self._tech_rows.set("Raw /proc/meminfo", "\n".join(shown) + more)
        else:
            self._tech_rows.set("Raw /proc/meminfo", "—")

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
            sample, procs = res
            self.set_sample(sample)
            self.set_processes(procs)

        run_async(lambda: self._fetch_sample(), done)

    def _fetch_sample(self):
        """Fetch a live sample plus the top processes using the shared ADB instance."""
        from core.adb import Adb
        adb = self._adb
        if adb is None:
            adb = Adb()
        if not adb.path or not adb.serial:
            return None
        try:
            r = adb.sh(P.LIVE, check=False)
            sample, _ = P.parse_live(r.out, None)
        except Exception:
            return None
        try:
            procs = P.parse_procs(adb.sh(P.MEMINFO_PROCS, timeout=40, check=False).out)
        except Exception:
            # The process list is optional: a live memory sample still counts.
            procs = []
        return sample, procs


class _Rows:
    """Registry of reading labels used by the page's card grids.

    `cell()` builds a caption + large value block, `row()` a compact
    key/value line, `block()` a caption above a wrapping raw value. All three
    register their value label under the same key so a reading can be updated
    (and asserted) without knowing where it sits.
    """

    def __init__(self):
        self._labels: dict[str, QLabel] = {}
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
        self._labels[label] = _text(label, size=11, muted=True)
        h.addWidget(self._labels[label])
        h.addStretch(1)
        value = _text("—", size=11, mono=True)
        value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        value.setWordWrap(True)
        h.addWidget(value)
        self._values[label] = value
        return line

    def block(self, label: str) -> QWidget:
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
