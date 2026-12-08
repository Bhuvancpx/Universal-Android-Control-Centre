"""Diagnostics check definitions and a diagnosis engine.

These checks reuse the existing device-info infrastructure (ADB shell scripts and
parsers) and the existing report generator, so diagnostics stays read-only and
does not invent new device queries.

Every check has an explicit verdict:
  - PASS      - the check ran and looked healthy
  - WARN      - the check ran with a borderline or degraded result
  - FAIL      - the check ran and found a clearly unhealthy result
  - UNAVAILABLE - the check could not be performed (disconnected, missing command,
                 blocked source, missing parsing result)

Missing information is UNAVAILABLE, never FAIL. A device with no battery report
does not fail the diagnostics because of that.
"""
from __future__ import annotations
import html, json, time
from dataclasses import dataclass, field
from typing import Any
from pathlib import Path

from . import parsers as P

# ---------------------------------------------------------------------------
# Verdict constants, reused by the UI and the test suite
# ---------------------------------------------------------------------------
PASS = "pass"
WARN = "warn"
FAIL = "fail"
UNAVAILABLE = "unavailable"

VERDICT_TONE = {
    PASS: "success",
    WARN: "warning",
    FAIL: "danger",
    UNAVAILABLE: "muted",
}

# ---------------------------------------------------------------------------
# Diagnostic categories supported by this page
# ---------------------------------------------------------------------------
CATEGORY_CONNECTION = "ADB connectivity"
CATEGORY_IDENTITY = "Device identification"
CATEGORY_BATTERY = "Battery information"
CATEGORY_STORAGE = "Storage availability"
CATEGORY_MEMORY = "Memory information"
CATEGORY_SYSTEM = "Android system information"

CATEGORY_ORDER = (
    CATEGORY_CONNECTION,
    CATEGORY_IDENTITY,
    CATEGORY_BATTERY,
    CATEGORY_STORAGE,
    CATEGORY_MEMORY,
    CATEGORY_SYSTEM,
)


# ---------------------------------------------------------------------------
# A single diagnostic line
# ---------------------------------------------------------------------------
@dataclass
class Check:
    category: str
    name: str
    verdict: str
    text: str
    explanation: str
    detail: str = ""


def _unavailable(category: str, name: str, explanation: str,
                 detail: str = "the requested information could not be read",
                 ) -> Check:
    return Check(category=category, name=name, verdict=UNAVAILABLE,
                 text="Unavailable", explanation=explanation, detail=detail)


# ---------------------------------------------------------------------------
# Helpers shared by the diagnostic checks
# ---------------------------------------------------------------------------
@dataclass
class DevInfo:
    """Structured device identification built on top of the existing STATIC parser."""
    props: dict[str, str]
    nproc: str | None
    serial: str | None
    transport: str | None
    raw: str | None


def build_device_info(props: dict[str, str], nproc: str | None, serial: str | None,
                      transport: str | None, raw: str | None) -> DevInfo:
    return DevInfo(props=props, nproc=nproc, serial=serial, transport=transport, raw=raw)


def build_device_info_from_parser(parsed_static: dict, serial: str | None,
                                   transport: str | None) -> DevInfo:
    """Build DevInfo from a parser output plus the current ADB identity."""
    props = parsed_static.get("props") or {}
    nproc = parsed_static.get("nproc") or None
    return build_device_info(props, nproc, serial, transport, None)


# ---------------------------------------------------------------------------
# Check constructors
# ---------------------------------------------------------------------------
def connection_check(connected: bool, serial: str | None,
                     transport: str | None, message: str | None) -> Check:
    if not connected:
        return Check(
            category=CATEGORY_CONNECTION,
            name="ADB connection",
            verdict=UNAVAILABLE,
            text="Not connected",
            explanation="The app is not currently connected to the device over ADB.",
            detail=message or "no ADB session",
        )
    bits = []
    if serial:
        bits.append(f"Serial {serial}")
    if transport:
        bits.append(f"Transport {transport}")
    return Check(
        category=CATEGORY_CONNECTION,
        name="ADB connection",
        verdict=PASS,
        text="Connected",
        explanation="ADB can reach the device and the shell sessions used by this app are working.",
        detail=" · ".join(bits) if bits else "connected",
    )


