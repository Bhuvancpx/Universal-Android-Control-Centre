"""Diagnostic correlation: relationships between signals that were actually measured.

The engine never talks to the phone and never runs a probe. It receives what the diagnostic
engine already collected -- the findings, their metrics, probe outcomes and the live sample --
and produces :class:`Correlation` objects that describe *relationships between measurements*.

Honesty rules, mirroring :mod:`core.diagnostics_engine`:

  * a correlation is emitted only when at least two readable signals agree; a single value is a
    finding, not a correlation;
  * a measured value that contradicts a correlation prevents it (no false positives);
  * missing, unavailable, restricted or malformed data is listed under ``missing_evidence`` and
    never counted as support;
  * stale sessions cannot produce high confidence;
  * severity says how much the relationship matters, confidence says how sure the evidence is.
    They are computed independently and are never derived from each other;
  * nothing here diagnoses a fault. Wording is deliberately \"may indicate\" / \"possible\".

Rules live in :data:`RULES` as plain functions over :class:`_Signals`, so a new correlation is
one function plus one registry entry.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, Callable, Iterable, Sequence

from .diagnostics import FindingCategory, FindingSeverity, FindingStatus
from .diagnostics_engine import (
    CRITICAL_RAM_PCT,
    CRITICAL_STORAGE_FREE_BYTES,
    HIGH_RAM_PCT,
    HOT_BATTERY_C,
    HOT_ZONE_C,
    LOW_STORAGE_FREE_BYTES,
    MEMORY_PRESSURE_SOME10,
    VERY_HOT_BATTERY_C,
    WEAK_WIFI_RSSI,
)
from .probes import FAILED, RESTRICTED, UNAVAILABLE

# Correlation-specific thresholds. Kept here (not in the analyzers) because they describe how
# strongly two signals must agree before a relationship is reported.
SWAP_PRESSURE_PCT = 60.0          # compressed swap in use that supports memory pressure
LOW_RAM_AVAILABLE_PCT = 12.0      # MemAvailable share that supports memory pressure
NO_PRESSURE_PSI = 2.0             # PSI some avg10 below this means pressure is not present
                                  # (shared with the contradiction check so the two agree)
MANY_INSTALLED_APPS = 60          # weak corroboration only: an upper bound, not open processes
MANY_USER_APPS = 10               # weak corroboration for storage pressure
PING_LOSS_NOTABLE_PCT = 10.0      # packet loss that is worth correlating on its own
PING_LOSS_SUPPORTED_PCT = 5.0     # lower loss only counts next to latency/signal evidence
HIGH_LATENCY_MS = 150.0
VERY_HIGH_LATENCY_MS = 300.0
LOAD_FOR_HEAT_PCT = 60.0          # CPU load that explains heat or drain
FAILED_PROBES_FOR_STABILITY = 3   # repeated tool-level failures before stability is discussed
STALE_AFTER_MINUTES = 180         # an older session is historical evidence, not current state


class CorrelationCategory(Enum):
    """What the relationship is about (not a device subsystem finding category)."""

    MEMORY = "memory"
    STORAGE = "storage"
    THERMAL = "thermal"
    BATTERY = "battery"
    NETWORK = "network"
    SYSTEM = "system"


CATEGORY_LABELS = {
    CorrelationCategory.MEMORY: "Memory pressure",
    CorrelationCategory.STORAGE: "Storage constraints",
    CorrelationCategory.THERMAL: "Thermal",
    CorrelationCategory.BATTERY: "Battery consumption",
    CorrelationCategory.NETWORK: "Network instability",
    CorrelationCategory.SYSTEM: "System stability",
}


class CorrelationSeverity(Enum):
    """How much the relationship matters if it is real."""

    INFORMATIONAL = "informational"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class CorrelationConfidence(Enum):
    """How well the readable evidence supports the relationship."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


SEVERITY_RANK = {
    CorrelationSeverity.CRITICAL: 0,
    CorrelationSeverity.HIGH: 1,
    CorrelationSeverity.MEDIUM: 2,
    CorrelationSeverity.LOW: 3,
    CorrelationSeverity.INFORMATIONAL: 4,
}
CONFIDENCE_RANK = {
    CorrelationConfidence.HIGH: 0,
    CorrelationConfidence.MEDIUM: 1,
    CorrelationConfidence.LOW: 2,
}


