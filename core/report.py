"""Diagnostic report generation (TXT / JSON / HTML).

The report contains only what was actually collected: device properties, the diagnostic
findings with their evidence, the recommendations and an explicit list of metrics that Android
restricted or that could not be read. Nothing is estimated to fill a gap.
"""
from __future__ import annotations

import html
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

from . import APP_NAME, APP_VERSION
from .report_storage import unique_path
from .diagnostics import (
    ConfidenceLevel,
    DiagnosticFinding,
    DiagnosticResult,
    FindingSeverity,
    FindingStatus,
    HealthAssessment,
    HealthStatus,
)
from .diagnostics_engine import health_for
from .intelligence import DeviceIntelligence

REPORT_VERSION = "1.1"
SEVERITY_ORDER = {
    FindingSeverity.CRITICAL: 0,
    FindingSeverity.HIGH: 1,
    FindingSeverity.MEDIUM: 2,
    FindingSeverity.LOW: 3,
    FindingSeverity.INFORMATIONAL: 4,
}

LIMITATIONS = (
    "All readings come from the unprivileged ADB shell user; root-only data is not shown.",
    "A single metrics sample is not a performance benchmark and no FPS value is reported.",
    "Metrics Android denies to the shell user are listed as restricted/unavailable, not estimated.",
    "No physical-device behaviour is claimed for devices other than the one this report was made on.",
)


def _now() -> datetime:
    return datetime.now(timezone.utc).astimezone()


def _fmt(value: Any) -> str:
    if value is None or value == "":
        return "not readable"
    if isinstance(value, float):
        return f"{value:.1f}"
    return str(value)


def all_findings(result: DiagnosticResult) -> list[DiagnosticFinding]:
    rows: list[DiagnosticFinding] = []
    for findings in result.findings.values():
        rows.extend(findings)
    return sorted(rows, key=lambda f: (SEVERITY_ORDER.get(f.severity, 9), f.category.name))


def summary_counts(result: DiagnosticResult) -> dict:
    counts = {sev.name.lower(): 0 for sev in FindingSeverity}
    for f in all_findings(result):
        counts[f.severity.name.lower()] += 1
    counts["total"] = sum(counts[sev.name.lower()] for sev in FindingSeverity)
    return counts


def _device_section(info) -> dict:
    if info is None:
        return {"reported": False}
    return {
        "reported": True,
        "title": getattr(info, "display_title", "") or "",
        "manufacturer": getattr(info, "manufacturer", "") or "",
        "brand": getattr(info, "brand", "") or "",
        "model": getattr(info, "model", "") or "",
        "codename": getattr(info, "codename", "") or "",
        "serial": getattr(info, "serial", "") or "",
        "build_id": getattr(info, "build_id", "") or "",
        "build_fingerprint": getattr(info, "build_fingerprint", "") or "",
        "bootloader_locked": getattr(info, "bootloader_locked", "") or "",
        "root": bool(getattr(info, "is_root", False)),
        "root_detail": getattr(info, "root_detail", "") or "",
        "low_ram_profile": bool(getattr(info, "is_low_ram", False)),
    }


def _android_section(info) -> dict:
    if info is None:
        return {"reported": False}
    return {
        "reported": True,
        "version": getattr(info, "android_version", "") or "",
        "sdk": getattr(info, "sdk_version", 0) or 0,
        "security_patch": (getattr(info, "props", {}) or {}).get("ro.build.version.security_patch", ""),
        "build_display": (getattr(info, "props", {}) or {}).get("ro.build.display.id", ""),
    }


def _hardware_section(info, live: dict, adapter) -> dict:
    if info is None:
        return {"reported": False}
    policies = live.get("policies") or []
    return {
        "reported": True,
        "soc_reported": getattr(info, "soc_model", "") or "",
        "soc_source": getattr(info, "soc_source", "") or "",
        "soc_vendor_published": getattr(info, "soc_published", "") or "",
        "soc_vendor_source": getattr(info, "soc_published_source", "") or "",
        "hardware_platform": getattr(info, "hardware_platform", "") or "",
        "cpu_abi": getattr(info, "cpu_architecture", "") or "",
        "cpu_cores": getattr(info, "cpu_cores", 0) or 0,
        "cpu_frequency_clusters": [
            {"name": p.get("name"), "current_mhz": (p.get("cur") or 0) // 1000 if p.get("cur") else None,
             "max_mhz": (p.get("hw_max") or 0) // 1000 if p.get("hw_max") else None,
             "governor": p.get("gov")}
            for p in policies
        ],
        "gpu_renderer": getattr(info, "gpu_renderer", "") or "not exposed to the shell user",
        "ram_total_bytes": (live.get("ram_total") or 0) * 1024,
        "storage_bytes": getattr(info, "total_storage_bytes", 0) or 0,
        "adapter": getattr(adapter, "manufacturer_name", "") or "Generic Android",
        "adapter_id": getattr(adapter, "adapter_id", "generic"),
    }