def identity_check(info: DevInfo) -> Check:
    if not info.props:
        return _unavailable(
            CATEGORY_IDENTITY,
            "Device identification",
            "Device system properties were not available "
            "(no ADB session or the property script did not return data).",
        )

    model = info.props.get("ro.product.model") or ""
    device = info.props.get("ro.product.device") or ""
    name = info.props.get("ro.product.name") or ""
    release = info.props.get("ro.build.version.release") or ""
    sdk = info.props.get("ro.build.version.sdk") or ""
    build_id = info.props.get("ro.build.display.id") or ""
    fingerprint = info.props.get("ro.build.fingerprint") or ""
    codename = info.props.get("ro.product.device") or ""

    if not model and not device and not release:
        return _unavailable(
            CATEGORY_IDENTITY,
            "Device identification",
            "No recognizable device identity was returned "
            "from the device properties.",
        )

    parts: list[str] = []
    if model:
        parts.append(model)
    if device:
        parts.append(f"({device})")
    if codename and codename != device:
        parts.append(f"codename {codename}")
    if release:
        parts.append(f"Android {release}")
    if sdk:
        parts.append(f"API {sdk}")
    if build_id:
        parts.append(f"build {build_id}")
    if fingerprint:
        parts.append(f"fingerprint {fingerprint}")
    if info.nproc:
        parts.append(f"{info.nproc} logical cores")

    id_bits = "; ".join(parts) if parts else "device identity available"
    id_detail: list[str] = []
    if info.serial:
        id_detail.append(f"serial {info.serial}")
    if info.transport:
        id_detail.append(f"transport {info.transport}")

    return Check(
        category=CATEGORY_IDENTITY,
        name="Device identification",
        verdict=PASS,
        text=id_bits,
        explanation="Read-only device properties reported by the device.",
        detail=" · ".join(id_detail) if id_detail else id_bits,
    )


def _battery_check_from_sample(sample: dict) -> Check:
    level = sample.get("batt_level")
    temp = sample.get("batt_temp")
    status = sample.get("batt_status")
    voltage = sample.get("batt_mv")
    current = sample.get("cur_ma")
    thermal = sample.get("thermal_status")
    zones = sample.get("zones")

    if level is None and temp is None and not status:
        return _unavailable(
            CATEGORY_BATTERY,
            "Battery information",
            "The device did not expose battery data to the shell user "
            "(dumpsys battery / sys class power supply were not readable).",
        )

    bits: list[str] = []
    if level is not None:
        bits.append(f"{level}%")
    if temp is not None:
        bits.append(f"{temp:.1f} °C")
    if status:
        bits.append(status)
    if voltage is not None:
        bits.append(f"{voltage / 1000:.2f} V")
    if current is not None:
        bits.append(f"{current:.0f} mA")

    detail = " · ".join(bits) if bits else "battery data partially available"

    verdict = PASS
    if level is not None and level <= 9:
        verdict = FAIL
    elif level is not None and level <= 19:
        verdict = WARN
    if temp is not None and temp >= 45.1:
        verdict = FAIL
    elif temp is not None and temp >= 40.1:
        verdict = WARN if verdict == PASS else verdict

    thermal_state = PASS
    if thermal is not None and thermal >= 3:
        thermal_state = FAIL
    elif thermal is not None and thermal >= 2:
        thermal_state = WARN

    if thermal_state == FAIL:
        verdict = FAIL
    elif thermal_state == WARN and verdict == PASS:
        verdict = WARN

    zone_text = ""
    if zones:
        hottest = max(zones, key=lambda z: z[1])
        zone_text = f"hottest zone {hottest[0]} {hottest[1]:.0f} °C"

    explanation_bits: list[str] = []
    if verdict == PASS:
        explanation_bits.append("Battery readings are within normal ranges.")
    else:
        explanation_bits.append(
            "A battery or thermal reading is outside the comfortable range."
        )
    if level is None and temp is not None:
        explanation_bits.append(
            "Charge level was not exposed; only the temperature was used."
        )
    elif temp is None and level is not None:
        explanation_bits.append(
            "Battery temperature was not exposed; only the charge level was used."
        )
    if zone_text:
        explanation_bits.append(zone_text)

    return Check(
        category=CATEGORY_BATTERY,
        name="Battery information",
        verdict=verdict,
        text=detail,
        explanation=" ".join(explanation_bits),
        detail=detail,
    )


