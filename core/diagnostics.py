"""Diagnostic Intelligence Engine - Foundational data models.

Provides structured models for diagnostic findings, evidence, recommendations,
and health assessment. All modules are independent of PySide6 and can be
tested with mocked ADB responses.

Follows the same dataclass patterns as the existing codebase (Tweak, Action,
Capability, DeviceInfo, Result).
"""

from __future__ import annotations

import hashlib
import json
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum, auto
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class FindingCategory(Enum):
    """Categories of diagnostic findings."""
    HW = auto()        # Hardware
    SW = auto()        # Software/Settings
    NW = auto()        # Network
    TH = auto()        # Thermal
    BA = auto()        # Battery
    ME = auto()        # Memory/Storage
    AU = auto()        # Audio
    WI = auto()        # Wi-Fi
    BT = auto()        # Bluetooth
    STORAGE = auto()   # Storage volume / free space
    CPU = auto()       # Processor / frequency policy
    GPU = auto()       # Graphics
    COMPAT = auto()    # Android version and OEM compatibility
    SERVICES = auto()  # Background services and permission boundaries
    APPS = auto()      # Installed packages


class FindingSeverity(Enum):
    """Severity levels for diagnostic findings."""
    CRITICAL = auto()
    HIGH = auto()
    MEDIUM = auto()
    LOW = auto()
    INFORMATIONAL = auto()


class FindingStatus(Enum):
    """Explicit statuses for diagnostic findings."""
    VERIFIED = auto()          # Probed on device, valid data returned
    REPORTED = auto()          # Read from device properties (evidence, not probe)
    INFERRED = auto()          # Logically derived from other data
    NOT_PROBED = auto()        # No probe has been run yet
    RESTRICTED = auto()        # Blocked by Android/OEM permissions
    UNAVAILABLE = auto()       # Probe ran, feature missing/unusable
    UNSUPPORTED = auto()       # Not supported by this device/OS
    FAILED = auto()            # Probe ran but produced unusable output
    UNKNOWN = auto()           # Evidence is insufficient to classify


class ConfidenceLevel(Enum):
    """Confidence in the finding's accuracy."""
    HIGH = auto()        # Probed with valid data
    MEDIUM = auto()      # Evidence-based, some uncertainty
    LOW = auto()         # Inferred, weak evidence
    UNKNOWN = auto()     # Cannot determine


class RecommendationType(Enum):
    """Types of recommendations."""
    INFO = auto()        # Informational only
    CONFIG = auto()      # Configuration suggestion
    TOGGLE = auto()      # Reversible toggle/setting change
    TWEAK = auto()       # Verified safe tweak optimization
    WARNING = auto()     # modification with risks
    UNSUPPORTED = auto() # Not compatible with this device


# ---------------------------------------------------------------------------
# Evidence identity (M4) - canonical, deterministic, collision-free
# ---------------------------------------------------------------------------

def _normalize_evidence_text(value: Any) -> str:
    """Normalize one evidence string component for hashing.

    Unicode is NFC-normalized, the text is case-folded and stripped, and every
    run of internal whitespace is collapsed to a single space.  ``None`` becomes
    the empty string and other types are stringified, so malformed legacy
    records cannot raise here.

    Normalization is not relied on for field separation: the hash input is a
    JSON document with one explicit key per field, so no character inside a
    value can ever be read as a field boundary.
    """
    if value is None:
        return ""
    if not isinstance(value, str):
        value = str(value)
    text = unicodedata.normalize("NFC", value)
    return " ".join(text.strip().casefold().split())


def _normalize_evidence_causes(causes: Any) -> List[str]:
    """Normalize ``possible_causes`` into a deterministic, sorted list.

    Ordering, container type (tuple/list/None) and surrounding case or
    whitespace never change the result.  A non-iterable value is treated as one
    item, and a bare string is a single cause rather than a sequence of chars.
    """
    if causes is None:
        return []
    if isinstance(causes, str):
        items: Sequence[Any] = (causes,)
    elif isinstance(causes, Iterable):
        items = list(causes)
    else:
        items = (causes,)
    return sorted(_normalize_evidence_text(c) for c in items)