def _metrics_section(live: dict) -> dict:
    if not live:
        return {"collected": False}
    disk = live.get("disk")
    return {
        "collected": True,
        "cpu_load_pct": live.get("cpu_pct"),
        "ram_used_pct": live.get("ram_used_pct"),
        "ram_available_mb": live.get("ram_avail_mb"),
        "ram_total_kb": live.get("ram_total"),
        "memory_pressure_some10": live.get("psi_some10"),
        "memory_pressure_full10": live.get("psi_full10"),
        "swap_total_kb": live.get("swap_total"),
        "swap_free_kb": live.get("swap_free"),
        "battery_level_pct": live.get("batt_level"),
        "battery_status": live.get("batt_status"),
        "battery_temperature_c": live.get("batt_temp"),
        "battery_voltage_mv": live.get("batt_mv"),
        "battery_current_ma": live.get("cur_ma"),
        "powered_by": live.get("powered") or [],
        "thermal_status": live.get("thermal_status"),
        "hottest_zone_c": live.get("zone_max"),
        "thermal_zones": [{"name": n, "celsius": t} for n, t in (live.get("zones") or [])],
        "storage": ({"total_kb": disk[0], "used_kb": disk[1], "available_kb": disk[2]} if disk else None),
    }


def executive_summary(report: dict, intel: DeviceIntelligence | None = None) -> dict:
    """A short, factual summary of what the report contains. Never a diagnosis."""
    health = report.get("health") or {}
    summary = report.get("summary") or {}
    correlations = ((intel.reasoning.correlations.correlations
                     if intel and intel.reasoning else ()) or ())
    insights = (intel.insights.insights if intel and intel.insights else ()) or ()
    points: list[str] = []
    total = int(summary.get("total") or 0)
    points.append(f"{total} diagnostic finding(s) in this session.")
    actions = [f"{name} {summary.get(name, 0)}" for name in ("critical", "high", "medium")
               if summary.get(name)]
    if actions:
        points.append("Actionable severities: " + ", ".join(actions) + ".")
    if correlations:
        points.append(f"{len(correlations)} correlation(s) between measured signals; none is a "
                      "confirmed diagnosis.")
    if intel and intel.reasoning and intel.reasoning.contradictions:
        points.append(f"{len(intel.reasoning.contradictions)} contradiction(s) between readable "
                      "values are listed instead of being resolved silently.")
    if intel and intel.capabilities:
        points.append(f"{intel.capabilities.supported} capabilities supported, "
                      f"{intel.capabilities.blocked} blocked, out of "
                      f"{len(intel.capabilities.records)} known.")
    if insights:
        points.append(f"{len(insights)} insight(s), {intel.insights.high_priority} high priority.")
    if intel and intel.optimization:
        points.append(f"{len(intel.optimization.recommendations)} recommendation(s), "
                      f"{intel.optimization.safe} safe or low risk.")
    status = str(health.get("status") or "UNKNOWN")
    coverage = health.get("coverage")
    return {
        "headline": (f"{report.get('device', {}).get('title') or 'Device'}: {status.lower()}"
                     + (f", diagnostic coverage {coverage}%" if coverage is not None else "")),
        "status": status,
        "coverage": coverage,
        "confidence": health.get("confidence"),
        "key_points": points,
        "not_a_diagnosis": True,
    }


def _intelligence_sections(intel: DeviceIntelligence | None) -> dict:
    """JSON-friendly intelligence payload; every key exists even without an analysis pass."""
    if intel is None:
        return {
            "device_profile": None,
            "capability_matrix": [],
            "correlations": [],
            "contradictions": [],
            "root_causes": [],
            "historical_comparison": {"compared": False},
            "explanations": [],
            "insights": [],
            "optimization_intelligence": [],
            "missing_evidence": [],
        }
    reasoning = intel.reasoning
    correlations = (reasoning.correlations.correlations if reasoning else ()) or ()
    correlations_payload = []
    missing: list[str] = []
    for correlation in correlations:
        correlations_payload.append({
            "rule_id": correlation.rule_id,
            "title": correlation.title,
            "category": correlation.category.name,
            "severity": correlation.severity.name,
            "confidence": correlation.confidence.name,
            "explanation": correlation.explanation,
            "evidence": [e.to_dict() for e in correlation.evidence],
            "missing_evidence": list(correlation.missing_evidence),
            "recommended_investigation": list(correlation.recommended_investigation),
            "stale": correlation.stale,
        })
        missing.extend(correlation.missing_evidence)
    if intel.profile is not None:
        missing.extend(f"{f.label}: {f.provenance.name.lower()}" for f in intel.profile.missing())
    unique_missing: list[str] = []
    for item in missing:
        if item and item not in unique_missing:
            unique_missing.append(item)
    return {
        "device_profile": intel.profile.to_dict() if intel.profile else None,
        "capability_matrix": [r.to_dict() for r in (intel.capabilities.records
                                                   if intel.capabilities else ())],
        "correlations": correlations_payload,
        "contradictions": [c.to_dict() for c in (reasoning.contradictions
                                                 if reasoning else ())],
        "root_causes": [g.to_dict() for g in (reasoning.root_causes if reasoning else ())],
        "historical_comparison": (reasoning.history.to_dict() if reasoning else {"compared": False}),
        "explanations": [e.to_dict() for e in intel.explanations],
        "insights": [i.to_dict() for i in (intel.insights.insights if intel.insights else ())],
        "optimization_intelligence": [r.to_dict() for r in
                                      (intel.optimization.recommendations
                                       if intel.optimization else ())],
        "missing_evidence": unique_missing,
    }