def storage_check_from_sample(sample: dict) -> Check:
    disk = sample.get("disk")
    if disk is None:
        return _unavailable(
            CATEGORY_STORAGE,
            "Storage availability",
            "Storage usage was not exposed by the device "
            "(/data usage was not readable from df).",
        )

    total, used, free = disk
    if total <= 0:
        return _unavailable(
            CATEGORY_STORAGE,
            "Storage availability",
            "The device reported unusable storage numbers.",
        )

    used_pct = 100 * used / total if total else 0
    free_gb = free / (1024 * 1024)
    used_gb = used / (1024 * 1024)
    total_gb = total / (1024 * 1024)

    verdict = PASS
    if used_pct >= 90:
        verdict = FAIL
    elif used_pct >= 80:
        verdict = WARN

    explanation = (
        f"Storage on /data: {used_gb:.1f} GB used of {total_gb:.1f} GB "
        f"({used_pct:.0f}%), {free_gb:.1f} GB free."
    )
    if verdict == WARN:
        explanation += " Free space is getting low."
    elif verdict == FAIL:
        explanation += (
            " Very little free space remains; "
            "this can affect performance and updates."
        )

    return Check(
        category=CATEGORY_STORAGE,
        name="Storage availability",
        verdict=verdict,
        text=f"{used_pct:.0f}% used",
        explanation=explanation,
        detail=f"{used_gb:.1f} / {total_gb:.1f} GB · {free_gb:.1f} GB free",
    )


def memory_check_from_sample(sample: dict) -> Check:
    ram_total = sample.get("ram_total")
    ram_avail = sample.get("ram_avail")
    ram_used_pct = sample.get("ram_used_pct")
    psi_some = sample.get("psi_some10")
    psi_full = sample.get("psi_full10")

    if ram_total is None:
        return _unavailable(
            CATEGORY_MEMORY,
            "Memory information",
            "System memory was not exposed (/proc/meminfo was not readable).",
        )

    used_mb = (ram_total - (ram_avail or 0)) / 1024
    total_mb = ram_total / 1024
    available_mb = (ram_avail or 0) / 1024

    explanation = (
        f"RAM: {used_mb:.0f} MB used of {total_mb:.0f} MB "
        f"({available_mb:.0f} MB available)."
    )

    verdict = PASS
    if ram_used_pct is not None:
        if ram_used_pct >= 95:
            verdict = FAIL
        elif ram_used_pct >= 85:
            verdict = WARN

    if psi_some is not None:
        explanation += f" Memory pressure (PSI some avg10): {psi_some:.2f}."
        if psi_some >= 5.0:
            verdict = FAIL
        elif psi_some >= 1.0:
            verdict = WARN if verdict == PASS else verdict
    else:
        explanation += " Memory pressure (PSI) was not exposed."

    if psi_full is not None:
        explanation += f" PSI full avg10: {psi_full}."

    return Check(
        category=CATEGORY_MEMORY,
        name="Memory information",
        verdict=verdict,
        text=f"{ram_used_pct:.0f}% used" if ram_used_pct is not None
        else f"{used_mb:.0f} MB used",
        explanation=explanation,
        detail=f"{used_mb:.0f} / {total_mb:.0f} MB · {available_mb:.0f} MB free",
    )