@dataclass(frozen=True)
class CorrelationEvidence:
    """One readable measurement that supports a correlation."""

    label: str
    value: str
    source: str = ""                 # probe id or metric path
    status: str = FindingStatus.VERIFIED.name
    measured: bool = True            # False: reported/estimated support, not a verification

    def to_dict(self) -> dict[str, Any]:
        return {"label": self.label, "value": self.value, "source": self.source,
                "status": self.status, "measured": self.measured}


@dataclass
class Correlation:
    """A relationship between measurements, with its evidence and what is still unknown."""

    id: str
    rule_id: str
    title: str
    category: CorrelationCategory
    severity: CorrelationSeverity
    confidence: CorrelationConfidence
    explanation: str
    evidence: tuple[CorrelationEvidence, ...] = ()
    missing_evidence: tuple[str, ...] = ()
    recommended_investigation: tuple[str, ...] = ()
    related_findings: tuple[str, ...] = ()
    related_probes: tuple[str, ...] = ()
    stale: bool = False
    detected_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "rule_id": self.rule_id,
            "title": self.title,
            "category": self.category.name,
            "severity": self.severity.name,
            "confidence": self.confidence.name,
            "explanation": self.explanation,
            "evidence": [e.to_dict() for e in self.evidence],
            "missing_evidence": list(self.missing_evidence),
            "recommended_investigation": list(self.recommended_investigation),
            "related_findings": list(self.related_findings),
            "related_probes": list(self.related_probes),
            "stale": self.stale,
            "detected_at": self.detected_at.isoformat(),
        }


@dataclass
class CorrelationReport:
    """Result of one correlation pass over one diagnostic result."""

    correlations: tuple[Correlation, ...] = ()
    device_serial: str = ""
    generated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    readable_signals: tuple[str, ...] = ()
    notes: str = ""

    def count(self, *severities: CorrelationSeverity) -> int:
        return sum(1 for c in self.correlations if c.severity in severities)

    @property
    def high_priority(self) -> int:
        return self.count(CorrelationSeverity.CRITICAL, CorrelationSeverity.HIGH)

    @property
    def informational(self) -> int:
        return self.count(CorrelationSeverity.INFORMATIONAL, CorrelationSeverity.LOW)

    def by_severity(self, severity: CorrelationSeverity | None) -> list[Correlation]:
        if severity is None:
            return list(self.correlations)
        return [c for c in self.correlations if c.severity == severity]

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_serial": self.device_serial,
            "generated_at": self.generated_at.isoformat(),
            "correlations": [c.to_dict() for c in self.correlations],
            "readable_signals": list(self.readable_signals),
            "notes": self.notes,
        }


# ---------------------------------------------------------------------------#
# Safe value handling
# ---------------------------------------------------------------------------#

def _num(value: Any, *, low: float | None = None, high: float | None = None) -> float | None:
    """A finite float inside optional bounds, or None. Never raises, never guesses."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    if low is not None and number < low:
        return None
    if high is not None and number > high:
        return None
    return number


def _int(value: Any, *, low: int | None = None, high: int | None = None) -> int | None:
    number = _num(value, low=low, high=high)
    return int(number) if number is not None else None


@dataclass
class _Signals:
    """Every readable input, already validated. None means \"not readable\", never zero."""

    serial: str = ""
    timestamp: datetime | None = None
    stale: bool = False

    ram_used_pct: float | None = None
    ram_available_pct: float | None = None
    psi_some10: float | None = None
    swap_used_pct: float | None = None

    storage_free_gb: float | None = None
    storage_used_pct: float | None = None
    app_count: int | None = None
    user_app_count: int | None = None

    cpu_pct: float | None = None
    batt_level: float | None = None
    batt_temp: float | None = None
    batt_status: str = ""
    zone_max: float | None = None
    thermal_status: int | None = None

    wifi_rssi: int | None = None
    ping_loss: float | None = None
    ping_avg_ms: float | None = None

    failed_probes: tuple[str, ...] = ()
    blocked_probes: tuple[str, ...] = ()
    findings: tuple[Any, ...] = ()

    @property
    def measured(self) -> dict[str, Any]:
        fields = ("ram_used_pct", "ram_available_pct", "psi_some10", "swap_used_pct",
                  "storage_free_gb", "storage_used_pct", "app_count", "user_app_count",
                  "cpu_pct", "batt_level", "batt_temp", "zone_max", "thermal_status",
                  "wifi_rssi", "ping_loss", "ping_avg_ms")
        return {name: getattr(self, name) for name in fields if getattr(self, name) is not None}


