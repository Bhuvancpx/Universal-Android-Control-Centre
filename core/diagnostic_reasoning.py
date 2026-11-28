"""Evidence-based diagnostic reasoning on top of the correlation engine.

The correlation engine answers "which measurements agree?". This module adds the reasoning
layer without changing that engine:

  * contradictions   - measurements that disagree with each other or with the device's own
                       reported state, reported instead of silently dropped;
  * root-cause groups - several correlations that share the same probe, which means one
                       measured source explains more than one relationship;
  * historical comparison - metric deltas and rule changes against previous sessions of the
                       same device.

Nothing is inferred without a readable measurement. A contradiction is a statement about the
data, not a diagnosis: missing data cannot contradict anything.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Sequence

from .correlation_engine import (
    NO_PRESSURE_PSI,
    Correlation,
    CorrelationReport,
    CorrelationSeverity,
    _collect,
    correlate,
)
from .diagnostics_engine import CRITICAL_RAM_PCT, HIGH_RAM_PCT, HOT_BATTERY_C, HOT_ZONE_C

# Thresholds for the contradiction checks. Conservative on purpose: a contradiction is only
# reported when two readable values genuinely disagree.
# High RAM use with essentially no pressure. The correlation rule refuses a memory-pressure
# relationship below the same value, so the two checks cannot disagree about one reading.
RAM_DISAGREEMENT_PSI = NO_PRESSURE_PSI
DISK_ACCOUNTING_TOLERANCE = 0.08    # allow 8% for filesystem overhead rounding
PATCH_AGE_WARNING_DAYS = 365

HISTORY_METRICS = (
    ("cpu_pct", "CPU load", "%"),
    ("ram_used_pct", "RAM in use", "%"),
    ("storage_free_gb", "Free storage", "GB"),
    ("batt_temp", "Battery temperature", "°C"),
    ("batt_level", "Battery level", "%"),
    ("zone_max", "Hottest zone", "°C"),
)


@dataclass(frozen=True)
class Contradiction:
    """Two readable values that do not agree. Not a fault, a data-quality statement."""

    id: str
    title: str
    explanation: str
    signals: tuple[str, ...] = ()
    severity: str = "INFORMATIONAL"
    measured: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "title": self.title, "explanation": self.explanation,
                "signals": list(self.signals), "severity": self.severity,
                "measured": self.measured}


@dataclass(frozen=True)
class RootCauseGroup:
    """Several correlations that share one measured source."""

    id: str
    title: str
    explanation: str
    rule_ids: tuple[str, ...] = ()
    shared_probes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "title": self.title, "explanation": self.explanation,
                "rule_ids": list(self.rule_ids), "shared_probes": list(self.shared_probes)}


@dataclass
class HistoricalComparison:
    """What changed between the newest session and the one before it."""

    compared: bool = False
    previous_at: str = ""
    current_at: str = ""
    sessions: int = 0
    metric_deltas: dict[str, dict[str, Any]] = field(default_factory=dict)
    new_rules: tuple[str, ...] = ()
    resolved_rules: tuple[str, ...] = ()
    new_findings: tuple[str, ...] = ()
    resolved_findings: tuple[str, ...] = ()
    summary_deltas: dict[str, Any] = field(default_factory=dict)
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "compared": self.compared,
            "previous_at": self.previous_at,
            "current_at": self.current_at,
            "sessions": self.sessions,
            "metric_deltas": dict(self.metric_deltas),
            "new_rules": list(self.new_rules),
            "resolved_rules": list(self.resolved_rules),
            "new_findings": list(self.new_findings),
            "resolved_findings": list(self.resolved_findings),
            "summary_deltas": dict(self.summary_deltas),
            "notes": self.notes,
        }


@dataclass
class ReasoningReport:
    correlations: CorrelationReport = field(default_factory=CorrelationReport)
    contradictions: tuple[Contradiction, ...] = ()
    root_causes: tuple[RootCauseGroup, ...] = ()
    history: HistoricalComparison = field(default_factory=HistoricalComparison)
    notes: str = ""

    @property
    def findings(self) -> tuple[Correlation, ...]:
        return self.correlations.correlations

    @property
    def has_data(self) -> bool:
        return bool(self.findings or self.contradictions or self.root_causes)

    def to_dict(self) -> dict[str, Any]:
        return {
            "correlations": self.correlations.to_dict(),
            "contradictions": [c.to_dict() for c in self.contradictions],
            "root_causes": [g.to_dict() for g in self.root_causes],
            "history": self.history.to_dict(),
            "notes": self.notes,
        }


# ---------------------------------------------------------------------------#
# Contradiction checks
# ---------------------------------------------------------------------------#

PROBE_MEMINFO = "meminfo"
PROBE_PSI = "psi"


def _contradiction(rule_id: str, title: str, explanation: str, signals: Sequence[str],
                   severity: str = "INFORMATIONAL") -> Contradiction:
    return Contradiction(id=rule_id, title=title, explanation=explanation,
                         signals=tuple(signals), severity=severity)


def detect_contradictions(result: Any, snap: Any = None) -> tuple[Contradiction, ...]:
    """Find readable values that disagree. An unreadable value never produces one."""
    try:
        signals = _collect(result, snap)
    except Exception:
        return ()
    found: list[Contradiction] = []

    ram, psi = signals.ram_used_pct, signals.psi_some10
    if ram is not None and ram >= HIGH_RAM_PCT and psi is not None and psi < RAM_DISAGREEMENT_PSI:
        found.append(_contradiction(
            "ram_without_pressure",
            "High RAM use with little measured memory pressure (context, not a fault)",
            (f"{ram:.1f}% of RAM is in use, but memory pressure (PSI some avg10) is only "
             f"{psi:.1f}%. This is expected on Android: cached and reclaimable pages are counted "
             "as used, so a high RAM figure on its own does not mean the device is short of "
             "memory and does not indicate a memory problem. Low pressure is the better signal "
             "that memory is not actually holding the device back, so no memory-pressure "
             "relationship is claimed from these two readings. This note only records that the "
             "two measurements disagree in meaning, not that anything is wrong."),
            (f"RAM in use {ram:.1f}% (includes cached pages)", f"PSI some avg10 {psi:.1f}%"),
            "INFORMATIONAL"))

    zone, thermal = signals.zone_max, signals.thermal_status
    if (zone is not None and zone >= HOT_ZONE_C and thermal is not None and thermal <= 1):
        found.append(_contradiction(
            "heat_without_thermal_pressure",
            "A thermal zone is warm while Android reports no thermal pressure",
            (f"The hottest readable zone is {zone:.1f} °C, but Android's thermal service "
             f"reports status {thermal} (no or light pressure). A single warm zone is often a "
             "sensor near the charger or modem; throttling is not confirmed."),
            (f"hottest zone {zone:.1f} °C", f"thermal status {thermal}"),
            "LOW"))

    battery_status = (signals.batt_status or "").strip().lower()
    powered: list[str] = []
    live = getattr(snap, "live", None) if snap is not None else None
    if isinstance(live, dict):
        powered = [str(p) for p in (live.get("powered") or []) if p]
    if battery_status == "discharging" and powered:
        found.append(_contradiction(
            "battery_state_vs_power",
            "Battery reports discharging while external power is connected",
            ("dumpsys battery reports 'discharging' at the same time as the power supply "
             f"reports {', '.join(powered)} connected. One of the two readings is stale; no "
             "drain conclusion is drawn until they agree."),
            ("battery status discharging", "external power " + ", ".join(powered)),
            "LOW"))

    # df accounting: total should roughly equal used + available.
    if isinstance(live, dict):
        disk = live.get("disk")
        if isinstance(disk, (list, tuple)) and len(disk) >= 3:
            try:
                total, used, avail = float(disk[0]), float(disk[1]), float(disk[2])
            except (TypeError, ValueError):
                total = used = avail = 0.0
            if total > 0:
                drift = abs((used + avail) - total) / total
                if drift > DISK_ACCOUNTING_TOLERANCE:
                    found.append(_contradiction(
                        "disk_accounting",
                        "Storage figures do not add up",
                        (f"df reports {total:.0f} kB total, {used:.0f} kB used and "
                         f"{avail:.0f} kB available ({drift * 100:.0f}% unexplained). Reserved "
                         "blocks or an overlay can explain it, so free-space conclusions are "
                         "reported as approximate."),
                        (f"total {total:.0f} kB", f"used {used:.0f} kB",
                         f"available {avail:.0f} kB"),
                        "INFORMATIONAL"))
    return tuple(found)


# ---------------------------------------------------------------------------#
# Root-cause grouping
# ---------------------------------------------------------------------------#

_PROBE_TITLES = {
    "proc_stat": "CPU load appears in more than one relationship",
    "meminfo": "Memory readings appear in more than one relationship",
    "psi": "Memory pressure appears in more than one relationship",
    "swaps": "Compressed swap appears in more than one relationship",
    "df": "Storage capacity appears in more than one relationship",
    "thermal_zone": "Thermal readings appear in more than one relationship",
    "thermalservice": "Android thermal state appears in more than one relationship",
    "battery_dump": "Battery readings appear in more than one relationship",
    "ping": "Network measurements appear in more than one relationship",
}


def group_root_causes(correlations: Sequence[Correlation]) -> tuple[RootCauseGroup, ...]:
    """Group correlations that share a probe. Only groups of two or more are reported."""
    by_probe: dict[str, list[Correlation]] = {}
    for correlation in correlations:
        for probe in correlation.related_probes:
            if probe:
                by_probe.setdefault(probe, []).append(correlation)
    groups: list[RootCauseGroup] = []
    for probe, items in sorted(by_probe.items()):
        if len(items) < 2:
            continue
        rules = tuple(sorted({c.rule_id for c in items}))
        title = _PROBE_TITLES.get(probe, f"{probe} appears in more than one relationship")
        groups.append(RootCauseGroup(
            id=f"shared:{probe}",
            title=title,
            explanation=(f"{len(items)} correlations ({', '.join(rules)}) all use data from "
                         f"'{probe}'. They may share one cause, but the shared probe alone does "
                         "not prove which cause it is."),
            rule_ids=rules, shared_probes=(probe,)))
    return tuple(groups)


# ---------------------------------------------------------------------------#
# Historical comparison
# ---------------------------------------------------------------------------#

def _session_metrics(session: dict) -> dict[str, Any]:
    metrics = session.get("metrics")
    return dict(metrics) if isinstance(metrics, dict) else {}


def _session_rules(session: dict) -> set[str]:
    rules: set[str] = set()
    correlations = session.get("correlations")
    if isinstance(correlations, dict):
        correlations = correlations.get("correlations")
    if isinstance(correlations, (list, tuple)):
        for row in correlations:
            if isinstance(row, dict) and row.get("rule_id"):
                rules.add(str(row["rule_id"]))
    return rules


def _session_findings(session: dict) -> set[str]:
    findings = ((session.get("result") or {}).get("findings") or {})
    out: set[str] = set()
    if isinstance(findings, dict):
        for rows in findings.values():
            for row in rows or ():
                if isinstance(row, dict):
                    out.add(str(row.get("detected_condition") or row.get("finding") or ""))
    return {item for item in out if item}


def _timestamp(session: dict) -> str:
    return str((session.get("result") or {}).get("timestamp") or session.get("saved_at") or "")


def compare_history(history: Sequence[dict] | None,
                    current: dict | None = None) -> HistoricalComparison:
    """Compare the newest two sessions (optionally including a live current one)."""
    sessions = [s for s in (history or ()) if isinstance(s, dict)]
    if current is not None:
        sessions = [current] + sessions
    if len(sessions) < 2:
        return HistoricalComparison(
            compared=False, sessions=len(sessions),
            notes=("Historical comparison needs at least two diagnostic sessions for this "
                   "device. One session is a snapshot, not a trend."))

    previous, newest = sessions[1], sessions[0]
    prev_metrics, new_metrics = _session_metrics(previous), _session_metrics(newest)
    deltas: dict[str, dict[str, Any]] = {}
    for key, label, unit in HISTORY_METRICS:
        before, after = prev_metrics.get(key), new_metrics.get(key)
        if before is None or after is None:
            continue
        try:
            delta = float(after) - float(before)
        except (TypeError, ValueError):
            continue
        deltas[key] = {"label": label, "unit": unit, "previous": before,
                       "current": after, "delta": round(delta, 2)}

    prev_rules, new_rules = _session_rules(previous), _session_rules(newest)
    prev_findings, new_findings = _session_findings(previous), _session_findings(newest)
    prev_health = previous.get("health") or {}
    new_health = newest.get("health") or {}
    summary: dict[str, Any] = {}
    for key in ("score", "coverage", "confidence"):
        before, after = prev_health.get(key), new_health.get(key)
        if isinstance(before, (int, float)) and isinstance(after, (int, float)):
            summary[key] = {"previous": before, "current": after, "delta": after - before}

    return HistoricalComparison(
        compared=True,
        previous_at=_timestamp(previous), current_at=_timestamp(newest),
        sessions=len(sessions),
        metric_deltas=deltas,
        new_rules=tuple(sorted(new_rules - prev_rules)),
        resolved_rules=tuple(sorted(prev_rules - new_rules)),
        new_findings=tuple(sorted(new_findings - prev_findings)),
        resolved_findings=tuple(sorted(prev_findings - new_findings)),
        summary_deltas=summary,
        notes=("Deltas compare the two newest sessions of this device. A change between two "
               "samples can be ordinary variance, not a trend."))


# ---------------------------------------------------------------------------#
# Public entry point
# ---------------------------------------------------------------------------#

def reason(result: Any, snap: Any = None, history: Sequence[dict] | None = None,
           now: datetime | None = None) -> ReasoningReport:
    """Run correlations, contradiction checks and history comparison in one pass."""
    correlations = correlate(result, snap, now=now)
    contradictions = detect_contradictions(result, snap)
    groups = group_root_causes(correlations.correlations)
    # Sessions are already saved before this runs, so the newest entry in ``history`` is this
    # session; comparing it with the one before gives the real delta.
    historical = compare_history(history)

    notes = correlations.notes
    if contradictions:
        notes += (f" {len(contradictions)} contradiction(s) were found between readable values; "
                  "they are reported instead of being resolved silently.")
    if groups:
        notes += (f" {len(groups)} shared-source group(s) link several correlations to the same "
                  "probe.")
    if not historical.compared:
        notes += " " + historical.notes
    return ReasoningReport(correlations=correlations, contradictions=contradictions,
                           root_causes=groups, history=historical, notes=notes)


__all__ = [
    "Contradiction",
    "HistoricalComparison",
    "ReasoningReport",
    "RootCauseGroup",
    "compare_history",
    "detect_contradictions",
    "group_root_causes",
    "reason",
]