def system_check_from_parser(parsed_static: dict, info: DevInfo) -> Check:
    props = info.props or {}
    nproc = parsed_static.get("nproc") or ""
    gpu = parsed_static.get("gpu") or ""
    cpuinfo = parsed_static.get("cpuinfo") or []
    vm = parsed_static.get("vm") or []

    if not props:
        return _unavailable(
            CATEGORY_SYSTEM,
            "Android system information",
            "Device system properties were not available, "
            "so the Android system summary could not be built.",
        )

    release = props.get("ro.build.version.release") or ""
    sdk = props.get("ro.build.version.sdk") or ""
    build_id = props.get("ro.build.display.id") or ""
    model = props.get("ro.product.model") or ""
    device = props.get("ro.product.device") or ""
    cpu_abi = props.get("ro.product.cpu.abi") or ""
    manufacturer = ""
    if model and model.lower().startswith("redmi"):
        manufacturer = "Xiaomi"
    elif model:
        manufacturer = "Unknown"

    cpu_line = "; ".join(cpuinfo) if cpuinfo else "CPU details not exposed"
    vm_line = "; ".join(vm) if vm else "vm details not exposed"
    gpu_line = gpu or "GPU details not exposed"

    summary = (
        f"Device {model or device or '?'} · Android {release} "
        f"(API {sdk}) · build {build_id} · "
        f"{nproc or '?'} logical cores · {gpu_line}"
    )

    explanation = (
        f"Manufacturer: {manufacturer}.\n"
        f"Model: {model or device or 'n/a'}.\n"
        f"Device: {device or 'n/a'}.\n"
        f"Build: {build_id or 'n/a'}.\n"
        f"Android: {release or '?'} (API {sdk or '?'}).\n"
        f"Cores: {nproc or '?'} logical cores.\n"
        f"GPU: {gpu_line}.\n"
        f"CPU: {cpu_line}.\n"
        f"VM: {vm_line}.\n"
        f"ABI: {cpu_abi or 'n/a'}."
    )

    return Check(
        category=CATEGORY_SYSTEM,
        name="Android system information",
        verdict=PASS,
        text=summary,
        explanation=explanation,
        detail=summary,
    )


# ---------------------------------------------------------------------------
# Diagnostic bundling
# ---------------------------------------------------------------------------
@dataclass
class DiagnosticRun:
    """A persisted diagnostic run: one completed set of checks plus metadata."""
    run_time: float
    serial: str | None
    transport: str | None
    model: str | None
    device: str | None
    release: str | None
    sdk: str | None
    build_id: str | None
    verdict: str
    summary_text: str
    summary_detail: str
    summary_explanation: str
    checks: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "run_time": self.run_time,
            "serial": self.serial,
            "transport": self.transport,
            "model": self.model,
            "device": self.device,
            "release": self.release,
            "sdk": self.sdk,
            "build_id": self.build_id,
            "verdict": self.verdict,
            "summary_text": self.summary_text,
            "summary_detail": self.summary_detail,
            "summary_explanation": self.summary_explanation,
            "checks": self.checks,
        }

    @classmethod
    def from_dict(cls, d: dict) -> DiagnosticRun:
        return cls(
            run_time=d.get("run_time", 0),
            serial=d.get("serial"),
            transport=d.get("transport"),
            model=d.get("model"),
            device=d.get("device"),
            release=d.get("release"),
            sdk=d.get("sdk"),
            build_id=d.get("build_id"),
            verdict=d.get("verdict", UNAVAILABLE),
            summary_text=d.get("summary_text", ""),
            summary_detail=d.get("summary_detail", ""),
            summary_explanation=d.get("summary_explanation", ""),
            checks=d.get("checks", []),
        )


@dataclass
class Diagnostics:
    checks: list[Check]
    summary: str
    summary_verdict: str
    summary_text: str
    summary_detail: str
    summary_explanation: str
    run_time: float
    serial: str | None = None
    transport: str | None = None
    model: str | None = None
    device: str | None = None
    release: str | None = None
    sdk: str | None = None
    build_id: str | None = None

    def to_run(self) -> DiagnosticRun:
        """Convert a live Diagnostics result into a persistent DiagnosticRun."""
        return DiagnosticRun(
            run_time=self.run_time,
            serial=self.serial,
            transport=self.transport,
            model=self.model,
            device=self.device,
            release=self.release,
            sdk=self.sdk,
            build_id=self.build_id,
            verdict=self.summary_verdict,
            summary_text=self.summary_text,
            summary_detail=self.summary_detail,
            summary_explanation=self.summary_explanation,
            checks=[{"category": c.category, "name": c.name, "verdict": c.verdict,
                     "text": c.text, "explanation": c.explanation, "detail": c.detail}
                    for c in self.checks],
        )