def _timestamp(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    return None


def _collect(result: Any, snap: Any = None, now: datetime | None = None,
             stale_after_minutes: int = STALE_AFTER_MINUTES) -> _Signals:
    """Read the metrics of an existing result, then overlay richer live values when available."""
    s = _Signals()
    metrics = getattr(result, "metrics", None)
    metrics = dict(metrics) if isinstance(metrics, dict) else {}
    live: dict[str, Any] = {}
    if snap is not None:
        raw_live = getattr(snap, "live", None)
        if isinstance(raw_live, dict):
            live = raw_live

    s.serial = str(getattr(result, "device_serial", "") or getattr(snap, "serial", "") or "")

    def pick(name: str, *keys: str, low: float | None = None, high: float | None = None):
        for source in (live, metrics):
            for key in keys:
                if key in source:
                    value = _num(source.get(key), low=low, high=high)
                    if value is not None:
                        return value
        return None

    s.ram_used_pct = pick("ram", "ram_used_pct", low=0.0, high=100.0)
    s.ram_available_pct = pick("ram_avail_pct", "ram_available_pct", low=0.0, high=100.0)
    s.psi_some10 = pick("psi", "psi_some10", low=0.0, high=100.0)
    s.storage_free_gb = pick("free", "storage_free_gb", low=0.0)
    s.storage_used_pct = pick("used", "storage_used_pct", low=0.0, high=100.0)
    s.cpu_pct = pick("cpu", "cpu_pct", low=0.0, high=100.0)
    s.batt_level = pick("batt_level", low=0.0, high=100.0)
    s.batt_temp = pick("batt_temp", low=-40.0, high=150.0)
    s.zone_max = pick("zone", "zone_max", low=-40.0, high=150.0)

    # Values that only exist in the live sample derived from the raw commands.
    total_kb = _num(live.get("ram_total"), low=1.0)
    avail_kb = _num(live.get("ram_avail"), low=0.0)
    if total_kb and avail_kb is not None:
        s.ram_available_pct = round(100.0 * avail_kb / total_kb, 1)
    swap_total = _num(live.get("swap_total"), low=1.0)
    swap_free = _num(live.get("swap_free"), low=0.0)
    if swap_total is not None and swap_free is not None:
        s.swap_used_pct = round(100.0 * max(0.0, swap_total - swap_free) / swap_total, 1)
    s.thermal_status = _int(live.get("thermal_status"), low=0, high=6)
    status_text = str(live.get("batt_status") or metrics.get("batt_status") or "").strip()
    s.batt_status = status_text

    apps = getattr(snap, "apps", None) or ()
    if not isinstance(metrics.get("app_count"), (int, float)):
        s.app_count = _int(len(apps)) if apps else None
    else:
        s.app_count = _int(metrics.get("app_count"), low=0)
    try:
        s.user_app_count = sum(1 for a in apps if not getattr(a, "system", False)) if apps else None
    except TypeError:
        s.user_app_count = None

    net = getattr(snap, "net", None)
    if isinstance(net, dict):
        s.wifi_rssi = _int(net.get("rssi"), low=-120, high=0)
        ping = net.get("ping")
        if isinstance(ping, dict):
            s.ping_loss = _num(ping.get("loss"), low=0.0, high=100.0)
            s.ping_avg_ms = _num(ping.get("avg"), low=0.0, high=600000.0)

    probes = getattr(snap, "probes", None)
    if isinstance(probes, dict):
        failed, blocked = [], []
        for name, probe in sorted(probes.items()):
            status = getattr(probe, "status", "")
            if status == FAILED:
                failed.append(str(name))
            elif status in (RESTRICTED, UNAVAILABLE):
                blocked.append(str(name))
        s.failed_probes, s.blocked_probes = tuple(failed), tuple(blocked)

    collected: list[Any] = []
    findings = getattr(result, "findings", None)
    if isinstance(findings, dict):
        for bucket in findings.values():
            try:
                collected.extend(bucket or ())
            except TypeError:
                continue
    elif isinstance(findings, (list, tuple)):
        collected.extend(findings)
    s.findings = tuple(f for f in collected if hasattr(f, "severity"))

    s.timestamp = _timestamp(getattr(result, "timestamp", None))
    if s.timestamp is not None:
        reference = _timestamp(now) or datetime.now(timezone.utc)
        s.stale = (reference - s.timestamp) > timedelta(minutes=max(1, stale_after_minutes))
    return s


# ---------------------------------------------------------------------------#
# Building blocks for rules
# ---------------------------------------------------------------------------#

def _ev(label: str, value: str, source: str = "",
        status: str = FindingStatus.VERIFIED.name, measured: bool = True) -> CorrelationEvidence:
    return CorrelationEvidence(label=label, value=value, source=source, status=status,
                               measured=measured)


def _confidence(*supports: str) -> CorrelationConfidence:
    """Confidence from the quality of corroboration, never from severity.

    ``supports`` holds one token per readable supporting signal:
      verified  - an independent measurement (a different probe/command) agreeing with it
      reported  - device-reported, derived, or the same measurement restated
      weak      - useful context only (counts, upper bounds)

    High therefore means \"two independent sources agree\", never \"the number is big\".
    """
    verified = sum(1 for token in supports if token == "verified")
    reported = sum(1 for token in supports if token == "reported")
    weak = sum(1 for token in supports if token == "weak")
    if verified >= 2:
        return CorrelationConfidence.HIGH
    if verified >= 1 and reported >= 1:
        return CorrelationConfidence.MEDIUM
    if reported >= 2:
        return CorrelationConfidence.MEDIUM
    # Weak context (counts, upper bounds) can never raise confidence above low.
    return CorrelationConfidence.LOW


def _apply_staleness(confidence: CorrelationConfidence, stale: bool) -> CorrelationConfidence:
    """A historical session cannot be high confidence; it describes a past state."""
    if stale and confidence is CorrelationConfidence.HIGH:
        return CorrelationConfidence.MEDIUM
    return confidence


def _related(s: _Signals, categories: Iterable[FindingCategory] = (),
             probes: Iterable[str] = ()) -> tuple[str, ...]:
    """Return unique finding/probe IDs that match the given categories or probe IDs.

    This groups findings by their category or ties them to specific probes,
    enabling root-cause grouping and contradiction detection.
    """
    cats, wanted = set(categories), {p for p in probes if p}
    ids: list[str] = []
    for finding in s.findings:
        category = getattr(finding, "category", None)
        probe_id = str(getattr(finding, "probe_identifier", "") or "")
        # A finding belongs to the relationship when its category matches or when the probe it
        # came from is one of the probes this rule reads.
        if category in cats or (probe_id and probe_id in wanted):
            finding_id = str(getattr(finding, "id", "") or "")
            if finding_id and finding_id not in ids:
                ids.append(finding_id)
    return tuple(ids)


# ---------------------------------------------------------------------------#
# Rules
# ---------------------------------------------------------------------------#

def memory_pressure(s: _Signals) -> Correlation | None:
    """High RAM use plus independent pressure evidence (PSI, swap or near-exhaustion."""
    ram = s.ram_used_pct
    if ram is None or ram < HIGH_RAM_PCT:
        return None

    evidence = [_ev("RAM in use", f"{ram:.1f}%", "meminfo")]
    supports = ["verified"]
    psi = s.psi_some10
    if psi is not None:
        if psi < NO_PRESSURE_PSI:
            # Measured pressure contradicts the RAM figure: do not report a relationship.
            # The contradiction check uses the same threshold, so a reading is never both
            # "refused as contradictory" and "too quiet to mention".
            return None
        evidence.append(_ev("Memory pressure stalling tasks (PSI some avg10)", f"{psi:.1f}%", "psi"))
        supports.append("verified" if psi >= MEMORY_PRESSURE_SOME10 else "reported")

    swap = s.swap_used_pct
    if swap is not None and swap >= SWAP_PRESSURE_PCT:
        evidence.append(_ev("Compressed swap in use", f"{swap:.0f}%", "swaps"))
        supports.append("verified")

    available = s.ram_available_pct
    if available is not None and available <= LOW_RAM_AVAILABLE_PCT:
        # Same /proc/meminfo reading as the usage figure: corroboration, not independence.
        evidence.append(_ev("Available memory", f"{available:.1f}% of RAM", "meminfo"))
        supports.append("reported")

    if s.app_count is not None and s.app_count >= MANY_INSTALLED_APPS:
        evidence.append(_ev("Installed apps (upper bound on background activity)",
                          f"{s.app_count}", "pm list packages", measured=False))
        supports.append("weak")

    if len(supports) < 2:
        return None

    severity = (CorrelationSeverity.HIGH
                if ram >= CRITICAL_RAM_PCT and (psi or 0) >= 2 * MEMORY_PRESSURE_SOME10
                else CorrelationSeverity.MEDIUM if len(supports) >= 3
                else CorrelationSeverity.LOW)
    missing = []
    if psi is None:
        missing.append("Memory pressure (PSI) is not readable on this build.")
    if swap is None:
        missing.append("zRAM/swap usage is not readable on this build.")
    missing.append("Per-process memory use needs root; the app count is an upper bound, "
                   "not a count of running background processes.")

    corroboration = "; ".join(f"{e.label.lower()} {e.value}" for e in evidence[1:]) or "no second signal"
    return Correlation(
        id=f"memory_pressure:{s.serial or 'device'}",
        rule_id="memory_pressure",
        title="Potential memory pressure",
        category=CorrelationCategory.MEMORY,
        severity=severity,
        confidence=_confidence(*supports),
        explanation=(f"{ram:.1f}% of RAM is in use and {corroboration}. Together these may indicate "
                     "memory pressure rather than a single noisy reading: apps can be evicted and "
                     "switching back can reload them. This is a relationship between measurements, "
                     "not a confirmed fault."),
        evidence=tuple(evidence), missing_evidence=tuple(missing),
        recommended_investigation=(
            "Open Live monitor and watch RAM and pressure for a minute instead of one sample.",
            "Review which apps stay in the background in App manager.",
        ),
        related_findings=_related(s, (FindingCategory.ME,), ("meminfo", "psi", "swaps")),
        related_probes=("meminfo", "psi", "swaps"))


def storage_constraints(s: _Signals) -> Correlation | None:
    """Little free space together with high utilisation or a large app inventory."""
    free = s.storage_free_gb
    used = s.storage_used_pct
    if free is None:
        return None
    low = free <= LOW_STORAGE_FREE_BYTES / 1024 ** 3
    full = used is not None and used >= 90.0
    if not (low or full):
        return None

    evidence = [_ev("Free space on /data", f"{free:.2f} GB", "df")]
    supports = ["verified"]
    if used is not None:
        evidence.append(_ev("Space in use", f"{used:.0f}%", "df"))
        # Same df row as the free-space figure: it corroborates the value but is not an
        # independent measurement, so it can never raise confidence to "high" on its own.
        supports.append("reported")
    if s.user_app_count is not None and s.user_app_count >= MANY_USER_APPS:
        evidence.append(_ev("User apps installed", f"{s.user_app_count}",
                            "pm list packages -3", measured=False))
        supports.append("weak")

    severity = (CorrelationSeverity.CRITICAL if free <= 0.5 and full
                else CorrelationSeverity.HIGH if free <= 0.5
                else CorrelationSeverity.MEDIUM if low and (full or (used or 0) >= 85.0)
                else CorrelationSeverity.LOW)
    missing = ("Per-app cache and data sizes are not readable for the shell user, so the largest "
               "consumer cannot be identified here.",)
    return Correlation(
        id=f"storage_constraints:{s.serial or 'device'}",
        rule_id="storage_constraints",
        title="Storage constraints",
        category=CorrelationCategory.STORAGE,
        severity=severity,
        confidence=_confidence(*supports),
        explanation=(f"Only {free:.2f} GB is free on the data partition"
                     + (f" with {used:.0f}% already used" if used is not None else "")
                     + ". Low free space limits app updates, camera capture and dexopt, and may "
                       "explain slow writes. The relationship is between measured capacity and "
                       "the installed app inventory, not proof that a specific app is at fault."),
        evidence=tuple(evidence),
        missing_evidence=missing,
        recommended_investigation=("Review large user apps in App manager and remove what you do not use.",
                       "Re-check free space after the cleanup before assuming the trend is fixed."),
        related_findings=_related(s, (FindingCategory.STORAGE,), ("df",)),
        related_probes=("df",))


def thermal_throttling(s: _Signals) -> Correlation | None:
    """Heat plus either an Android-reported thermal status or sustained CPU load."""
    zone, temp = s.zone_max, s.batt_temp
    hot_zone = zone is not None and zone >= HOT_ZONE_C
    hot_battery = temp is not None and temp >= HOT_BATTERY_C
    if not (hot_zone or hot_battery):
        return None

    evidence: list[CorrelationEvidence] = []
    if hot_zone:
        evidence.append(_ev("Hottest thermal zone", f"{zone:.1f} °C", "thermal_zone"))
    if hot_battery:
        evidence.append(_ev("Battery temperature", f"{temp:.1f} °C", "battery_dump"))
    supports = ["verified"]

    status = s.thermal_status
    load = s.cpu_pct
    if status is not None and status >= 3:
        evidence.append(_ev("Android thermal status", f"{status} (severe or worse)", "thermalservice"))
        supports.append("verified")
        severity, confidence = CorrelationSeverity.HIGH, CorrelationConfidence.HIGH
        title = "Thermal throttling reported by Android"
        claim = ("Android's thermal service itself reports throttling, so reduced performance is "
                 "expected rather than inferred from temperature.")
    elif status is not None and status >= 2:
        evidence.append(_ev("Android thermal status", f"{status} (moderate)", "thermalservice"))
        supports.append("verified")
        severity, confidence = CorrelationSeverity.MEDIUM, CorrelationConfidence.MEDIUM
        title = "Possible thermal throttling"
        claim = ("Android reports light-to-moderate thermal pressure, so clocks may already be "
                 "reduced. This is the system's own state, not a temperature-only guess.")
    elif load is not None and load >= LOAD_FOR_HEAT_PCT:
        evidence.append(_ev("CPU load in this sample", f"{load:.0f}%", "proc_stat"))
        supports.append("reported")
        severity, confidence = CorrelationSeverity.LOW, CorrelationConfidence.LOW
        title = "Heat while the CPU is under load"
        claim = ("Heat coincides with high CPU load, which suggests the workload is the source. "
                 "Throttling is NOT confirmed: no thermal status was readable and sustained "
                 "clocks were not measured.")
    else:
        return None

    missing = []
    if status is None:
        missing.append("Android thermal status was not readable, so throttling cannot be confirmed.")
    missing.append("Actual throttled clock speeds and frame rate cannot be measured over ADB.")
    return Correlation(
        id=f"thermal_throttling:{s.serial or 'device'}",
        rule_id="thermal_throttling",
        title=title,
        category=CorrelationCategory.THERMAL,
        severity=severity,
        confidence=confidence,
        explanation=f"{claim} Heat and performance are correlated, not causally proven.",
        evidence=tuple(evidence), missing_evidence=tuple(missing),
        recommended_investigation=("Let the device idle for a few minutes and re-run diagnostics.",
                       "Remove the case and avoid charging during heavy use, then compare again."),
        related_findings=_related(s, (FindingCategory.TH, FindingCategory.CPU),
                                  ("thermal_zone", "thermalservice", "proc_stat")),
        related_probes=("thermal_zone", "thermalservice", "proc_stat"))


def battery_consumption(s: _Signals) -> Correlation | None:
    """Load-driven drain while discharging. No drain rate is invented."""
    if (s.batt_status or "").strip().lower() != "discharging":
        return None
    load = s.cpu_pct
    if load is None or load < LOAD_FOR_HEAT_PCT:
        return None

    evidence = [_ev("Battery state", "discharging", "battery_dump"),
                  _ev("CPU load in this sample", f"{load:.0f}%", "proc_stat")]
    supports = ["verified", "reported"]
    temp = s.batt_temp
    if temp is not None and temp >= HOT_BATTERY_C:
        evidence.append(_ev("Battery temperature", f"{temp:.1f} °C", "battery_dump"))
        supports.append("verified")
    if s.app_count is not None and s.app_count >= MANY_INSTALLED_APPS:
        evidence.append(_ev("Installed apps (upper bound on active apps)", f"{s.app_count}",
                            "pm list packages", measured=False))
        supports.append("weak")
    if len(supports) < 2:
        return None

    severity = (CorrelationSeverity.MEDIUM
                if (temp or 0) >= VERY_HOT_BATTERY_C or load >= 90.0
                else CorrelationSeverity.LOW)
    return Correlation(
        id=f"battery_consumption:{s.serial or 'device'}",
        rule_id="battery_consumption",
        title="Battery drain is likely elevated under load",
        category=CorrelationCategory.BATTERY,
        severity=severity,
        confidence=_confidence(*supports),
        explanation=(f"The phone is discharging while CPU load is {load:.0f}%"
                     + (" and the battery is warm" if temp is not None and temp >= HOT_BATTERY_C else "")
                     + ". High load on battery is the plausible driver of faster drain. The drain "
                       "rate itself was not measured, so no percentage-per-hour figure is claimed."),
        evidence=tuple(evidence),
        missing_evidence=("A drain rate needs two samples over time; this session has one.",
                 "current_now was not used as a drain measurement: it is instantaneous, not a rate.",
                 "Per-app wake-up and wakelock counts are not collected by this build."),
        recommended_investigation=("Watch battery level and CPU load in Live monitor for a few minutes.",
                       "Close apps you are not using and compare the level drop."),
        related_findings=_related(s, (FindingCategory.BA, FindingCategory.CPU),
                                  ("battery_dump", "proc_stat")),
        related_probes=("battery_dump", "proc_stat"))


def network_instability(s: _Signals) -> Correlation | None:
    """Measured packet loss with latency or weak signal. ADB health is never used here."""
    loss = s.ping_loss
    avg = s.ping_avg_ms
    rssi = s.wifi_rssi
    if loss is None:
        return None

    notable_loss = loss >= PING_LOSS_NOTABLE_PCT
    supported_loss = (loss >= PING_LOSS_SUPPORTED_PCT
                      and ((avg is not None and avg >= HIGH_LATENCY_MS)
                           or (rssi is not None and rssi <= WEAK_WIFI_RSSI)))
    slow_link = (avg is not None and avg >= VERY_HIGH_LATENCY_MS
                 and rssi is not None and rssi <= WEAK_WIFI_RSSI)
    if not (notable_loss or supported_loss or slow_link):
        return None

    evidence = [_ev("Packet loss to the test host", f"{loss:.0f}%", "ping")]
    supports = ["verified"]
    if avg is not None:
        # Same ping run as the loss figure, so it corroborates without being independent.
        evidence.append(_ev("Average round-trip time", f"{avg:.0f} ms", "ping"))
        supports.append("reported")
    if rssi is not None:
        evidence.append(_ev("Wi-Fi signal", f"{rssi} dBm", "wifi"))
        supports.append("verified" if rssi <= WEAK_WIFI_RSSI else "reported")

    severity = (CorrelationSeverity.MEDIUM
                if notable_loss or (avg is not None and avg >= VERY_HIGH_LATENCY_MS)
                else CorrelationSeverity.LOW)
    return Correlation(
        id=f"network_instability:{s.serial or 'device'}",
        rule_id="network_instability",
        title="Network instability",
        category=CorrelationCategory.NETWORK,
        severity=severity,
        confidence=_confidence(*supports),
        explanation=(f"The phone measured {loss:.0f}% packet loss"
                     + (f" with {avg:.0f} ms average latency" if avg is not None else "")
                     + (f" on a {rssi} dBm Wi-Fi link" if rssi is not None else "")
                     + ". Loss and latency together usually point at the wireless link or the path "
                       "to the host. USB/ADB connection problems are a separate transport and were "
                       "not used as evidence here."),
        evidence=tuple(evidence),
        missing_evidence=("One ping run is a single sample; sustained loss over minutes was not measured.",
                 "DNS resolution timing and the remote host's health were not isolated."),
        recommended_investigation=("Compare the same test on mobile data to separate the Wi-Fi link from the "
                       "internet path.",
                       "Move closer to the access point and repeat the reachability test."),
        related_findings=_related(s, (FindingCategory.NW, FindingCategory.WI),
                                  ("ping", "wifi")),
        related_probes=("ping",))


def system_stability(s: _Signals) -> Correlation | None:
    """Repeated diagnostic-tool failures. Explicitly not presented as a device fault."""
    failed = s.failed_probes
    if len(failed) < FAILED_PROBES_FOR_STABILITY:
        return None

    evidence = [_ev("Probes that failed to run", f"{len(failed)} of them: " + ", ".join(failed),
                    "probes", status=FindingStatus.FAILED.name, measured=False)]
    if s.blocked_probes:
        evidence.append(_ev("Probes restricted or unavailable", f"{len(s.blocked_probes)}",
                            "probes", status=FindingStatus.RESTRICTED.name, measured=False))
    return Correlation(
        id=f"system_stability:{s.serial or 'device'}",
        rule_id="system_stability",
        title="Diagnostic collection was unreliable",
        category=CorrelationCategory.SYSTEM,
        severity=CorrelationSeverity.INFORMATIONAL,
        # The failed probes are certain, but the entries are tool-level observations rather
        # than independent device measurements, so this is not high confidence.
        confidence=CorrelationConfidence.MEDIUM,
        explanation=(f"{len(failed)} probes failed to produce readable data. That is a tool-level "
                     "failure, not evidence that the device is unstable: it reduces coverage, so "
                     "stability cannot be judged from this session. Application crashes and system "
                     "service restarts are not collected by this build, so no stability verdict is "
                     "given."),
        evidence=tuple(evidence),
        missing_evidence=("Application crash records (logcat / tombstones) are not collected by this build.",
                 "System service restart counters are not read.",
                 "A single session cannot show a repeating pattern."),
        recommended_investigation=("Run diagnostics again; if the same probes fail, the metric cannot be "
                       "assessed on this build.",
                       "Check the ADB connection and the device's authorization state."),
        related_findings=_related(s, (FindingCategory.SERVICES,), tuple(failed)),
        related_probes=tuple(failed))


# ---------------------------------------------------------------------------#
# Public entry point
# ---------------------------------------------------------------------------#

RuleFunc = Callable[[_Signals], "Correlation | None"]

# Ordered registry: a new correlation is one function above plus one entry here.
RULES: tuple[tuple[str, RuleFunc], ...] = (
    ("memory_pressure", memory_pressure),
    ("storage_constraints", storage_constraints),
    ("thermal_throttling", thermal_throttling),
    ("battery_consumption", battery_consumption),
    ("network_instability", network_instability),
    ("system_stability", system_stability),
)


def correlate(result: Any, snap: Any = None, now: datetime | None = None,
              stale_after_minutes: int = STALE_AFTER_MINUTES) -> CorrelationReport:
    """Analyse an existing :class:`DiagnosticResult` (plus its snapshot) into correlations.

    Pure and fast: no ADB, no probes, no file access. Invalid input yields an empty report with a
    note instead of an exception, so the UI can always render something truthful.
    """
    if result is None:
        return CorrelationReport(notes="No diagnostic result is available, so no relationships "
                                       "can be analysed. Run diagnostics first.")
    try:
        signals = _collect(result, snap, now=now, stale_after_minutes=stale_after_minutes)
    except Exception:                                   # malformed third-party input
        return CorrelationReport(notes="The diagnostic result could not be analysed because it is "
                                       "not in the expected format.")

    found: list[Correlation] = []
    seen: set[str] = set()
    for rule_id, rule in RULES:
        try:
            correlation = rule(signals)
        except Exception:                               # one broken rule must not hide the rest
            continue
        if correlation is None or correlation.id in seen:
            continue
        seen.add(correlation.id)
        found.append(correlation)

    # Sort by severity then confidence
    found.sort(key=lambda c: (SEVERITY_RANK[c.severity], CONFIDENCE_RANK[c.confidence],
                              c.category.value))
    readable = tuple(signals.measured)
    note = ("Correlations describe relationships between measurements from this session; they are "
            "not confirmed diagnoses. Missing or restricted data is listed per correlation "
            "instead of being treated as support.")
    if signals.stale:
        note += (f" This diagnostic session is older than {stale_after_minutes} minutes, "
                 "so its values are historical.")
    # Propagate staleness and adjust confidence for each correlation
    for correlation in found:
        correlation.stale = signals.stale
        correlation.confidence = _apply_staleness(correlation.confidence, signals.stale)
        if signals.stale:
            correlation.explanation += " This diagnostic session is older than " + str(stale_after_minutes) + " minutes, so its values are historical."
    return CorrelationReport(correlations=tuple(found), device_serial=signals.serial,
                           generated_at=_timestamp(now) or datetime.now(timezone.utc),
                           readable_signals=readable, notes=note)


__all__ = [
    "CATEGORY_LABELS",
    "CONFIDENCE_RANK",
    "NO_PRESSURE_PSI",
    "Correlation",
    "CorrelationCategory",
    "CorrelationConfidence",
    "CorrelationEvidence",
    "CorrelationReport",
    "CorrelationSeverity",
    "RULES",
    "SEVERITY_RANK",
    "battery_consumption",
    "correlate",
    "memory_pressure",
    "network_instability",
    "storage_constraints",
    "system_stability",
    "thermal_throttling",
]