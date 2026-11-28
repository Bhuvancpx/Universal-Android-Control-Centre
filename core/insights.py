"""Device insights engine.

Consumes the structured profile, the capability registry, the manufacturer profile, the
diagnostic result and its correlations, plus session history, and produces actionable
:class:`Insight` objects. It is a real engine: every insight is derived from a concrete value
and lists the value it came from. With no data it returns an empty report that says so instead
of inventing observations.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Sequence

from .capability_registry import CapabilityRegistry, CapabilityStatus
from .device_profile import DeviceProfile, Provenance, security_patch_age_days
from .diagnostic_history import recurring
from .diagnostics import FindingSeverity
from .manufacturer_intel import ManufacturerIntelligence

PATCH_WARNING_DAYS = 365
PATCH_CRITICAL_DAYS = 730
COVERAGE_WARNING_PCT = 60
HISTORY_WINDOW = 10

PRIORITY_RANK = {
    "CRITICAL": 0,
    "HIGH": 1,
    "MEDIUM": 2,
    "LOW": 3,
    "INFORMATIONAL": 4,
}


@dataclass
class Insight:
    """One actionable observation with the evidence that produced it."""

    id: str
    title: str
    summary: str
    category: str
    priority: str = "INFORMATIONAL"
    evidence: tuple[str, ...] = ()
    action: str = ""
    confidence: str = "MEDIUM"
    engine: str = ""
    scope: str = "device"

    @property
    def rank(self) -> int:
        return PRIORITY_RANK.get(self.priority, 9)

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "title": self.title, "summary": self.summary,
                "category": self.category, "priority": self.priority,
                "evidence": list(self.evidence), "action": self.action,
                "confidence": self.confidence, "engine": self.engine, "scope": self.scope}


@dataclass
class InsightsReport:
    insights: tuple[Insight, ...] = ()
    generated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    engines: tuple[str, ...] = ()
    notes: str = ""

    def count(self, *priorities: str) -> int:
        return sum(1 for i in self.insights if i.priority in priorities)

    @property
    def high_priority(self) -> int:
        return self.count("CRITICAL", "HIGH")

    def by_priority(self, priority: str | None = None) -> list[Insight]:
        if priority is None:
            return list(self.insights)
        return [i for i in self.insights if i.priority == priority]

    def to_dict(self) -> dict[str, Any]:
        return {"generated_at": self.generated_at.isoformat(),
                "insights": [i.to_dict() for i in self.insights],
                "engines": list(self.engines), "notes": self.notes}


def _insight(id_: str, title: str, summary: str, category: str, priority: str,
             evidence: Iterable[str], action: str, engine: str,
             confidence: str = "MEDIUM", scope: str = "device") -> Insight:
    return Insight(id=id_, title=title, summary=summary, category=category,
                   priority=priority, evidence=tuple(str(e) for e in evidence if e),
                   action=action, confidence=confidence, engine=engine, scope=scope)


# ---------------------------------------------------------------------------#
# Individual engines
# ---------------------------------------------------------------------------#

def _profile_insights(profile: DeviceProfile | None) -> list[Insight]:
    # With no readable field there is no device to describe; an empty profile is not an insight.
    if profile is None or not profile.fields or profile.known_count == 0:
        return []
    out: list[Insight] = []
    missing = profile.missing()
    unavailable = profile.unavailable()
    if missing:
        out.append(_insight(
            "profile_coverage",
            "Device profile is incomplete",
            (f"{len(missing)} of {len(profile.fields)} profile fields could not be filled "
             f"({len(unavailable)} blocked by Android/OEM). Profile coverage is "
             f"{profile.coverage_pct}%."),
            "Device profile",
            "INFORMATIONAL",
            [f"{f.label}: {f.provenance.name.lower()}" for f in missing[:8]],
            "Run diagnostics again on a build where the shell user is allowed these reads; "
            "no value is guessed to fill the gap.",
            "device_profile", "HIGH"))

    patch = profile.value("security_patch")
    age = security_patch_age_days(patch)
    if age is not None:
        if age >= PATCH_CRITICAL_DAYS:
            out.append(_insight(
                "security_patch_age", "Security patch is over two years old",
                f"The device reports security patch {patch}, which is {age} days old.",
                "Security", "HIGH",
                [f"ro.build.version.security_patch = {patch}", f"age = {age} days"],
                "Install the newest vendor update available for this model. UACC does not "
                "modify system updates.",
                "device_profile", "HIGH"))
        elif age >= PATCH_WARNING_DAYS:
            out.append(_insight(
                "security_patch_age", "Security patch is over a year old",
                f"The device reports security patch {patch}, which is {age} days old.",
                "Security", "MEDIUM",
                [f"ro.build.version.security_patch = {patch}", f"age = {age} days"],
                "Check the vendor update screen; the patch level is a fact, the risk it "
                "implies depends on what you use the phone for.",
                "device_profile", "HIGH"))

    if profile.value("android_go") == "yes":
        cores = profile.display("cpu_cores")
        ram = profile.display("ram_total")
        out.append(_insight(
            "go_edition_profile", "Android Go memory profile",
            "ro.config.low_ram=true means Android is tuned for a low-memory device.",
            "Device profile", "INFORMATIONAL",
            ["ro.config.low_ram = true", f"RAM: {ram}", f"cores: {cores}"],
            "Expect more aggressive app eviction; keep background apps few rather than "
            "fighting the memory profile.",
            "device_profile", "HIGH"))
    return out


def _capability_insights(registry: CapabilityRegistry | None) -> list[Insight]:
    # Nothing probed means nothing to say: 'not tested' is not a coverage problem.
    if registry is None or not registry.records or registry.tested == 0:
        return []
    out: list[Insight] = []
    coverage = registry.coverage_pct
    if coverage is not None and coverage < COVERAGE_WARNING_PCT:
        out.append(_insight(
            "capability_coverage", "Capability coverage is low",
            (f"{registry.supported + registry.partial} of {len(registry.records)} known "
             f"capabilities are usable ({coverage}%)."),
            "Capabilities", "MEDIUM" if registry.blocked else "LOW",
            [f"supported: {registry.supported}", f"partial: {registry.partial}",
             f"restricted: {registry.count(CapabilityStatus.RESTRICTED)}",
             f"unavailable: {registry.count(CapabilityStatus.UNAVAILABLE)}",
             f"not tested: {registry.count(CapabilityStatus.NOT_TESTED)}"],
            "Treat conclusions drawn from the missing capabilities as unsupported, not as "
            "healthy. Re-run diagnostics if a probe failed transiently.",
            "capability_registry", "HIGH"))

    restricted = [r for r in registry.records if r.status is CapabilityStatus.RESTRICTED]
    if restricted:
        out.append(_insight(
            "restricted_capabilities", "Some capabilities are blocked by Android",
            (f"{len(restricted)} capabilities are restricted for the unprivileged shell user."),
            "Capabilities", "INFORMATIONAL",
            [f"{r.name}: {r.evidence[:120]}" for r in restricted[:6]],
            "These need root or vendor cooperation; UACC reports them as restricted and does "
            "not attempt a bypass.",
            "capability_registry", "HIGH"))

    partial = [r for r in registry.records if r.status is CapabilityStatus.PARTIALLY_SUPPORTED]
    if partial:
        out.append(_insight(
            "partial_capabilities", "Some capabilities are only partly available",
            "Part of each capability worked and part did not, so its data is incomplete.",
            "Capabilities", "LOW",
            [r.name for r in partial[:6]],
            "Prefer the Diagnostics page's recorded limitations over an assumption when using "
            "these values.",
            "capability_registry", "HIGH"))
    return out


def _finding_insights(result: Any = None) -> list[Insight]:
    if result is None:
        return []
    findings = getattr(result, "findings", None)
    rows: list[Any] = []
    if isinstance(findings, dict):
        for bucket in findings.values():
            rows.extend(bucket or ())
    elif isinstance(findings, (list, tuple)):
        rows.extend(findings)
    interesting = [f for f in rows
                   if getattr(f, "severity", None) in (FindingSeverity.CRITICAL,
                                                       FindingSeverity.HIGH,
                                                       FindingSeverity.MEDIUM)]
    interesting.sort(key=lambda f: (0 if f.severity is FindingSeverity.CRITICAL else
                                    1 if f.severity is FindingSeverity.HIGH else 2))
    out: list[Insight] = []
    # Every actionable finding becomes an insight. A fixed cut-off would silently hide real
    # problems just because several were found in the same session; the global priority sort
    # below is what puts the most serious ones first.
    for finding in interesting:
        severity = getattr(finding.severity, "name", "INFO")
        out.append(_insight(
            "finding:" + str(getattr(finding, "id", "") or getattr(finding, "detected_condition", "")),
            str(getattr(finding, "detected_condition", "") or "Diagnostic finding"),
            str(getattr(finding, "explanation", "") or "not recorded"),
            getattr(getattr(finding, "category", None), "name", "Diagnostic"),
            severity,
            [f"probe: {getattr(finding, 'probe_identifier', '') or 'n/a'}",
             f"status: {getattr(getattr(finding, 'status', None), 'name', '')}",
             f"confidence: {getattr(getattr(finding, 'confidence', None), 'name', '')}"],
            (next(iter(getattr(finding, "recommended_actions", ()) or ()), "")
             or "Review the finding on the Diagnostics page before changing anything."),
            "diagnostics", getattr(getattr(finding, "confidence", None), "name", "MEDIUM")))
    return out


def _correlation_insights(reasoning: Any = None) -> list[Insight]:
    if reasoning is None:
        return []
    out: list[Insight] = []
    correlations = getattr(reasoning, "findings", ()) or ()
    for correlation in list(correlations):
        severity = getattr(getattr(correlation, "severity", None), "name", "INFORMATIONAL")
        if severity in ("INFORMATIONAL", "LOW"):
            continue
        out.append(_insight(
            "correlation:" + str(getattr(correlation, "rule_id", "") or ""),
            str(getattr(correlation, "title", "") or "Correlation"),
            str(getattr(correlation, "explanation", "") or ""),
            "Correlation",
            severity,
            [f"{e.label}: {e.value}" for e in (getattr(correlation, "evidence", ()) or ())[:4]],
            next(iter(getattr(correlation, "recommended_investigation", ()) or ()), ""),
            "correlation_engine",
            getattr(getattr(correlation, "confidence", None), "name", "MEDIUM")))
    for group in getattr(reasoning, "root_causes", ()) or ():
        out.append(_insight(
            "root_cause:" + str(getattr(group, "id", "")),
            str(getattr(group, "title", "") or "Shared measurement source"),
            str(getattr(group, "explanation", "") or ""),
            "Correlation", "INFORMATIONAL",
            [f"rules: {', '.join(getattr(group, 'rule_ids', ()) or ())}"],
            "Investigate the shared measurement once rather than each relationship separately.",
            "diagnostic_reasoning", "MEDIUM"))
    return out


def _manufacturer_insights(intel: ManufacturerIntelligence | None) -> list[Insight]:
    if intel is None or intel.is_generic:
        return []
    evidence = [f"matched by {intel.matched_by}"]
    evidence += [f"{k}={v}" for k, v in list(intel.oem_signals.items())[:4]]
    return [_insight(
        "manufacturer:" + intel.id,
        f"{intel.name} behaviour worth verifying",
        (f"The build reports a {intel.profile.framework_label or 'vendor'} framework. "
         + " ".join(intel.restrictions[:2])),
        "Manufacturer", "INFORMATIONAL",
        evidence,
        intel.guidance[0] if intel.guidance else "",
        "manufacturer_intel", "HIGH")]


def _history_insights(history: Sequence[dict] | None = None,
                      current: dict | None = None) -> list[Insight]:
    sessions = [s for s in (history or ()) if isinstance(s, dict)]
    if current is not None:
        sessions = [current] + sessions
    if len(sessions) < 2:
        return []
    out: list[Insight] = []
    # Same threshold as the History page (diagnostic_history.recurring default): a finding is
    # recurring only when it appears in at least three of the compared sessions.
    for item in recurring(sessions, window=HISTORY_WINDOW):
        out.append(_insight(
            "recurring:" + str(item.get("key", "")),
            "Recurring finding: " + str(item.get("condition", "")),
            (f"Seen in {item.get('runs')} of the last {HISTORY_WINDOW} sessions; last severity "
             f"{item.get('last_severity')}."),
            str(item.get("category", "History")), "MEDIUM",
            [f"runs: {item.get('runs')}", f"last seen: {item.get('last_at', '')}"],
            "A repeating finding is stronger evidence than a single sample; review the latest "
            "session on the History page.",
            "diagnostic_history", "MEDIUM", "device"))
    return out


# ---------------------------------------------------------------------------#
# Public entry point
# ---------------------------------------------------------------------------#

def generate(profile: DeviceProfile | None = None,
             registry: CapabilityRegistry | None = None,
             result: Any = None,
             reasoning: Any = None,
             manufacturer: ManufacturerIntelligence | None = None,
             history: Sequence[dict] | None = None,
             now: datetime | None = None) -> InsightsReport:
    """Run every insight engine and return deduplicated, priority-ordered insights."""
    engines: list[str] = []
    collected: list[Insight] = []
    for name, produced in (
        ("device_profile", _profile_insights(profile)),
        ("capability_registry", _capability_insights(registry)),
        ("diagnostics", _finding_insights(result)),
        ("correlation_engine", _correlation_insights(reasoning)),
        ("manufacturer_intel", _manufacturer_insights(manufacturer)),
        ("diagnostic_history", _history_insights(history)),
    ):
        engines.append(name)
        collected.extend(produced)

    seen: set[str] = set()
    unique: list[Insight] = []
    for item in collected:
        if item.id in seen:
            continue
        seen.add(item.id)
        unique.append(item)
    unique.sort(key=lambda i: (i.rank, i.category, i.title))

    reference = now or datetime.now(timezone.utc)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=timezone.utc)
    if unique:
        notes = (f"{len(unique)} insight(s) from {len(engines)} engines. Every insight lists the "
                 "value it came from; an empty category means that engine had no data, not that "
                 "the device is healthy.")
    else:
        notes = ("No insights could be derived: no profile, capability, diagnostic, correlation "
                 "or history data is available yet. Run diagnostics on a connected device.")
    return InsightsReport(insights=tuple(unique), generated_at=reference,
                          engines=tuple(engines), notes=notes)


__all__ = ["HISTORY_WINDOW", "Insight", "InsightsReport", "PRIORITY_RANK", "generate"]