def summarize(checks: list[Check]) -> tuple[str, str, str, str]:
    """Return (verdict, text, detail, explanation) for a set of checks."""
    if not checks:
        return UNAVAILABLE, "No checks", "no checks", "no checks"

    counts: dict[str, int] = {PASS: 0, WARN: 0, FAIL: 0, UNAVAILABLE: 0}
    for c in checks:
        counts[c.verdict] += 1

    if counts[FAIL]:
        verdict = FAIL
        text = f"{counts[FAIL]} failure" + (
            "s" if counts[FAIL] > 1 else "")
        detail = f"{counts[FAIL]} failure" + (
            "s" if counts[FAIL] > 1 else "")
        if counts[WARN]:
            detail += f", {counts[WARN]} warning" + (
                "s" if counts[WARN] > 1 else "")
        if counts[UNAVAILABLE]:
            detail += f", {counts[UNAVAILABLE]} unavailable"
        explanation = "One or more checks failed."
    elif counts[WARN]:
        verdict = WARN
        text = f"{counts[WARN]} warning" + (
            "s" if counts[WARN] > 1 else "")
        detail = f"{counts[WARN]} warning" + (
            "s" if counts[WARN] > 1 else "")
        if counts[UNAVAILABLE]:
            detail += f", {counts[UNAVAILABLE]} unavailable"
        explanation = "All run checks passed, with some warnings."
    elif counts[PASS]:
        verdict = PASS
        text = f"{counts[PASS]} passing"
        detail = f"{counts[PASS]} passing"
        if counts[UNAVAILABLE]:
            detail += f", {counts[UNAVAILABLE]} unavailable"
        explanation = "All run checks passed."
    else:
        verdict = UNAVAILABLE
        text = f"{counts[UNAVAILABLE]} unavailable"
        detail = f"{counts[UNAVAILABLE]} unavailable"
        explanation = "All checks were unavailable."

    if counts[UNAVAILABLE] and verdict == PASS and not counts[WARN] and not counts[FAIL]:
        pass

    return verdict, text, detail, explanation


