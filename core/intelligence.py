"""One place that runs the whole intelligence stack over already-collected data.

:class:`DeviceIntelligence` is a pure, cheap aggregate: profile -> capabilities ->
manufacturer -> correlations and reasoning -> insights -> risk-classified recommendations.
It performs no ADB call and touches no file, so the UI can rebuild it after a device switch or
a page refresh without any I/O on the GUI thread.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Sequence

from .capability_registry import CapabilityRegistry, build_registry
from .device_profile import DeviceProfile, build_profile
from .diagnostic_reasoning import ReasoningReport, reason
from .explanations import DiagnosticExplanation, explain_result
from .insights import InsightsReport, generate
from .manufacturer_intel import ManufacturerIntelligence, identify
from .optimization_intel import OptimizationReport, build_recommendations


@dataclass
class DeviceIntelligence:
    profile: DeviceProfile | None = None
    capabilities: CapabilityRegistry | None = None
    manufacturer: ManufacturerIntelligence | None = None
    reasoning: ReasoningReport | None = None
    insights: InsightsReport | None = None
    optimization: OptimizationReport | None = None
    explanations: tuple[DiagnosticExplanation, ...] = ()
    generated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    notes: str = ""

    # --------------------------------------------------------------- views
    @property
    def has_result(self) -> bool:
        if self.reasoning is None:
            return False
        return bool(self.reasoning.correlations.correlations or self.reasoning.contradictions)

    @property
    def insight_count(self) -> int:
        return len(self.insights.insights) if self.insights else 0

    @property
    def recommendation_count(self) -> int:
        return len(self.optimization.recommendations) if self.optimization else 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "generated_at": self.generated_at.isoformat(),
            "device_profile": self.profile.to_dict() if self.profile else None,
            "capabilities": self.capabilities.to_dict() if self.capabilities else None,
            "manufacturer": self.manufacturer.to_dict() if self.manufacturer else None,
            "reasoning": self.reasoning.to_dict() if self.reasoning else None,
            "insights": self.insights.to_dict() if self.insights else None,
            "optimization": self.optimization.to_dict() if self.optimization else None,
            "explanations": [e.to_dict() for e in self.explanations],
            "notes": self.notes,
        }

    @classmethod
    def build(cls, result: Any = None, snap: Any = None, adapter: Any = None,
              history: Sequence[dict] | None = None, settings: dict | None = None,
              sdk: int = 0, now: datetime | None = None, info: Any = None,
              live: dict | None = None, parsed: dict | None = None) -> "DeviceIntelligence":
        """Run every engine over the supplied data. Malformed input degrades, never raises.

        ``info``, ``live`` and ``parsed`` let a caller without a snapshot (the report builder)
        still supply the device data it already holds.
        """
        reference = now or datetime.now(timezone.utc)
        if reference.tzinfo is None:
            reference = reference.replace(tzinfo=timezone.utc)

        info = info if info is not None else (
            getattr(snap, "info", None) if snap is not None else None)
        live = live if live is not None else (
            getattr(snap, "live", None) if snap is not None else None)
        parsed = parsed if parsed is not None else (
            getattr(snap, "parsed", None) if snap is not None else None)
        adapter = adapter if adapter is not None else (
            getattr(snap, "adapter", None) if snap is not None else None)

        try:
            profile = build_profile(info, live if isinstance(live, dict) else {},
                                    parsed if isinstance(parsed, dict) else {}, now=reference)
        except Exception:
            profile = None
        try:
            capabilities = build_registry(snap, adapter)
        except Exception:
            capabilities = None
        try:
            manufacturer = identify(info, adapter)
        except Exception:
            manufacturer = None
        try:
            reasoning = reason(result, snap, history=history, now=reference)
        except Exception:
            reasoning = None
        try:
            insights = generate(profile=profile, registry=capabilities, result=result,
                                reasoning=reasoning, manufacturer=manufacturer,
                                history=history, now=reference)
        except Exception:
            insights = None

        effective_sdk = sdk or int(getattr(info, "sdk_version", 0) or 0)
        effective_settings = settings
        if effective_settings is None and snap is not None:
            raw = getattr(snap, "settings", None)
            effective_settings = raw if isinstance(raw, dict) else None
        try:
            optimization = build_recommendations(
                settings=effective_settings, sdk=effective_sdk, result=result,
                insights=insights, registry=capabilities, now=reference)
        except Exception:
            optimization = None
        try:
            explanations = explain_result(result, reasoning)
        except Exception:
            explanations = ()

        notes = ("Built only from data already collected for this device. No ADB command, probe "
                 "or file read happens here.")
        if result is None:
            notes += (" No diagnostic result is available, so correlations, contradictions and "
                      "finding-based insights are empty.")
        return cls(profile=profile, capabilities=capabilities, manufacturer=manufacturer,
                   reasoning=reasoning, insights=insights, optimization=optimization,
                   explanations=explanations, generated_at=reference, notes=notes)


__all__ = ["DeviceIntelligence"]