def build_report(info, result: DiagnosticResult, live: dict | None = None,
                 history: Sequence[dict] | None = None, adapter=None,
                 caps: Iterable[Any] | None = None, extra: dict | None = None,
                 intelligence: DeviceIntelligence | None = None) -> dict:
    """Assemble the full report dictionary (the JSON format is this same structure).

    If *intelligence* is supplied it is reused verbatim: the report is rendered from
    the analysis that was already produced for this result, and ``DeviceIntelligence.build()``
    is not called again.

    If *intelligence* is ``None`` the function constructs intelligence from the raw device
    data the report already holds (``result``, *adapter*, *info*, *live*, the SDK version from
    *info*). That fallback is a safety net so a report can still be generated when no
    intelligence was built beforehand; the preferred workflow is to build intelligence once
    (for example during diagnostics) and pass the same object here so every report reflects
    the same analysis. ``history`` is the app's change log, not diagnostic sessions, and is
    deliberately not used as session history.
    """
    live = live or {}
    health = health_for(result) if result else HealthAssessment(status=HealthStatus.UNKNOWN)
    findings = all_findings(result) if result else []
    findings_rows = []
    for f in findings:
        findings_rows.append({
            "category": f.category.name,
            "severity": f.severity.name,
            "confidence": f.confidence.name,
            "status": f.status.name,
            "finding": f.detected_condition,
            "explanation": f.explanation,
            "impact": f.impact,
            "evidence": {
                "probe": f.evidence.probe_id,
                "raw_reference": f.evidence.raw_reference,
                "detected_at": f.evidence.detected_at.isoformat(),
            },
            "possible_causes": list(f.possible_causes),
            "recommended_actions": list(f.recommended_actions),
            "reversible": f.reversible,
            "restricted_verification": f.restricted_verification,
            "limitation": f.limitation,
            "android_min_sdk": f.android_min_sdk,
        })
    restricted = [row for row in findings_rows
                  if row["status"] in (FindingStatus.RESTRICTED.name, FindingStatus.UNAVAILABLE.name,
                                       FindingStatus.UNSUPPORTED.name, FindingStatus.FAILED.name,
                                       FindingStatus.NOT_PROBED.name, FindingStatus.UNKNOWN.name)]
    intel = intelligence
    if intel is None:
        # No intelligence object was supplied, so build one from the device data this report
        # already holds. ``history`` here is the app's change log, not diagnostic sessions, so
        # it is deliberately not used as session history.
        try:
            intel = DeviceIntelligence.build(
                result=result, adapter=adapter, info=info, live=live,
                sdk=int(getattr(info, "sdk_version", 0) or 0))
        except Exception:
            intel = None
    now = _now()
    report = {
        "report_version": REPORT_VERSION,
        "application": {"name": APP_NAME, "version": APP_VERSION},
        "generated_at": now.isoformat(),
        "generated_at_local": now.strftime("%Y-%m-%d %H:%M:%S %Z"),
        "device": _device_section(info),
        "android": _android_section(info),
        "hardware": _hardware_section(info, live, adapter),
        "health": health.to_dict(),
        "summary": summary_counts(result) if result else {"total": 0},
        "findings": findings_rows,
        "recommendations": [r.to_dict() for r in (result.recommendations if result else [])],
        "restricted_and_unavailable": restricted,
        "metrics": _metrics_section(live),
        "capabilities": [
            {"category": getattr(c, "category", ""), "name": getattr(c, "name", ""),
             "status": getattr(c, "status", ""), "details": getattr(c, "details", "")}
            for c in (caps or [])
        ],
        "change_history": list(history or [])[:25],
        "limitations": list(LIMITATIONS),
        "extra": extra or {},
    }
    report.update(_intelligence_sections(intel))
    report["executive_summary"] = executive_summary(report, intel)
    return report


# ---------------------------------------------------------------------------
# Renderers
# ---------------------------------------------------------------------------

def _txt_kv(rows: Iterable[tuple[str, Any]], indent: str = "  ") -> list[str]:
    return [f"{indent}{k:<30} {_fmt(v)}" for k, v in rows]