# ---------------------------------------------------------------------------
# HTML report generation for diagnostics
# ---------------------------------------------------------------------------
def diagnostics_html(dr: DiagnosticRun, include_device: bool = True) -> str:
    """Build an HTML diagnostic report from a DiagnosticRun.

    Reuses the same visual language as Engine.report_html so reports are
    consistent across the app.
    """
    esc = lambda x: html.escape(str(x))
    ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(dr.run_time))

    verdict_color = {
        PASS: "#3BD68B",
        WARN: "#F2B44B",
        FAIL: "#F26D6D",
        UNAVAILABLE: "#8A93A6",
    }.get(dr.verdict, "#8A93A6")

    verdict_label = {
        PASS: "Pass",
        WARN: "Warning",
        FAIL: "Failure",
        UNAVAILABLE: "Unavailable",
    }.get(dr.verdict, "Unavailable")

    checks_rows = ""
    for c in dr.checks:
        vc = {
            PASS: "#3BD68B",
            WARN: "#F2B44B",
            FAIL: "#F26D6D",
            UNAVAILABLE: "#8A93A6",
        }.get(c["verdict"], "#8A93A6")
        checks_rows += (
            f"<tr>"
            f"<td>{esc(c['category'])}</td>"
            f"<td>{esc(c['name'])}</td>"
            f"<td style='color:{vc};font-weight:600'>{esc(c['text'] or '—')}</td>"
            f"<td>{esc(c['explanation'] or '')}</td>"
            f"<td>{esc(c['detail'] or '')}</td>"
            f"</tr>"
        )

    device_block = ""
    if include_device and (dr.model or dr.device or dr.release or dr.build_id):
        device_block = (
            "<h2>Device information</h2>"
            f"<table>"
            f"<tr><th>Property</th><th>Value</th></tr>"
            f"<tr><td>Model</td><td>{esc(dr.model or 'n/a')}</td></tr>"
            f"<tr><td>Device</td><td>{esc(dr.device or 'n/a')}</td></tr>"
            f"<tr><td>Android version</td><td>{esc(dr.release or 'n/a')}</td></tr>"
            f"<tr><td>API level</td><td>{esc(dr.sdk or 'n/a')}</td></tr>"
            f"<tr><td>Build number</td><td>{esc(dr.build_id or 'n/a')}</td></tr>"
            f"<tr><td>Serial</td><td>{esc(dr.serial or 'n/a')}</td></tr>"
            f"<tr><td>Transport</td><td>{esc(dr.transport or 'n/a')}</td></tr>"
            f"</table>"
        )

    parts = [
        "<html><head><meta charset='utf-8'>"
        "<style>"
        "body{font-family:Segoe UI,sans-serif;background:#12141a;color:#e6e8ee;padding:24px}"
        "td,th{border:1px solid #2b3040;padding:6px 10px}"
        "table{border-collapse:collapse;margin:12px 0}"
        "h2{color:#6ea8ff}"
        "h1{color:#e6e8ee}"
        "p{color:#8A93A6}"
        "</style></head><body>"
        "<h1>Universal Android Control Centre - Diagnostics report</h1>"
        f"<p>{ts} | Verdict: <span style='color:{verdict_color};font-weight:600'>{verdict_label}</span></p>"
        f"<p>Overall: {esc(dr.summary_detail)}</p>"
        f"<p>{esc(dr.summary_explanation)}</p>",
    ]
    if include_device and (dr.model or dr.device or dr.release or dr.build_id):
        parts.append(
            "<h2>Device information</h2>"
            "<table>"
            "<tr><th>Property</th><th>Value</th></tr>"
            f"<tr><td>Model</td><td>{esc(dr.model or 'n/a')}</td></tr>"
            f"<tr><td>Device</td><td>{esc(dr.device or 'n/a')}</td></tr>"
            f"<tr><td>Android version</td><td>{esc(dr.release or 'n/a')}</td></tr>"
            f"<tr><td>API level</td><td>{esc(dr.sdk or 'n/a')}</td></tr>"
            f"<tr><td>Build number</td><td>{esc(dr.build_id or 'n/a')}</td></tr>"
            f"<tr><td>Serial</td><td>{esc(dr.serial or 'n/a')}</td></tr>"
            f"<tr><td>Transport</td><td>{esc(dr.transport or 'n/a')}</td></tr>"
            "</table>"
        )
    parts.append("<h2>Check results</h2>")
    parts.append("<table>")
    parts.append("<tr><th>Category</th><th>Check</th><th>Result</th><th>Explanation</th><th>Detail</th></tr>")
    parts.append(checks_rows)
    parts.append("</table>")
    parts.append(
        "<p>Diagnostics are read-only. Unavailable readings are not failures; "
        "they mean the device did not expose that information to the shell user.</p>"
    )
    parts.append("</body></html>")
    doc = "".join(parts)
    return doc


def build_diagnostics(connected: bool, serial: str | None, transport: str | None,
                      message: str | None, sample: dict, parsed_static: dict,
                      info: DevInfo) -> Diagnostics:
    checks: list[Check] = []

    checks.append(connection_check(connected, serial, transport, message))
    checks.append(identity_check(info))
    checks.append(_battery_check_from_sample(sample))
    checks.append(storage_check_from_sample(sample))
    checks.append(memory_check_from_sample(sample))
    checks.append(system_check_from_parser(parsed_static, info))

    verdict, text, detail, explanation = summarize(checks)
    props = info.props if info else {}
    return Diagnostics(
        checks=checks,
        summary="",
        summary_verdict=verdict,
        summary_text=text,
        summary_detail=detail,
        summary_explanation=explanation,
        run_time=time.time(),
        serial=serial,
        transport=transport,
        model=props.get("ro.product.model") or None,
        device=props.get("ro.product.device") or None,
        release=props.get("ro.build.version.release") or None,
        sdk=props.get("ro.build.version.sdk") or None,
        build_id=props.get("ro.build.display.id") or None,
    )