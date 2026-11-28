"""Optimization intelligence: structured, risk-classified recommendations.

Every recommendation states its evidence, expected benefit, potential drawback,
compatibility, risk class, reversibility and the permission it needs. Nothing here is executed
by this module; it only describes what the existing engine already supports, so the UI can ask
for explicit confirmation before any device-changing action.

Risk classes:

  SAFE        an auxiliary setting (animation scale); nothing can break
  LOW         one Android setting is written, the previous value is backed up and reversible
  MODERATE    network or background behaviour changes; read the drawback first
  RESTRICTED  needs root, a permission the device denies, or is not reversible

This module never proposes root, security bypasses or destructive operations. A finding whose
action is not reversible is reported as RESTRICTED and is not offered as a one-click change.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Iterable, Sequence

from .capability_registry import CapabilityRegistry
from .diagnostics import FindingSeverity, RecommendationType
from .tweaks import ADVANCED, REVERSIBLE, SAFE, TWEAKS, UNSUPPORTED, tweak_safety


class RiskClass(Enum):
    SAFE = "SAFE"
    LOW = "LOW"
    MODERATE = "MODERATE"
    RESTRICTED = "RESTRICTED"


RISK_RANK = {RiskClass.SAFE: 0, RiskClass.LOW: 1, RiskClass.MODERATE: 2, RiskClass.RESTRICTED: 3}
RISK_FROM_SAFETY = {
    SAFE: RiskClass.SAFE,
    REVERSIBLE: RiskClass.LOW,
    ADVANCED: RiskClass.MODERATE,
    UNSUPPORTED: RiskClass.RESTRICTED,
}


@dataclass
class OptimizationRecommendation:
    id: str
    title: str
    evidence: tuple[str, ...] = ()
    expected_benefit: str = ""
    potential_drawback: str = ""
    compatibility: str = ""
    risk: RiskClass = RiskClass.LOW
    reversible: bool = True
    requires_permission: str = ""
    requires_confirmation: bool = True
    action_kind: str = "setting"          # setting | action | manual | none
    setting_keys: tuple[str, ...] = ()
    source: str = ""
    confidence: str = "MEDIUM"

    @property
    def risk_label(self) -> str:
        return self.risk.value

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "evidence": list(self.evidence),
            "expected_benefit": self.expected_benefit,
            "potential_drawback": self.potential_drawback,
            "compatibility": self.compatibility,
            "risk": self.risk.name,
            "reversible": self.reversible,
            "requires_permission": self.requires_permission,
            "requires_confirmation": self.requires_confirmation,
            "action_kind": self.action_kind,
            "setting_keys": list(self.setting_keys),
            "source": self.source,
            "confidence": self.confidence,
        }


@dataclass
class OptimizationReport:
    recommendations: tuple[OptimizationRecommendation, ...] = ()
    generated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    notes: str = ""

    def by_risk(self, risk: RiskClass | None = None) -> list[OptimizationRecommendation]:
        if risk is None:
            return list(self.recommendations)
        return [r for r in self.recommendations if r.risk is risk]

    def count(self, *risks: RiskClass) -> int:
        return sum(1 for r in self.recommendations if r.risk in risks)

    @property
    def safe(self) -> int:
        return self.count(RiskClass.SAFE, RiskClass.LOW)

    def to_dict(self) -> dict[str, Any]:
        return {"generated_at": self.generated_at.isoformat(),
                "recommendations": [r.to_dict() for r in self.recommendations],
                "counts": {risk.name: self.count(risk) for risk in RiskClass},
                "notes": self.notes}


def _safe_sdk(sdk: Any) -> int:
    """A usable API level, or 0 (meaning unknown) for anything malformed."""
    if isinstance(sdk, bool):
        return 0
    try:
        value = int(sdk or 0)
    except (TypeError, ValueError):
        return 0
    return max(0, value)


def _safe_settings(settings: Any) -> dict[str, Any]:
    """Only a real mapping is usable as the current-settings evidence."""
    if not isinstance(settings, dict):
        return {}
    return {str(key): value for key, value in settings.items() if isinstance(key, str)}


def _tweak_rows(tweak: Any) -> tuple[list[tuple[str, str, Any]], str]:
    """Validate one registry entry. Returns its well-formed setting rows, or nothing."""
    raw_rows = getattr(tweak, "settings", ()) or ()
    rows: list[tuple[str, str, Any]] = []
    try:
        for row in raw_rows:
            if isinstance(row, (str, bytes)) or not isinstance(row, (list, tuple)):
                continue
            if len(row) != 4:
                continue
            namespace, key, recommended, _default = row
            if not isinstance(namespace, str) or not isinstance(key, str):
                continue
            if not namespace.strip() or not key.strip():
                continue
            rows.append((namespace.strip(), key.strip(), recommended))
    except TypeError:
        return [], "the entry's settings are not iterable"
    return rows, ""


def _from_tweak(tweak: Any, settings: dict | None, sdk: int) -> OptimizationRecommendation | None:
    """One recommendation for one registry entry, or None when it does not apply.

    A malformed entry yields None instead of an exception: the registry is data, and one bad
    row must not stop the rest of the recommendations from being generated.
    """
    tweak_id = str(getattr(tweak, "id", "") or "").strip()
    if not tweak_id:
        return None
    rows, problem = _tweak_rows(tweak)
    if problem:
        return None
    if not rows:
        return None

    state = tweak_safety(tweak, _safe_sdk(sdk) or None)
    if state == UNSUPPORTED:
        return None
    risk = RISK_FROM_SAFETY.get(state, RiskClass.MODERATE)
    current = _safe_settings(settings)
    evidence: list[str] = []
    keys: list[str] = []
    for namespace, key, recommended in rows:
        path = f"{namespace}/{key}"
        keys.append(path)
        value = current.get(path)
        evidence.append(f"{path}: currently {value if value is not None else 'not read'}, "
                        f"recommended {recommended}")
    if current and all(current.get(path) == recommended
                       for path, (_ns, _key, recommended) in zip(keys, rows)):
        # Already at every recommended value: nothing to change, so no recommendation.
        return None

    title = str(getattr(tweak, "title", "") or tweak_id)
    purpose = str(getattr(tweak, "purpose", "") or "")
    impact = str(getattr(tweak, "impact", "") or "")
    min_sdk = _safe_sdk(getattr(tweak, "min_sdk", 0))
    device_sdk = _safe_sdk(sdk)
    return OptimizationRecommendation(
        id="tweak:" + tweak_id,
        title=title,
        evidence=tuple(evidence) or (f"registry entry {tweak_id}: {purpose or 'no purpose recorded'}",),
        expected_benefit=impact or purpose or "No benefit is recorded for this entry.",
        potential_drawback=str(getattr(tweak, "downside", "") or
                               "No downside is recorded for this entry."),
        compatibility=(f"Requires Android API {min_sdk}+; this device reports API {device_sdk}."
                       if min_sdk else f"No Android version requirement (device API {device_sdk})."),
        risk=risk,
        reversible=True,
        requires_permission="settings write as the unprivileged adb shell user",
        requires_confirmation=True,
        action_kind="setting",
        setting_keys=tuple(keys),
        source="tweaks:" + tweak_id,
        confidence="HIGH")


def _finding_key(finding: Any) -> str:
    """Stable identity shared by a finding and the insight derived from it."""
    return str(getattr(finding, "id", "") or getattr(finding, "detected_condition", "") or "")


def _from_finding(finding: Any) -> OptimizationRecommendation | None:
    try:
        actions = tuple(getattr(finding, "recommended_actions", ()) or ())
    except TypeError:
        return None
    if not actions:
        return None
    severity = getattr(finding, "severity", None)
    if severity not in (FindingSeverity.CRITICAL, FindingSeverity.HIGH, FindingSeverity.MEDIUM):
        return None
    reversible = getattr(finding, "reversible", None)
    if reversible is False:
        risk = RiskClass.RESTRICTED
    elif severity in (FindingSeverity.CRITICAL, FindingSeverity.HIGH):
        risk = RiskClass.MODERATE
    else:
        risk = RiskClass.LOW
    evidence = [f"finding: {getattr(finding, 'detected_condition', '')}",
                f"severity: {getattr(severity, 'name', '')}",
                f"status: {getattr(getattr(finding, 'status', None), 'name', '')}",
                f"probe: {getattr(finding, 'probe_identifier', '')}"]
    limitation = str(getattr(finding, "limitation", "") or "")
    return OptimizationRecommendation(
        id="finding:" + _finding_key(finding),
        title=f"Address: {getattr(finding, 'detected_condition', 'diagnostic finding')}",
        evidence=tuple(evidence),
        expected_benefit=str(getattr(finding, "impact", "") or
                             "Reduces the condition described by the finding."),
        potential_drawback=(limitation or "The effect is not guaranteed; re-run diagnostics to "
                                          "compare after the change."),
        compatibility=(f"Recorded for {getattr(getattr(finding, 'category', None), 'name', '')} "
                       f"on this device"),
        risk=risk,
        reversible=reversible is not False,
        requires_permission=("manual device action by the user; UACC does not perform it"
                             if risk is RiskClass.RESTRICTED
                             else "may require a settings or app change you confirm"),
        requires_confirmation=True,
        action_kind="manual",
        source="diagnostics:" + str(getattr(getattr(finding, "category", None), "name", "")),
        confidence=getattr(getattr(finding, "confidence", None), "name", "MEDIUM"))


def _from_insight(insight: Any) -> OptimizationRecommendation | None:
    action = str(getattr(insight, "action", "") or "").strip()
    if not action:
        return None
    priority = str(getattr(insight, "priority", "INFORMATIONAL"))
    if priority not in ("CRITICAL", "HIGH", "MEDIUM"):
        return None
    return OptimizationRecommendation(
        id="insight:" + str(getattr(insight, "id", "")),
        title=f"Investigate: {getattr(insight, 'title', 'insight')}",
        evidence=tuple(getattr(insight, "evidence", ()) or ()),
        expected_benefit=str(getattr(insight, "summary", "") or ""),
        potential_drawback="Not a device change by itself: it describes what to check next.",
        compatibility=f"Applies to {getattr(insight, 'scope', 'device')} scope",
        risk=RiskClass.SAFE,
        reversible=True,
        requires_permission="none: investigation only",
        requires_confirmation=False,
        action_kind="manual",
        source="insights:" + str(getattr(insight, "engine", "")),
        confidence=str(getattr(insight, "confidence", "MEDIUM")))


def _capability_note(registry: CapabilityRegistry | None) -> tuple[str, ...]:
    if registry is None:
        return ()
    return (f"{registry.supported} capabilities supported, {registry.partial} partial, "
            f"{registry.blocked} blocked out of {len(registry.records)} known.",)


# Insights about a relationship between measurements describe what to look at, not a device
# change; the Intelligence page presents them. They are not turned into optimization entries.
_RELATIONSHIP_ENGINES = {"correlation_engine"}


def _iter_tweaks() -> list[Any]:
    try:
        return list(TWEAKS or ())
    except TypeError:
        return []


def _finding_rows(result: Any) -> list[Any]:
    """Flatten every finding bucket, tolerating malformed containers."""
    findings = getattr(result, "findings", None)
    rows: list[Any] = []
    if isinstance(findings, dict):
        for bucket in findings.values():
            try:
                rows.extend(bucket or ())
            except TypeError:
                continue
    elif isinstance(findings, (list, tuple)):
        rows.extend(findings)
    return rows


def _insight_rows(insights: Any) -> list[Any]:
    value = getattr(insights, "insights", ()) or ()
    return list(value) if isinstance(value, (list, tuple)) else []


def _is_relationship_insight(insight: Any) -> bool:
    return str(getattr(insight, "engine", "") or "") in _RELATIONSHIP_ENGINES


def _dedupe_key(item: OptimizationRecommendation) -> tuple[str, ...]:
    """Stable identity used for de-duplication.

    Two entries that would write the same settings describe one change, so they are merged. All
    other entries are identified by their own id, so two different recommendations that happen
    to share wording are both kept.
    """
    if item.action_kind == "setting" and item.setting_keys:
        return ("setting", *sorted(set(item.setting_keys)))
    return ("id", item.id)


def build_recommendations(settings: dict | None = None, sdk: int = 0,
                          result: Any = None, insights: Any = None,
                          registry: CapabilityRegistry | None = None,
                          now: datetime | None = None) -> OptimizationReport:
    """Assemble risk-classified recommendations from the existing registries and findings.

    Every item is built defensively: one malformed tweak, finding, insight or settings value is
    skipped instead of aborting the whole report.
    """
    active_sdk = _safe_sdk(sdk)
    current = _safe_settings(settings)
    recommendations: list[OptimizationRecommendation] = []

    for tweak in _iter_tweaks():
        try:
            item = _from_tweak(tweak, current, active_sdk)
        except Exception:                      # malformed registry entry
            item = None
        if item is not None:
            recommendations.append(item)

    # Recommendations derived from findings/tweaks above already describe those conditions; an
    # insight is only restated when no such recommendation exists for it.
    covered: set[str] = {item.id for item in recommendations}

    for finding in _finding_rows(result):
        try:
            item = _from_finding(finding)
        except Exception:                      # malformed finding object
            item = None
        if item is not None:
            recommendations.append(item)
            covered.add(item.id)

    for insight in _insight_rows(insights):
        insight_id = str(getattr(insight, "id", "") or "").strip()
        if insight_id and insight_id in covered:
            continue
        if _is_relationship_insight(insight):
            continue
        try:
            item = _from_insight(insight)
        except Exception:                      # malformed insight object
            item = None
        if item is not None:
            recommendations.append(item)

    seen: set[str] = set()
    seen_keys: set[tuple[str, ...]] = set()
    unique: list[OptimizationRecommendation] = []
    for item in recommendations:
        key = _dedupe_key(item)
        if item.id in seen or key in seen_keys:
            continue
        seen.add(item.id)
        seen_keys.add(key)
        unique.append(item)
    unique.sort(key=lambda r: (RISK_RANK[r.risk], r.action_kind != "setting", r.title))

    reference = now or datetime.now(timezone.utc)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=timezone.utc)
    notes = ("Recommendations describe what the existing engine can do on this device. Every "
             "device-changing entry needs an explicit confirmation and backs up the previous "
             "value; nothing is applied by this analysis. Root, security bypasses and "
             "destructive operations are never proposed.")
    capability_note = _capability_note(registry)
    if capability_note:
        notes += " " + capability_note[0]
    if not unique:
        notes += " No recommendation could be derived from the available data."
    return OptimizationReport(recommendations=tuple(unique), generated_at=reference, notes=notes)


__all__ = [
    "OptimizationRecommendation",
    "OptimizationReport",
    "RISK_FROM_SAFETY",
    "RISK_RANK",
    "RiskClass",
    "build_recommendations",
]