def _txt_intelligence(report: dict) -> list[str]:
    """TXT sections for the structured profile, capabilities, reasoning and recommendations."""
    lines: list[str] = []
    profile = report.get("device_profile")
    lines += ["", "-" * 78, "DEVICE PROFILE (with provenance)"]
    if not profile:
        lines.append("  No structured device profile was built.")
    else:
        lines.append(f"  Profile coverage: {profile.get('coverage_pct')}%"
                     f"  |  " + ", ".join(f"{k.lower()} {v}" for k, v in
                                         (profile.get("provenance_counts") or {}).items() if v))
        for section, items in (profile.get("sections") or {}).items():
            if not items:
                continue
            lines.append(f"  {section.upper()}")
            lines += _txt_kv([(item["label"], f"{item['display']}"
                               f"  [{item['provenance'].title()}]"
                               + (f"  ({item['source']})" if item.get("source") else ""))
                              for item in items], indent="    ")

    caps = report.get("capability_matrix") or []
    lines += ["", "-" * 78, "CAPABILITY MATRIX"]
    if not caps:
        lines.append("  No capability probe has run.")
    else:
        for cap in caps:
            lines.append(f"  [{cap['status'].replace('_', ' ').title()}] {cap['category']} - "
                         f"{cap['name']}")
            if cap.get("evidence"):
                lines.append(f"      {cap['evidence'][:200]}")

    correlations = report.get("correlations") or []
    lines += ["", "-" * 78, "CORRELATIONS"]
    if not correlations:
        lines.append("  No relationship between at least two readable signals was identified.")
    for c in correlations:
        lines += [f"  [{c['severity']}] {c['title']} ({c['category']}, "
                  f"{c['confidence']} confidence)",
                  f"      {c['explanation']}"]
        for item in c.get("evidence") or []:
            lines.append(f"      evidence: {item['label']} = {item['value']}"
                         + (f"  [{item['source']}]" if item.get("source") else ""))
        if c.get("missing_evidence"):
            lines.append("      unknown  : " + "; ".join(c["missing_evidence"][:4]))

    contradictions = report.get("contradictions") or []
    if contradictions:
        lines += ["", "-" * 78, "CONTRADICTIONS"]
        for c in contradictions:
            lines += [f"  [{c['severity']}] {c['title']}", f"      {c['explanation']}"]

    groups = report.get("root_causes") or []
    if groups:
        lines += ["", "-" * 78, "SHARED MEASUREMENT GROUPS"]
        for g in groups:
            lines.append(f"  {g['title']}: {', '.join(g['rule_ids'])}")
            lines.append(f"      {g['explanation']}")

    history = report.get("historical_comparison") or {}
    lines += ["", "-" * 78, "HISTORICAL COMPARISON"]
    if not history.get("compared"):
        lines.append("  " + str(history.get("notes") or
                                "At least two sessions are needed for a comparison."))
    else:
        lines.append(f"  Compared {history.get('sessions')} session(s); previous "
                     f"{history.get('previous_at')} -> current {history.get('current_at')}")
        for key, delta in (history.get("metric_deltas") or {}).items():
            lines.append(f"  {delta['label']:<26} {delta['previous']} -> {delta['current']}"
                         f"  ({delta['delta']:+g}{delta['unit']})")
        if history.get("new_rules"):
            lines.append("  New correlations: " + ", ".join(history["new_rules"]))
        if history.get("resolved_rules"):
            lines.append("  No longer present: " + ", ".join(history["resolved_rules"]))

    insights = report.get("insights") or []
    lines += ["", "-" * 78, "DEVICE INSIGHTS"]
    if not insights:
        lines.append("  No insight could be derived from the available data.")
    for item in insights:
        lines += [f"  [{item['priority']}] {item['title']}",
                  f"      {item['summary']}"]
        if item.get("evidence"):
            lines.append("      evidence: " + "; ".join(item["evidence"][:4]))
        if item.get("action"):
            lines.append(f"      next     : {item['action']}")

    recommendations = report.get("optimization_intelligence") or []
    lines += ["", "-" * 78, "OPTIMIZATION INTELLIGENCE"]
    if not recommendations:
        lines.append("  No recommendation could be derived for this device.")
    for rec in recommendations:
        lines += [f"  [{rec['risk']}] {rec['title']}",
                  f"      benefit    : {rec['expected_benefit']}",
                  f"      drawback   : {rec['potential_drawback']}",
                  f"      compatible : {rec['compatibility']}",
                  f"      reversible : {'yes' if rec['reversible'] else 'no'}"
                  f"   permission: {rec['requires_permission']}"]
        if rec.get("evidence"):
            lines.append("      evidence   : " + "; ".join(rec["evidence"][:4]))

    missing = report.get("missing_evidence") or []
    lines += ["", "-" * 78, "MISSING EVIDENCE"]
    if not missing:
        lines.append("  Every field used by this report was readable.")
    for item in missing:
        lines.append(f"  - {item}")
    return lines