def _canonical_evidence_payload(
    probe_id: Any,
    raw_reference: Any,
    human_explanation: Any,
    possible_causes: Any,
) -> str:
    """Build the canonical serialization that is hashed into an evidence ID.

    The payload is JSON with explicit field names, sorted keys, fixed compact
    separators and no ASCII escaping (the bytes hashed are always UTF-8).

    Named, escaped fields make the encoding injective: any character a value
    contains - including ``|``, ``:``, ``"``, ``\\`` or control characters - is
    escaped by JSON and can never be mistaken for a field boundary.  A joined
    delimiter scheme cannot offer that guarantee, because distinct evidence can
    collapse onto one string.  With ``"|"`` as the separator::

        parts ("a", "b|c", "d", "")  ->  "a|b|c|d|"
        parts ("a|b", "c", "d", "")  ->  "a|b|c|d|"

    Same input, two different evidence records.  With named JSON fields those
    payloads stay distinct::

        {"human_explanation":"d","possible_causes":[],"probe_id":"a","raw_reference":"b|c"}
        {"human_explanation":"d","possible_causes":[],"probe_id":"a|b","raw_reference":"c"}
    """
    payload = {
        "human_explanation": _normalize_evidence_text(human_explanation),
        "possible_causes": _normalize_evidence_causes(possible_causes),
        "probe_id": _normalize_evidence_text(probe_id),
        "raw_reference": _normalize_evidence_text(raw_reference),
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_evidence_id(
    probe_id: Any,
    raw_reference: Any,
    human_explanation: Any,
    possible_causes: Any = (),
) -> str:
    """Return the deterministic evidence ID for one evidence identity.

    This is the only place an evidence ID is derived; both
    ``DiagnosticEvidence.__post_init__`` and ``DiagnosticEvidence.from_dict``
    call it, so the logic cannot drift between construction and deserialization.

    Only stable evidence content is hashed - never a timestamp, UUID, process
    identifier or random value - so the same evidence yields the same ID in any
    process, on any OS, at any time.

    The full SHA-256 digest is returned (64 hex characters).  It is not
    truncated, so no collision resistance is traded away for a shorter label;
    callers that want a compact display value can shorten it themselves.
    """
    payload = _canonical_evidence_payload(
        probe_id, raw_reference, human_explanation, possible_causes
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Core Data Models
# ---------------------------------------------------------------------------

@dataclass
class DiagnosticEvidence:
    """Evidence supporting a diagnostic finding.

    Stores the raw source reference and human-readable explanation
    for every finding, ensuring no information is fabricated.

    ``evidence_id`` is deterministic and reproducible: it is derived only from
    the normalized evidence identity (probe, reference, explanation, causes),
    never from wall-clock time or random values.
    """

    probe_id: str            # Identifier of the probe/procedure that generated this evidence
    raw_reference: str       # Raw property key, script output snippet, or data reference
    human_explanation: str   # Plain-language explanation of what the evidence shows
    possible_causes: Tuple[str, ...] = field(default_factory=tuple)  # Plausible causes
    detected_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    evidence_id: str = ""    # Deterministic ID; computed when not supplied

    def __post_init__(self) -> None:
        """Derive ``evidence_id`` when the caller did not supply one.

        An explicitly supplied non-empty ID (for example one read back from a
        newer record) is preserved verbatim.
        """
        if not self.evidence_id:
            self.evidence_id = compute_evidence_id(
                self.probe_id,
                self.raw_reference,
                self.human_explanation,
                self.possible_causes,
            )

    def to_dict(self) -> Dict[str, Any]:
        """Convert to serializable dictionary."""
        return {
            "probe_id": self.probe_id,
            "raw_reference": self.raw_reference,
            "human_explanation": self.human_explanation,
            "possible_causes": list(self.possible_causes),
            "detected_at": self.detected_at.isoformat(),
            "evidence_id": self.evidence_id,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "DiagnosticEvidence":
        """Restore from dictionary.

        Records written before M4 have no ``evidence_id``; for those the ID is
        derived from the fields that are present, so legacy data keeps loading
        and gains a stable identity.  Missing, ``None`` or malformed fields fall
        back to safe defaults instead of raising.
        """
        if not isinstance(data, dict):
            data = {}

        evidence_id = data.get("evidence_id") or ""
        if not isinstance(evidence_id, str):
            evidence_id = str(evidence_id)

        try:
            causes = tuple(data.get("possible_causes") or ())
        except TypeError:
            causes = ()

        detected_at = data.get("detected_at")
        if isinstance(detected_at, str):
            try:
                timestamp = datetime.fromisoformat(detected_at)
            except ValueError:
                timestamp = datetime.now(timezone.utc)
        elif isinstance(detected_at, datetime):
            timestamp = detected_at
        else:
            timestamp = datetime.now(timezone.utc)

        return cls(
            probe_id=data.get("probe_id") or "",
            raw_reference=data.get("raw_reference") or "",
            human_explanation=data.get("human_explanation") or "",
            possible_causes=causes,
            detected_at=timestamp,
            evidence_id=evidence_id,
        )


@dataclass
class DiagnosticFinding:
    """A single diagnostic finding with full metadata."""

    id: str                    # Unique finding identifier (UUID)
    category: FindingCategory
    severity: FindingSeverity
    status: FindingStatus
    confidence: ConfidenceLevel
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    # Detection context
    device_serial: str = ""
    probe_identifier: str = ""  # Which diagnostic script/probe produced this

    # The actual detected condition
    detected_condition: str = ""  # Human-readable description

    # Explanation shown in the UI / report
    explanation: str = ""
    impact: str = ""                    # Possible impact if left alone
    reversible: Optional[bool] = None   # None means reversibility does not apply
    limitation: str = ""                # What could not be verified, and why
    restricted_verification: bool = False  # True when Android/OEM blocked the check

    # Evidence and reasoning
    #
    # Evidence is optional on a finding, but ``DiagnosticEvidence`` requires a
    # source, so the dataclass default is an explicitly empty evidence object.
    # That records "no evidence was captured" without inventing a probe, a
    # reference or an explanation; its ID is the deterministic hash of empty
    # content.  ``DiagnosticEvidence`` itself keeps its required arguments, so
    # callers still cannot build evidence without saying where it came from.
    evidence: DiagnosticEvidence = field(
        default_factory=lambda: DiagnosticEvidence("", "", "")
    )
    possible_causes: Tuple[str, ...] = field(default_factory=tuple)
    recommended_actions: Tuple[str, ...] = field(default_factory=tuple)  # Actions, not commands

    # Compatibility tracking
    android_min_sdk: int = 0
    manufacturer_filter: Tuple[str, ...] = field(default_factory=lambda: ("",))
    model_filter: Tuple[str, ...] = field(default_factory=lambda: ("",))

    def matches_device(self, serial: str, manufacturer: str, model: str, sdk_version: int) -> bool:
        """Check if this finding applies to the given device."""
        if serial and self.device_serial and self.device_serial != serial:
            return False
        if self.manufacturer_filter and manufacturer not in self.manufacturer_filter:
            return False
        if self.model_filter and model not in self.model_filter:
            return False
        if self.android_min_sdk > sdk_version:
            return False
        return True

    def to_dict(self) -> Dict[str, Any]:
        """Convert to serializable dictionary."""
        return {
            "id": self.id,
            "category": self.category.name,
            "severity": self.severity.name,
            "status": self.status.name,
            "confidence": self.confidence.name,
            "timestamp": self.timestamp.isoformat(),
            "device_serial": self.device_serial,
            "probe_identifier": self.probe_identifier,
            "detected_condition": self.detected_condition,
            "explanation": self.explanation,
            "impact": self.impact,
            "reversible": self.reversible,
            "limitation": self.limitation,
            "restricted_verification": self.restricted_verification,
            "evidence": self.evidence.to_dict(),
            "possible_causes": list(self.possible_causes),
            "recommended_actions": list(self.recommended_actions),
            "android_min_sdk": self.android_min_sdk,
            "manufacturer_filter": list(self.manufacturer_filter),
            "model_filter": list(self.model_filter),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "DiagnosticFinding":
        """Restore from dictionary."""
        finding_id = data.get("id", str(uuid.uuid4()))
        return cls(
            id=finding_id,
            category=FindingCategory[data.get("category", "HW")],
            severity=FindingSeverity[data.get("severity", "LOW")],
            status=FindingStatus[data.get("status", "NOT_PROBED")],
            confidence=ConfidenceLevel[data.get("confidence", "UNKNOWN")],
            timestamp=datetime.fromisoformat(data.get("timestamp", datetime.now(timezone.utc).isoformat())),
            device_serial=data.get("device_serial", ""),
            probe_identifier=data.get("probe_identifier", ""),
            detected_condition=data.get("detected_condition", ""),
            explanation=data.get("explanation", ""),
            impact=data.get("impact", ""),
            reversible=data.get("reversible"),
            limitation=data.get("limitation", ""),
            restricted_verification=bool(data.get("restricted_verification", False)),
            evidence=DiagnosticEvidence.from_dict(data.get("evidence", {})),
            possible_causes=tuple(data.get("possible_causes", [])),
            recommended_actions=tuple(data.get("recommended_actions", [])),
            android_min_sdk=data.get("android_min_sdk", 0),
            manufacturer_filter=tuple(data.get("manufacturer_filter", ("",))),
            model_filter=tuple(data.get("model_filter", ("",))),
        )


@dataclass
class DiagnosticRecommendation:
    """A recommendation generated from diagnostic findings.

    Represents what the user could do, with full reversibility and
    compatibility guarantees. Never recommends irreversible modifications
    without explicit user confirmation.
    """

    id: str                    # Unique recommendation identifier
    finding_id: str            # Linked finding ID
    recommendation_type: RecommendationType
    title: str                 # Human-readable title
    description: str           # Description of what and why
    android_min_sdk: int = 0
    manufacturer_filter: Tuple[str, ...] = field(default_factory=lambda: ("",))
    model_filter: Tuple[str, ...] = field(default_factory=lambda: ("",))
    reversible: bool = True    # Can be undone via Revert/Restore
    confidence: ConfidenceLevel = ConfidenceLevel.MEDIUM
    evidence_ref: str = ""     # Reference to supporting evidence finding ID
    estimated_effort: str = "low"  # low, medium, high
    estimated_impact: str = "low"  # low, medium, high

    def matches_device(self, manufacturer: str, model: str, sdk_version: int) -> bool:
        """Check if this recommendation applies to the given device."""
        if self.manufacturer_filter and manufacturer not in self.manufacturer_filter:
            return False
        if self.model_filter and model not in self.model_filter:
            return False
        if self.android_min_sdk > sdk_version:
            return False
        return True

    def to_dict(self) -> Dict[str, Any]:
        """Convert to serializable dictionary."""
        return {
            "id": self.id,
            "finding_id": self.finding_id,
            "recommendation_type": self.recommendation_type.name,
            "title": self.title,
            "description": self.description,
            "android_min_sdk": self.android_min_sdk,
            "manufacturer_filter": list(self.manufacturer_filter),
            "model_filter": list(self.model_filter),
            "reversible": self.reversible,
            "confidence": self.confidence.name,
            "evidence_ref": self.evidence_ref,
            "estimated_effort": self.estimated_effort,
            "estimated_impact": self.estimated_impact,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "DiagnosticRecommendation":
        """Restore from dictionary."""
        return cls(
            id=data.get("id", str(uuid.uuid4())),
            finding_id=data.get("finding_id", ""),
            recommendation_type=RecommendationType[data.get("recommendation_type", "INFO")],
            title=data.get("title", ""),
            description=data.get("description", ""),
            android_min_sdk=data.get("android_min_sdk", 0),
            manufacturer_filter=tuple(data.get("manufacturer_filter", ("",))),
            model_filter=tuple(data.get("model_filter", ("",))),
            reversible=data.get("reversible", True),
            confidence=ConfidenceLevel[data.get("confidence", "MEDIUM")],
            evidence_ref=data.get("evidence_ref", ""),
            estimated_effort=data.get("estimated_effort", "low"),
            estimated_impact=data.get("estimated_impact", "low"),
        )


@dataclass
class DeviceCapability:
    """Hardware and software capabilities of a device, as reported by adapters.

    Tracks what a device can safely support, based on manufacturer adapter
    verification and probe results.
    """

    serial: str
    manufacturer: str
    model: str
    sdk_version: int
    hardware_platform: str
    soc_model: str
    soc_source: str  # "ro.soc.model" | "codename-map" | "raw-identifier"
    adapter_id: str  # "xiaomi" | "samsung" | "google" | "motorola" | "bbk" | "nothing" | "generic"

    # Verified capabilities
    is_root: bool = False
    is_low_ram: bool = False
    cpu_architecture: str = "Unknown"
    total_ram_bytes: int = 0
    storage_bytes: int = 0
    gpu_renderer: str = ""

    # Per-feature compatibility
    compatible_features: Dict[str, bool] = field(default_factory=dict)  # feature_name -> bool
    incompatible_features: Dict[str, str] = field(default_factory=dict)  # feature_name -> reason

    # Adapter-reported capabilities (from detect_capabilities())
    adapter_capabilities: Tuple[str, ...] = field(default_factory=tuple)  # capability names

    def is_feature_compatible(self, feature: str) -> bool:
        """Check if a specific feature is compatible with this device."""
        if feature in self.compatible_features:
            return self.compatible_features[feature]
        if feature in self.incompatible_features:
            return False
        # Default: assume compatible if not explicitly marked incompatible
        return True

    def to_dict(self) -> Dict[str, Any]:
        """Convert to serializable dictionary."""
        return {
            "serial": self.serial,
            "manufacturer": self.manufacturer,
            "model": self.model,
            "sdk_version": self.sdk_version,
            "hardware_platform": self.hardware_platform,
            "soc_model": self.soc_model,
            "soc_source": self.soc_source,
            "adapter_id": self.adapter_id,
            "is_root": self.is_root,
            "is_low_ram": self.is_low_ram,
            "cpu_architecture": self.cpu_architecture,
            "total_ram_bytes": self.total_ram_bytes,
            "storage_bytes": self.storage_bytes,
            "gpu_renderer": self.gpu_renderer,
            "compatible_features": self.compatible_features,
            "incompatible_features": self.incompatible_features,
            "adapter_capabilities": list(self.adapter_capabilities),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "DeviceCapability":
        """Restore from dictionary."""
        return cls(
            serial=data.get("serial", ""),
            manufacturer=data.get("manufacturer", ""),
            model=data.get("model", ""),
            sdk_version=data.get("sdk_version", 0),
            hardware_platform=data.get("hardware_platform", ""),
            soc_model=data.get("soc_model", ""),
            soc_source=data.get("soc_source", "raw-identifier"),
            adapter_id=data.get("adapter_id", "generic"),
            is_root=data.get("is_root", False),
            is_low_ram=data.get("is_low_ram", False),
            cpu_architecture=data.get("cpu_architecture", "Unknown"),
            total_ram_bytes=data.get("total_ram_bytes", 0),
            storage_bytes=data.get("storage_bytes", 0),
            gpu_renderer=data.get("gpu_renderer", ""),
            compatible_features=data.get("compatible_features", {}),
            incompatible_features=data.get("incompatible_features", {}),
            adapter_capabilities=tuple(data.get("adapter_capabilities", [])),
        )


@dataclass
class DiagnosticResult:
    """Container for a complete diagnostic run result.

    Holds all findings, recommendations, device capability summary,
    measured metrics and probe coverage for one diagnostic session.
    """

    device_serial: str
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    # Findings organized by category
    findings: Dict[FindingCategory, List[DiagnosticFinding]] = field(
        default_factory=lambda: {}
    )

    # Recommendations generated from findings
    recommendations: List[DiagnosticRecommendation] = field(
        default_factory=list
    )

    # Device capability summary
    device_capability: Optional[DeviceCapability] = field(default=None)

    # Measured numeric summary kept with the session (history/trends)
    metrics: Optional[Dict[str, Any]] = field(default=None)

    # Probe outcome counts the health coverage was derived from
    coverage_inputs: Optional[Dict[str, int]] = field(default=None)

    # Overall assessment notes
    assessment_notes: str = ""

    # Session metadata
    session_version: str = "1.0.0"
    generator: str = "UACC Diagnostic Intelligence"

    def add_finding(self, finding: DiagnosticFinding) -> None:
        """Add a finding, organized by category."""
        category = finding.category
        if category not in self.findings:
            self.findings[category] = []
        self.findings[category].append(finding)

    def add_recommendation(self, rec: DiagnosticRecommendation) -> None:
        """Add a recommendation."""
        self.recommendations.append(rec)

    def all_findings(self) -> List[DiagnosticFinding]:
        """Return every finding in the result, in insertion order."""
        rows: List[DiagnosticFinding] = []
        for category_findings in self.findings.values():
            rows.extend(category_findings)
        return rows

    def get_findings_by_severity(self, severity: FindingSeverity) -> List[DiagnosticFinding]:
        """Get all findings with the given severity."""
        return [f for f in self.all_findings() if f.severity == severity]

    def get_findings_by_status(self, status: FindingStatus) -> List[DiagnosticFinding]:
        """Get all findings with the given status."""
        return [f for f in self.all_findings() if f.status == status]

    def get_recommendations_by_type(self, rec_type: RecommendationType) -> List[DiagnosticRecommendation]:
        """Get all recommendations of a given type."""
        return [r for r in self.recommendations if r.recommendation_type == rec_type]

    def to_dict(self) -> Dict[str, Any]:
        """Convert to serializable dictionary."""
        return {
            "device_serial": self.device_serial,
            "timestamp": self.timestamp.isoformat(),
            "findings": {
                category.name: [f.to_dict() for f in findings]
                for category, findings in self.findings.items()
            },
            "recommendations": [r.to_dict() for r in self.recommendations],
            "device_capability": self.device_capability.to_dict() if self.device_capability else None,
            "metrics": self.metrics,
            "coverage_inputs": self.coverage_inputs,
            "assessment_notes": self.assessment_notes,
            "session_version": self.session_version,
            "generator": self.generator,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "DiagnosticResult":
        """Restore from dictionary."""
        result = cls(
            device_serial=data.get("device_serial", ""),
            timestamp=datetime.fromisoformat(data.get("timestamp", datetime.now(timezone.utc).isoformat())),
            metrics=data.get("metrics"),
            coverage_inputs=data.get("coverage_inputs"),
            assessment_notes=data.get("assessment_notes", ""),
            session_version=data.get("session_version", "1.0.0"),
            generator=data.get("generator", "UACC Diagnostic Intelligence"),
        )

        # Restore findings
        findings_data = data.get("findings") or {}
        for category_name, findings_list in findings_data.items():
            try:
                category = FindingCategory[category_name]
                result.findings[category] = [
                    DiagnosticFinding.from_dict(f) for f in findings_list
                ]
            except KeyError:
                # Unknown category - store as raw
                pass

        # Restore recommendations
        recs_data = data.get("recommendations") or []
        result.recommendations = [
            DiagnosticRecommendation.from_dict(r) for r in recs_data
        ]

        # Restore device capability
        cap_data = data.get("device_capability")
        if cap_data:
            result.device_capability = DeviceCapability.from_dict(cap_data)

        return result


@dataclass
class CompatibilityRequirement:
    """Compatibility requirements for a diagnostic finding or recommendation.

    Encodes the Android SDK version, manufacturer, and model requirements
    that must be met for a finding/recommendation to apply.
    """

    android_min_sdk: int = 0
    manufacturer_filter: Tuple[str, ...] = field(default_factory=lambda: ("",))
    model_filter: Tuple[str, ...] = field(default_factory=lambda: ("",))
    soc_requirements: Dict[str, Any] = field(default_factory=dict)  # soc_model -> requirements

    def applies_to(self, serial: str, manufacturer: str, model: str, sdk_version: int, soc_model: str = "") -> bool:
        """Check if these requirements are met for the given device."""
        if self.android_min_sdk > sdk_version:
            return False
        if self.manufacturer_filter and manufacturer not in self.manufacturer_filter:
            return False
        if self.model_filter and model not in self.model_filter:
            return False
        # SOC-level checks can be added here
        return True

    def to_dict(self) -> Dict[str, Any]:
        """Convert to serializable dictionary."""
        return {
            "android_min_sdk": self.android_min_sdk,
            "manufacturer_filter": list(self.manufacturer_filter),
            "model_filter": list(self.model_filter),
            "soc_requirements": self.soc_requirements,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CompatibilityRequirement":
        """Restore from dictionary."""
        return cls(
            android_min_sdk=data.get("android_min_sdk", 0),
            manufacturer_filter=tuple(data.get("manufacturer_filter", ("",))),
            model_filter=tuple(data.get("model_filter", ("",))),
            soc_requirements=data.get("soc_requirements", {}),
        )


# -------------------------------------------------------------------------
# Health Assessment
# -------------------------------------------------------------------------

class HealthStatus(Enum):
    """Overall device health status."""
    CRITICAL = auto()   # Critical verified issue; device may be impaired
    UNSTABLE = auto()   # High-severity verified issue; functioning but degraded
    HEALTHY = auto()    # No high/critical verified issue
    UNKNOWN = auto()    # Insufficient evidence to assess

    def __str__(self) -> str:
        return self.name.lower()


#: Statuses that count as evidence the analyzer actually obtained.
_VERIFIED_STATUSES = (
    FindingStatus.VERIFIED,
    FindingStatus.REPORTED,
    FindingStatus.INFERRED,
)


@dataclass
class HealthAssessment:
    """Health assessment for a device based on diagnostic findings.

    Important guidelines:
    - Do not assume missing information means healthy
    - Do not calculate a health score when evidence is insufficient
    - Clearly distinguish measured health from estimated health
    - Keep coverage (how much was measurable) separate from confidence
      (how much of the evidence is verified) and from the score itself

    Attributes:
        status: Overall health status
        score: Quantitative score (0-100), None if insufficient evidence
        coverage: Percentage of probeable checks that returned usable data
        confidence: Percentage of findings backed by verified evidence
        coverage_detail: Probe outcome counts, plus ``applicable`` (the total)
        notes: Human-readable coverage/confidence sentence
        measured_factors: Factors that were actually measured/probed
        estimated_factors: Factors that were inferred or estimated
        last_assessed: When this assessment was generated
    """

    status: HealthStatus
    score: Optional[int] = None  # 0-100, None if insufficient evidence
    coverage: Optional[int] = None  # 0-100, percentage of probes that returned data
    confidence: Optional[int] = None  # 0-100, None when nothing was measured
    coverage_detail: Dict[str, int] = field(default_factory=dict)
    notes: str = ""
    measured_factors: Tuple[str, ...] = field(default_factory=tuple)
    estimated_factors: Tuple[str, ...] = field(default_factory=tuple)
    last_assessed: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_dict(self) -> Dict[str, Any]:
        """Convert to serializable dictionary."""
        return {
            "status": self.status.name,
            "score": self.score,
            "coverage": self.coverage,
            "confidence": self.confidence,
            "coverage_detail": dict(self.coverage_detail),
            "notes": self.notes,
            "measured_factors": list(self.measured_factors),
            "estimated_factors": list(self.estimated_factors),
            "last_assessed": self.last_assessed.isoformat(),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "HealthAssessment":
        """Restore from dictionary (unknown/missing status becomes UNKNOWN)."""
        return cls(
            status=HealthStatus[data.get("status", "UNKNOWN")],
            score=data.get("score"),
            coverage=data.get("coverage"),
            confidence=data.get("confidence"),
            coverage_detail=dict(data.get("coverage_detail") or {}),
            notes=data.get("notes", ""),
            measured_factors=tuple(data.get("measured_factors", [])),
            estimated_factors=tuple(data.get("estimated_factors", [])),
            last_assessed=datetime.fromisoformat(
                data.get("last_assessed", datetime.now(timezone.utc).isoformat())),
        )

    @staticmethod
    def assess_from_findings(result: DiagnosticResult) -> "HealthAssessment":
        """Generate health assessment from a DiagnosticResult.

        Methodology:
        1. Coverage comes from the probe outcomes recorded on the result
           (``coverage_inputs``); it is 0 rather than None when no probe exists.
        2. No findings at all means UNKNOWN: an empty run is not a healthy device.
        3. A CRITICAL verified finding means CRITICAL, and no score is produced.
        4. Zero coverage means UNKNOWN with no score: when no probed value came
           back, whatever was read is not enough to call the device healthy.
        5. A HIGH verified finding means UNSTABLE.
        6. When every finding is unverified (unavailable/restricted/unsupported/
           failed/not probed), the result is UNKNOWN with no score.
        7. Otherwise the device is HEALTHY and the score is the percentage of
           verified findings that are merely informational; a LOW deviation
           therefore lowers the score without changing the status.

        The score is never calculated when the status is CRITICAL or UNKNOWN.
        """
        all_findings: List[DiagnosticFinding] = list(result.all_findings())

        coverage_inputs = dict(getattr(result, "coverage_inputs", None) or {})
        total = int(coverage_inputs.get("total", 0) or 0)
        usable = int(coverage_inputs.get("ok", 0) or 0)
        coverage_detail = {
            "ok": usable,
            "restricted": int(coverage_inputs.get("restricted", 0) or 0),
            "unavailable": int(coverage_inputs.get("unavailable", 0) or 0),
            "failed": int(coverage_inputs.get("failed", 0) or 0),
            "applicable": total,
        }
        coverage = int(round(100.0 * usable / total)) if total else 0

        verified = [f for f in all_findings if f.status in _VERIFIED_STATUSES]
        unverified = [f for f in all_findings if f.status not in _VERIFIED_STATUSES]

        # Confidence is only meaningful once something was actually measured.
        confidence: Optional[int] = None
        if total:
            confidence = (int(round(100.0 * len(verified) / len(all_findings)))
                          if all_findings else 0)

        measured = tuple(f.probe_identifier for f in verified if f.evidence.probe_id)
        estimated = tuple(f.probe_identifier for f in verified if not f.evidence.probe_id)

        def informational_ratio(findings: List[DiagnosticFinding]) -> Optional[int]:
            if not findings:
                return None
            good = sum(1 for f in findings
                       if f.severity in (FindingSeverity.INFORMATIONAL,))
            return int(round(100.0 * good / len(findings)))

        if not all_findings:
            status = HealthStatus.UNKNOWN
            score = None
        elif any(f.severity == FindingSeverity.CRITICAL for f in verified):
            status = HealthStatus.CRITICAL
            score = None
        elif not coverage:
            # Nothing probed successfully: missing evidence is never "healthy".
            status = HealthStatus.UNKNOWN
            score = None
        elif any(f.severity == FindingSeverity.HIGH for f in verified):
            status = HealthStatus.UNSTABLE
            score = informational_ratio(verified)
        elif not verified:
            # Every finding is an Android/OEM restriction, not a measurement.
            status = HealthStatus.UNKNOWN
            score = None
        else:
            status = HealthStatus.HEALTHY
            score = informational_ratio(verified)

        notes = (f"Coverage: {coverage}% of {total} probe(s) returned usable data"
                 f" ({usable} ok, {coverage_detail['restricted']} restricted,"
                 f" {coverage_detail['unavailable']} unavailable,"
                 f" {coverage_detail['failed']} failed)."
                 if total else
                 "Coverage: 0% - no probe was run, so nothing was measured.")
        notes += (f" Confidence: {confidence}% of findings are backed by verified evidence."
                  if confidence is not None else
                  " Confidence: n/a - no measurement to be confident about.")
        if unverified:
            notes += f" {len(unverified)} finding(s) could not be verified on this device."

        return HealthAssessment(
            status=status,
            score=score,
            coverage=coverage,
            confidence=confidence,
            coverage_detail=coverage_detail,
            notes=notes,
            measured_factors=measured,
            estimated_factors=estimated,
        )

    def __str__(self) -> str:
        return f"HealthStatus.{self.status.name}"


# -------------------------------------------------------------------------
# Module Export
# -------------------------------------------------------------------------

__all__ = [
    "FindingCategory",
    "FindingSeverity",
    "FindingStatus",
    "ConfidenceLevel",
    "RecommendationType",
    "DiagnosticEvidence",
    "DiagnosticFinding",
    "DiagnosticRecommendation",
    "DeviceCapability",
    "DiagnosticResult",
    "CompatibilityRequirement",
    "HealthStatus",
    "HealthAssessment",
    "compute_evidence_id",
]
