"""Plain-language explanations for findings and correlations.

Each explanation answers the same six questions, using only what the finding already contains:

  what happened?      the detected condition
  why does it matter? the recorded impact (or the explanation when no impact was recorded)
  what evidence?      the probe, the raw reference and the human explanation
  confidence?         the recorded confidence, unchanged
  severity?           the recorded severity, unchanged
  what next?          the recorded actions, or an honest "nothing to change"

Nothing is invented: an empty field stays empty and is shown as "not recorded".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence


@dataclass
class DiagnosticExplanation:
    id: str
    kind: str                     # "finding" or "correlation"
    title: str
    what_happened: str
    why_it_matters: str
    evidence: tuple[str, ...] = ()
    confidence: str = ""
    severity: str = ""
    next_steps: tuple[str, ...] = ()
    unknown: tuple[str, ...] = ()
    category: str = ""
    source: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "kind": self.kind, "title": self.title,
            "what_happened": self.what_happened, "why_it_matters": self.why_it_matters,
            "evidence": list(self.evidence), "confidence": self.confidence,
            "severity": self.severity, "next_steps": list(self.next_steps),
            "unknown": list(self.unknown), "category": self.category, "source": self.source,
        }

    def summary(self) -> str:
        """One sentence for a card or report row."""
        return f"{self.title}: {self.what_happened}"


def _clean(items: Iterable[Any]) -> tuple[str, ...]:
    out: list[str] = []
    for item in items or ():
        text = str(item or "").strip()
        if text and text not in out:
            out.append(text)
    return tuple(out)


def explain_finding(finding: Any) -> DiagnosticExplanation:
    """Explain one :class:`core.diagnostics.DiagnosticFinding`."""
    evidence = getattr(finding, "evidence", None)
    probe = str(getattr(evidence, "probe_id", "") or getattr(finding, "probe_identifier", "") or "")
    raw = str(getattr(evidence, "raw_reference", "") or "")
    human = str(getattr(evidence, "human_explanation", "") or "")
    evidence_lines = _clean([
        f"probe: {probe}" if probe else "",
        f"raw: {raw}" if raw else "",
        human,
    ])
    next_steps = _clean(getattr(finding, "recommended_actions", ()))
    if not next_steps:
        next_steps = ("No device change is recommended from this finding; it is recorded for "
                      "context.",)
    limitation = str(getattr(finding, "limitation", "") or "").strip()
    unknown = (limitation,) if limitation else ()
    confidence = getattr(getattr(finding, "confidence", None), "name", "") or ""
    severity = getattr(getattr(finding, "severity", None), "name", "") or ""
    category = getattr(getattr(finding, "category", None), "name", "") or ""
    return DiagnosticExplanation(
        id=str(getattr(finding, "id", "") or ""),
        kind="finding",
        title=str(getattr(finding, "detected_condition", "") or "Diagnostic finding"),
        what_happened=str(getattr(finding, "detected_condition", "") or "not recorded"),
        why_it_matters=str(getattr(finding, "impact", "") or
                           getattr(finding, "explanation", "") or "not recorded"),
        evidence=evidence_lines,
        confidence=confidence,
        severity=severity,
        next_steps=next_steps,
        unknown=unknown,
        category=category,
        source=probe,
    )


def explain_correlation(correlation: Any) -> DiagnosticExplanation:
    """Explain one :class:`core.correlation_engine.Correlation`."""
    evidence = _clean(
        f"{getattr(item, 'label', '')}: {getattr(item, 'value', '')}"
        + (f" ({getattr(item, 'source', '')})" if getattr(item, "source", "") else "")
        for item in (getattr(correlation, "evidence", ()) or ()))
    next_steps = _clean(getattr(correlation, "recommended_investigation", ()))
    if not next_steps:
        next_steps = ("No action is suggested: the relationship is informational.",)
    category = getattr(getattr(correlation, "category", None), "value", "") or ""
    return DiagnosticExplanation(
        id=str(getattr(correlation, "id", "") or ""),
        kind="correlation",
        title=str(getattr(correlation, "title", "") or "Correlation"),
        what_happened=str(getattr(correlation, "explanation", "") or "not recorded"),
        why_it_matters=("A relationship between measurements can show where to look next; it is "
                        "not proof that this device is faulty."),
        evidence=evidence,
        confidence=getattr(getattr(correlation, "confidence", None), "name", "") or "",
        severity=getattr(getattr(correlation, "severity", None), "name", "") or "",
        next_steps=next_steps,
        unknown=_clean(getattr(correlation, "missing_evidence", ())),
        category=category,
        source=", ".join(getattr(correlation, "related_probes", ()) or ()),
    )


def explain_result(result: Any = None, report: Any = None,
                   limit: int | None = None) -> tuple[DiagnosticExplanation, ...]:
    """Explain every finding in a result and every correlation in a report."""
    out: list[DiagnosticExplanation] = []
    if result is not None:
        findings = getattr(result, "findings", None)
        rows: list[Any] = []
        if isinstance(findings, dict):
            for bucket in findings.values():
                rows.extend(bucket or ())
        elif isinstance(findings, (list, tuple)):
            rows.extend(findings)
        out.extend(explain_finding(f) for f in rows)
    if report is not None:
        correlations = (report.correlations.correlations
                        if hasattr(report, "correlations") and
                        hasattr(report.correlations, "correlations")
                        else getattr(report, "correlations", ()) or ())
        out.extend(explain_correlation(c) for c in correlations)
    if limit is not None:
        return tuple(out[:max(0, limit)])
    return tuple(out)


__all__ = [
    "DiagnosticExplanation",
    "explain_correlation",
    "explain_finding",
    "explain_result",
]