def render_txt(report: dict) -> str:
    dev, android, hw = report["device"], report["android"], report["hardware"]
    lines = [
        "=" * 78,
        f" {report['application']['name']} - diagnostic report",
        f" Version {report['application']['version']}  |  report format {report['report_version']}",
        f" Generated {report['generated_at_local']}",
        "=" * 78,
        "",
    ]
    summary = report.get("executive_summary") or {}
    if summary:
        lines += ["EXECUTIVE SUMMARY", f"  {summary.get('headline', '')}"]
        lines += [f"  - {point}" for point in (summary.get("key_points") or [])]
        lines += ["  Measurements and relationships only: this is not a diagnosis.", ""]
    lines += ["DEVICE"]
    if dev.get("reported"):
        lines += _txt_kv([
            ("Model", dev["title"]), ("Manufacturer", dev["manufacturer"]), ("Brand", dev["brand"]),
            ("Codename", dev["codename"]), ("Serial", dev["serial"]), ("Build", dev["build_id"]),
            ("Bootloader locked", dev["bootloader_locked"]), ("Root", dev["root_detail"]),
        ])
    else:
        lines.append("  No device information was collected.")
    lines += ["", "ANDROID"] + _txt_kv([
        ("Version", android.get("version")), ("API level", android.get("sdk")),
        ("Security patch", android.get("security_patch")), ("Build display", android.get("build_display")),
    ])
    lines += ["", "HARDWARE"]
    if hw.get("reported"):
        lines += _txt_kv([
            ("SoC (reported by device)", hw["soc_reported"]),
            ("SoC source", hw["soc_source"]),
            ("SoC (vendor published, not read)", hw["soc_vendor_published"] or "n/a"),
            ("Platform identifier", hw["hardware_platform"]),
            ("CPU ABI", hw["cpu_abi"]), ("Logical cores", hw["cpu_cores"]),
            ("GPU", hw["gpu_renderer"]),
            ("RAM total", f"{hw['ram_total_bytes'] / 1024 ** 3:.2f} GB" if hw["ram_total_bytes"] else "not readable"),
            ("Storage (data partition)", f"{hw['storage_bytes'] / 1024 ** 3:.1f} GB" if hw["storage_bytes"] else "not readable"),
            ("Manufacturer adapter", hw["adapter"]),
        ])
        for cl in hw.get("cpu_frequency_clusters") or []:
            lines.append(f"    cluster {cl['name']}: {_fmt(cl['current_mhz'])} / {_fmt(cl['max_mhz'])} MHz"
                         f" governor {_fmt(cl['governor'])}")
    else:
        lines.append("  No hardware information was collected.")

    health = report["health"]
    lines += ["", "-" * 78, "HEALTH", f"  Status: {health.get('status')}"
              f"   Score: {health.get('score') if health.get('score') is not None else 'not scored'}",
              f"  Diagnostic coverage: {health.get('coverage') if health.get('coverage') is not None else 'n/a'}%"
              f"   Confidence: {health.get('confidence') if health.get('confidence') is not None else 'n/a'}%"]
    if health.get("notes"):
        lines.append("  " + str(health["notes"]))
    detail = health.get("coverage_detail") or {}
    if detail:
        lines.append("  Coverage detail: " + ", ".join(f"{k}={v}" for k, v in detail.items() if v))
    s = report["summary"]
    lines.append("  Findings: " + ", ".join(f"{k}={v}" for k, v in s.items() if k != "total" and v))
    lines += ["", "-" * 78, "FINDINGS"]
    if not report["findings"]:
        lines.append("  No findings (diagnostics were not run or returned nothing).")
    for f in report["findings"]:
        lines += [
            f"  [{f['severity']}] {f['category']} - {f['finding']}",
            f"      confidence : {f['confidence']}   status: {f['status']}",
            f"      explanation: {f['explanation']}",
            f"      evidence   : {f['evidence']['probe']} -> {f['evidence']['raw_reference'][:160]}",
            f"      impact     : {f['impact'] or 'n/a'}",
            f"      reversible : {'yes' if f['reversible'] else ('no' if f['reversible'] is False else 'n/a')}",
        ]
        if f["recommended_actions"]:
            lines.append("      actions    : " + "; ".join(f["recommended_actions"]))
        if f["limitation"]:
            lines.append(f"      limitation : {f['limitation']}")
        lines.append("")
    lines += ["-" * 78, "RECOMMENDATIONS"]
    if not report["recommendations"]:
        lines.append("  None.")
    for r in report["recommendations"]:
        lines += [f"  * {r['title']} ({r['recommendation_type']}, impact {r['estimated_impact']}"
                  f"{', reversible' if r['reversible'] else ', not reversible'})",
                  f"    {r['description']}"]
    lines += ["", "-" * 78, "RESTRICTED / UNAVAILABLE METRICS"]
    if not report["restricted_and_unavailable"]:
        lines.append("  None: every collected metric was readable.")
    for f in report["restricted_and_unavailable"]:
        lines.append(f"  - {f['category']}: {f['finding']} [{f['status']}]")
        if f["limitation"]:
            lines.append(f"    {f['limitation']}")
    lines += ["", "-" * 78, "LIVE METRICS (single sample)"]
    m = report["metrics"]
    if not m.get("collected"):
        lines.append("  No live sample was collected.")
    else:
        lines += _txt_kv([
            ("CPU load", f"{_fmt(m['cpu_load_pct'])} %"),
            ("RAM used", f"{_fmt(m['ram_used_pct'])} %"),
            ("RAM available", f"{_fmt(m['ram_available_mb'])} MB"),
            ("Memory pressure some/full", f"{_fmt(m['memory_pressure_some10'])} / {_fmt(m['memory_pressure_full10'])}"),
            ("Battery", f"{_fmt(m['battery_level_pct'])} % ({_fmt(m['battery_status'])})"),
            ("Battery temperature", f"{_fmt(m['battery_temperature_c'])} C"),
            ("Battery current", f"{_fmt(m['battery_current_ma'])} mA"),
            ("Thermal status", _fmt(m["thermal_status"])),
            ("Hottest thermal zone", f"{_fmt(m['hottest_zone_c'])} C"),
        ])
    lines += _txt_intelligence(report)
    lines += ["", "-" * 78, "LIMITATIONS"] + [f"  - {text}" for text in report["limitations"]]
    lines += ["", "Report generated by " + report["application"]["name"] + ".", ""]
    return "\n".join(lines)


def render_html(report: dict) -> str:
    esc = html.escape
    dev, android, hw, health = report["device"], report["android"], report["hardware"], report["health"]
    sev_color = {"CRITICAL": "#f87171", "HIGH": "#fb923c", "MEDIUM": "#fbbf24",
                 "LOW": "#60a5fa", "INFORMATIONAL": "#94a3b8"}
    parts: list[str] = []
    parts.append(f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<title>{esc(report['application']['name'])} report</title>
<style>
body{{font-family:'Segoe UI',Arial,sans-serif;background:#0b0d12;color:#e6e8ee;margin:0;padding:28px}}
h1{{font-size:22px;margin:0 0 4px}} h2{{font-size:15px;color:#6ea8ff;margin:26px 0 8px;
text-transform:uppercase;letter-spacing:.06em}}
.muted{{color:#8e98ad;font-size:12px}}
.badge{{display:inline-block;padding:2px 8px;border-radius:6px;font-size:11px;font-weight:700;
background:#1b2234;border:1px solid #2a3550;margin-right:6px}}
table{{border-collapse:collapse;width:100%;margin:8px 0;font-size:13px}}
th,td{{border:1px solid #232733;padding:6px 9px;text-align:left;vertical-align:top}}
th{{background:#161a25;color:#cbd5e1;font-weight:600}}
tr:nth-child(even) td{{background:#10131b}}
.card{{background:#141722;border:1px solid #1f2433;border-radius:10px;padding:14px 16px;margin:10px 0}}
.finding{{border-left:3px solid #2a3550;padding:8px 12px;margin:8px 0;background:#10131b;border-radius:6px}}
pre{{white-space:pre-wrap;word-break:break-word;color:#cbd5e1;font-size:12px}}
</style></head><body>""")
    parts.append(f"<h1>{esc(report['application']['name'])} - diagnostic report</h1>")
    parts.append(f"<div class='muted'>Version {esc(report['application']['version'])} &middot; "
                 f"generated {esc(report['generated_at_local'])} &middot; format "
                 f"{esc(report['report_version'])}</div>")
    summary = report.get("executive_summary") or {}
    if summary:
        parts.append("<div class='card'><b>Executive summary</b>")
        parts.append(f"<div style='margin-top:6px'>{esc(str(summary.get('headline', '')))}</div>")
        parts.append("<ul class='muted'>")
        for point in summary.get("key_points") or []:
            parts.append(f"<li>{esc(str(point))}</li>")
        parts.append("</ul><div class='muted'>Measurements and relationships only: this is "
                     "not a diagnosis.</div></div>")

    parts.append("<h2>Device</h2><div class='card'><table>")
    if dev.get("reported"):
        for k, v in (("Model", dev["title"]), ("Manufacturer", dev["manufacturer"]),
                     ("Brand", dev["brand"]), ("Codename", dev["codename"]), ("Serial", dev["serial"]),
                     ("Build", dev["build_id"]), ("Bootloader", dev["bootloader_locked"]),
                     ("Root", dev["root_detail"]),
                     ("Android", f"{android.get('version')} (API {android.get('sdk')})"),
                     ("Security patch", android.get("security_patch") or "not reported")):
            parts.append(f"<tr><th style='width:220px'>{esc(k)}</th><td>{esc(_fmt(v))}</td></tr>")
    else:
        parts.append("<tr><td>No device information was collected.</td></tr>")
    parts.append("</table></div>")

    parts.append("<h2>Hardware</h2><div class='card'><table>")
    if hw.get("reported"):
        rows = [("SoC (device reported)", hw["soc_reported"]),
                ("SoC evidence source", hw["soc_source"]),
                ("SoC (vendor published, not read from device)",
                 hw["soc_vendor_published"] or "not available"),
                ("Platform identifier", hw["hardware_platform"]),
                ("CPU ABI / cores", f"{hw['cpu_abi']} / {hw['cpu_cores']}"),
                ("GPU", hw["gpu_renderer"]),
                ("RAM total", f"{hw['ram_total_bytes'] / 1024 ** 3:.2f} GB" if hw["ram_total_bytes"] else "not readable"),
                ("Data partition", f"{hw['storage_bytes'] / 1024 ** 3:.1f} GB" if hw["storage_bytes"] else "not readable"),
                ("Manufacturer adapter", f"{hw['adapter']} ({hw['adapter_id']})")]
        for k, v in rows:
            parts.append(f"<tr><th style='width:320px'>{esc(k)}</th><td>{esc(_fmt(v))}</td></tr>")
        for cl in hw.get("cpu_frequency_clusters") or []:
            parts.append(f"<tr><th style='width:320px'>Cluster {esc(str(cl['name']))}</th>"
                         f"<td>{esc(_fmt(cl['current_mhz']))} / {esc(_fmt(cl['max_mhz']))} MHz, "
                         f"governor {esc(_fmt(cl['governor']))}</td></tr>")
    else:
        parts.append("<tr><td>No hardware information was collected.</td></tr>")
    parts.append("</table></div>")

    score = health.get("score")
    parts.append("<h2>Health</h2><div class='card'>")
    parts.append(f"<span class='badge'>Status: {esc(str(health.get('status')))}</span>")
    parts.append(f"<span class='badge'>Score: {esc('not scored' if score is None else str(score))}</span>")
    parts.append(f"<span class='badge'>Coverage: {esc('n/a' if health.get('coverage') is None else str(health.get('coverage')) + '%')}</span>")
    parts.append(f"<span class='badge'>Confidence: {esc('n/a' if health.get('confidence') is None else str(health.get('confidence')) + '%')}</span>")
    if health.get("notes"):
        parts.append(f"<div class='muted' style='margin-top:8px'>{esc(str(health['notes']))}</div>")
    s = report["summary"]
    parts.append("<div class='muted' style='margin-top:8px'>"
                 + esc(", ".join(f"{k}={v}" for k, v in s.items() if k != "total" and v))
                 + "</div></div>")

    parts.append("<h2>Findings</h2>")
    if not report["findings"]:
        parts.append("<div class='card muted'>No findings.</div>")
    for f in report["findings"]:
        color = sev_color.get(f["severity"], "#94a3b8")
        parts.append(f"<div class='finding' style='border-left-color:{color}'>")
        parts.append(f"<b>[{esc(f['severity'])}] {esc(f['category'])} &middot; {esc(f['finding'])}</b>")
        parts.append(f"<div class='muted'>{esc(f['confidence'])} confidence &middot; {esc(f['status'])}"
                     f"{' &middot; reversible' if f['reversible'] else ''}</div>")
        parts.append(f"<div>{esc(f['explanation'])}</div>")
        if f["impact"]:
            parts.append(f"<div class='muted'>Impact: {esc(f['impact'])}</div>")
        parts.append(f"<pre>Evidence [{esc(f['evidence']['probe'])}]: "
                     f"{esc(f['evidence']['raw_reference'][:400])}</pre>")
        if f["recommended_actions"]:
            parts.append("<div class='muted'>Suggested action: "
                         + esc("; ".join(f["recommended_actions"])) + "</div>")
        if f["limitation"]:
            parts.append(f"<div class='muted'>Limit: {esc(f['limitation'])}</div>")
        parts.append("</div>")

    parts.append("<h2>Recommendations</h2>")
    if report["recommendations"]:
        parts.append("<table><tr><th>Recommendation</th><th>Type</th><th>Impact</th>"
                     "<th>Reversible</th><th>Why</th></tr>")
        for r in report["recommendations"]:
            parts.append(f"<tr><td>{esc(r['title'])}</td><td>{esc(r['recommendation_type'])}</td>"
                         f"<td>{esc(r['estimated_impact'])}</td><td>{'yes' if r['reversible'] else 'no'}</td>"
                         f"<td>{esc(r['description'])}</td></tr>")
        parts.append("</table>")
    else:
        parts.append("<div class='card muted'>None.</div>")

    parts.append("<h2>Restricted / unavailable metrics</h2>")
    if report["restricted_and_unavailable"]:
        parts.append("<table><tr><th>Category</th><th>Item</th><th>Status</th><th>Reason</th></tr>")
        for f in report["restricted_and_unavailable"]:
            parts.append(f"<tr><td>{esc(f['category'])}</td><td>{esc(f['finding'])}</td>"
                         f"<td>{esc(f['status'])}</td><td>{esc(f['limitation'] or f['explanation'])}</td></tr>")
        parts.append("</table>")
    else:
        parts.append("<div class='card muted'>None.</div>")

    m = report["metrics"]
    parts.append("<h2>Live metrics (single sample)</h2>")
    if m.get("collected"):
        parts.append("<table><tr><th>Metric</th><th>Value</th></tr>")
        for k, v in (("CPU load", f"{_fmt(m['cpu_load_pct'])} %"),
                     ("RAM used", f"{_fmt(m['ram_used_pct'])} %"),
                     ("RAM available", f"{_fmt(m['ram_available_mb'])} MB"),
                     ("Memory pressure some/full (PSI 10s)",
                      f"{_fmt(m['memory_pressure_some10'])} / {_fmt(m['memory_pressure_full10'])}"),
                     ("Battery", f"{_fmt(m['battery_level_pct'])} % ({_fmt(m['battery_status'])})"),
                     ("Battery temperature", f"{_fmt(m['battery_temperature_c'])} C"),
                     ("Thermal status", _fmt(m["thermal_status"])),
                     ("Hottest thermal zone", f"{_fmt(m['hottest_zone_c'])} C")):
            parts.append(f"<tr><th>{esc(k)}</th><td>{esc(v)}</td></tr>")
        for z in m.get("thermal_zones") or []:
            parts.append(f"<tr><th>Zone {esc(z['name'])}</th><td>{z['celsius']:.1f} C</td></tr>")
        parts.append("</table>")
    else:
        parts.append("<div class='card muted'>No live sample was collected.</div>")

    if report.get("capabilities"):
        parts.append("<h2>Detected capabilities</h2><table><tr><th>Category</th><th>Capability</th>"
                     "<th>Status</th><th>Evidence</th></tr>")
        for c in report["capabilities"]:
            parts.append(f"<tr><td>{esc(c['category'])}</td><td>{esc(c['name'])}</td>"
                         f"<td>{esc(c['status'])}</td><td>{esc(c['details'][:200])}</td></tr>")
        parts.append("</table>")

    if report.get("change_history"):
        parts.append("<h2>Recent changes made by this app</h2><table><tr><th>Time</th><th>Action</th>"
                     "<th>Target</th><th>OK</th><th>Detail</th></tr>")
        for h in report["change_history"]:
            parts.append(f"<tr><td>{esc(str(h.get('time', '')))}</td><td>{esc(str(h.get('action', '')))}</td>"
                         f"<td>{esc(str(h.get('target', '')))}</td><td>{esc(str(h.get('ok', '')))}</td>"
                         f"<td>{esc(str(h.get('detail', ''))[:160])}</td></tr>")
        parts.append("</table>")

    profile = report.get("device_profile") or {}
    parts.append("<h2>Device profile (with provenance)</h2>")
    if not profile:
        parts.append("<div class='card muted'>No structured profile was built.</div>")
    else:
        parts.append(f"<div class='muted' style='margin-bottom:6px'>Profile coverage "
                     f"{esc(str(profile.get('coverage_pct')))}%</div>")
        parts.append("<table><tr><th>Section</th><th>Field</th><th>Value</th>"
                     "<th>Provenance</th><th>Source</th></tr>")
        for section, items in (profile.get("sections") or {}).items():
            for item in items:
                parts.append(f"<tr><td>{esc(section)}</td><td>{esc(item['label'])}</td>"
                             f"<td>{esc(str(item['display']))}</td>"
                             f"<td>{esc(item['provenance'].title())}</td>"
                             f"<td>{esc(str(item.get('source') or ''))}</td></tr>")
        parts.append("</table>")

    caps = report.get("capability_matrix") or []
    parts.append("<h2>Capability matrix</h2>")
    if not caps:
        parts.append("<div class='card muted'>No capability probe has run.</div>")
    else:
        parts.append("<table><tr><th>Category</th><th>Capability</th><th>Status</th>"
                     "<th>Evidence</th></tr>")
        for cap in caps:
            parts.append(f"<tr><td>{esc(cap['category'])}</td><td>{esc(cap['name'])}</td>"
                         f"<td>{esc(cap['status'].replace('_', ' ').title())}</td>"
                         f"<td>{esc(str(cap.get('evidence', ''))[:220])}</td></tr>")
        parts.append("</table>")

    correlations = report.get("correlations") or []
    parts.append("<h2>Correlations</h2>")
    if not correlations:
        parts.append("<div class='card muted'>No relationship between at least two readable "
                     "signals was identified.</div>")
    for c in correlations:
        color = sev_color.get(c["severity"], "#94a3b8")
        parts.append(f"<div class='finding' style='border-left-color:{color}'>")
        parts.append(f"<b>[{esc(c['severity'])}] {esc(c['title'])}</b>")
        parts.append(f"<div class='muted'>{esc(c['category'])} &middot; {esc(c['confidence'])}"
                     " confidence &middot; correlation, not a diagnosis</div>")
        parts.append(f"<div>{esc(c['explanation'])}</div>")
        for item in c.get("evidence") or []:
            parts.append(f"<div class='muted'>evidence: {esc(item['label'])} = "
                         f"{esc(str(item['value']))}</div>")
        if c.get("missing_evidence"):
            parts.append(f"<div class='muted'>unknown: {esc('; '.join(c['missing_evidence'][:4]))}</div>")
        parts.append("</div>")

    contradictions = report.get("contradictions") or []
    if contradictions:
        parts.append("<h2>Contradictions between readable values</h2>")
        for c in contradictions:
            parts.append(f"<div class='finding'><b>{esc(c['title'])}</b>"
                         f"<div class='muted'>{esc(c['explanation'])}</div></div>")

    insights = report.get("insights") or []
    parts.append("<h2>Device insights</h2>")
    if not insights:
        parts.append("<div class='card muted'>No insight could be derived.</div>")
    for item in insights:
        parts.append(f"<div class='finding'><b>[{esc(item['priority'])}] {esc(item['title'])}</b>"
                     f"<div>{esc(item['summary'])}</div>")
        if item.get("evidence"):
            parts.append(f"<div class='muted'>evidence: {esc('; '.join(item['evidence'][:4]))}</div>")
        if item.get("action"):
            parts.append(f"<div class='muted'>next: {esc(item['action'])}</div>")
        parts.append("</div>")

    recommendations_intel = report.get("optimization_intelligence") or []
    parts.append("<h2>Optimization intelligence</h2>")
    if not recommendations_intel:
        parts.append("<div class='card muted'>No recommendation could be derived.</div>")
    else:
        parts.append("<table><tr><th>Risk</th><th>Recommendation</th><th>Benefit</th>"
                     "<th>Drawback</th><th>Reversible</th><th>Permission</th></tr>")
        for rec in recommendations_intel:
            parts.append(f"<tr><td>{esc(rec['risk'])}</td><td>{esc(rec['title'])}</td>"
                         f"<td>{esc(rec['expected_benefit'])}</td>"
                         f"<td>{esc(rec['potential_drawback'])}</td>"
                         f"<td>{'yes' if rec['reversible'] else 'no'}</td>"
                         f"<td>{esc(rec['requires_permission'])}</td></tr>")
        parts.append("</table>")

    history = report.get("historical_comparison") or {}
    parts.append("<h2>Historical comparison</h2>")
    if not history.get("compared"):
        parts.append(f"<div class='card muted'>{esc(str(history.get('notes') or 'At least two sessions are needed.'))}</div>")
    else:
        parts.append(f"<div class='muted'>Previous {esc(str(history.get('previous_at')))}"
                     f" &rarr; current {esc(str(history.get('current_at')))}</div>")
        parts.append("<table><tr><th>Metric</th><th>Previous</th><th>Current</th><th>Delta</th></tr>")
        for _key, delta in (history.get("metric_deltas") or {}).items():
            parts.append(f"<tr><td>{esc(delta['label'])}</td><td>{esc(str(delta['previous']))}</td>"
                         f"<td>{esc(str(delta['current']))}</td>"
                         f"<td>{delta['delta']:+g}{esc(delta['unit'])}</td></tr>")
        parts.append("</table>")

    missing = report.get("missing_evidence") or []
    parts.append("<h2>Missing evidence</h2>")
    if not missing:
        parts.append("<div class='card muted'>Every field used by this report was readable.</div>")
    else:
        parts.append("<ul>" + "".join(f"<li class='muted'>{esc(str(item))}</li>"
                                      for item in missing) + "</ul>")

    parts.append("<h2>Limitations</h2><ul>")
    for text in report["limitations"]:
        parts.append(f"<li class='muted'>{esc(text)}</li>")
    parts.append("</ul></body></html>")
    return "".join(parts)


def stamp() -> str:
    return time.strftime("%Y%m%d_%H%M%S")


def safe_serial(serial: str | None) -> str:
    import re
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", serial or "unknown")


def write_report(folder, report: dict, fmt: str = "html") -> Path:
    """Write one format into `folder` and return the created path.

    An existing file is never replaced: the name gets a numeric suffix instead.
    """
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    name = f"diagnostic_{stamp()}_{safe_serial(report['device'].get('serial'))}.{fmt}"
    path = unique_path(folder, name)
    if fmt == "json":
        path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    elif fmt == "txt":
        path.write_text(render_txt(report), encoding="utf-8")
    elif fmt == "html":
        path.write_text(render_html(report), encoding="utf-8")
    else:
        raise ValueError(f"unsupported report format: {fmt}")
    return path


def generate_reports(folder, report: dict, formats: Sequence[str] = ("txt", "json", "html")) -> list[Path]:
    return [write_report(folder, report, fmt) for fmt in formats]
