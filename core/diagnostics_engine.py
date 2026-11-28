"""Evidence-based diagnostic analysis.

The analyzer never talks to the phone. It receives what was already collected -- system
properties, one live metrics sample, capability probe results and optionally an app listing --
and turns them into :class:`DiagnosticFinding` objects with severity, confidence, evidence,
impact and recommendations.

Rules that keep the output honest:
  * a metric that Android does not expose is reported as UNAVAILABLE / informational,
    never as a fault and never with a invented number;
  * every finding names the probe and the raw evidence it came from;
  * an inferred statement is marked INFERRED with LOW confidence, not VERIFIED.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

from .diagnostics import (
    ConfidenceLevel as Conf,
    DiagnosticEvidence,
    DiagnosticFinding,
    DiagnosticRecommendation,
    DiagnosticResult,
    DeviceCapability,
    FindingCategory as Cat,
    FindingSeverity as Sev,
    FindingStatus as Status,
    HealthAssessment,
    RecommendationType as Rec,
)
from .probes import FAILED, RESTRICTED, UNAVAILABLE
from .tweaks import TWEAKS, TWEAK_BY_ID, tweak_safety, UNSUPPORTED

# Thresholds (deliberately conservative and documented, so they can be reviewed).
LOW_BATTERY_PCT = 15
CRITICAL_BATTERY_PCT = 5
HOT_BATTERY_C = 40.0
VERY_HOT_BATTERY_C = 45.0
HIGH_RAM_PCT = 85.0
CRITICAL_RAM_PCT = 93.0
MEMORY_PRESSURE_SOME10 = 10.0      # PSI "some" stall percentage over 10 s
MEMORY_PRESSURE_FULL10 = 5.0
LOW_STORAGE_FREE_BYTES = 2 * 1024 ** 3
CRITICAL_STORAGE_FREE_BYTES = 512 * 1024 ** 2
HOT_ZONE_C = 45.0
VERY_HOT_ZONE_C = 55.0
HIGH_CPU_PCT = 90.0
WEAK_WIFI_RSSI = -75

_SEV_ORDER = {Sev.CRITICAL: 0, Sev.HIGH: 1, Sev.MEDIUM: 2, Sev.LOW: 3, Sev.INFORMATIONAL: 4}


@dataclass
class DeviceSnapshot:
    """Everything the analyzer is allowed to use. Nothing here is read from the device again."""

    info: Any = None                      # core.device.DeviceInfo
    live: dict = field(default_factory=dict)          # core.parsers.parse_live output
    probes: dict = field(default_factory=dict)        # name -> core.probes.Probe
    caps: Sequence[Any] = field(default_factory=tuple)  # adapter Capability objects
    apps: Sequence[Any] = field(default_factory=tuple)  # core.apps.InstalledApp objects
    net: dict = field(default_factory=dict)           # core.parsers.parse_wifi / parse_ping output
    settings: dict = field(default_factory=dict)      # engine.read_all() snapshot
    adapter: Any = None                   # resolved manufacturer adapter (optional)
    parsed: dict = field(default_factory=dict)        # full parse_static() result (optional)


# ---------------------------------------------------------------------------
# Construction helpers
# ---------------------------------------------------------------------------

def make_finding(*, category: Cat, severity: Sev, status: Status, confidence: Conf,
                 condition: str, explanation: str, probe_id: str = "",
                 raw_reference: str = "", causes: Iterable[str] = (),
                 actions: Iterable[str] = (), impact: str = "",
                 reversible: bool | None = None, limitation: str = "",
                 info: Any = None) -> DiagnosticFinding:
    """Build a finding with its evidence, keeping every explanation attached."""
    return DiagnosticFinding(
        id=str(uuid.uuid4()),
        category=category,
        severity=severity,
        status=status,
        confidence=confidence,
        device_serial=getattr(info, "serial", "") or "",
        probe_identifier=probe_id,
        detected_condition=condition,
        explanation=explanation,
        impact=impact,
        reversible=reversible,
        limitation=limitation,
        restricted_verification=status in (Status.RESTRICTED, Status.UNAVAILABLE,
                                           Status.UNSUPPORTED, Status.FAILED),
        evidence=DiagnosticEvidence(
            probe_id=probe_id or "static",
            raw_reference=raw_reference,
            human_explanation=explanation,
            possible_causes=tuple(causes),
        ),
        possible_causes=tuple(causes),
        recommended_actions=tuple(actions),
    )


def _probe_detail(probes: dict, name: str) -> str:
    p = probes.get(name)
    if p is None:
        return "probe not run"
    return f"{p.name}: {p.status}" + (f" - {p.detail}" if getattr(p, "detail", "") else "")


def _fmt(value: Any, unit: str = "") -> str:
    if value is None:
        return "not readable"
    if isinstance(value, float):
        return f"{value:.1f}{unit}"
    return f"{value}{unit}"


def _gb(nbytes: float | None) -> str:
    if not nbytes:
        return "not readable"
    return f"{nbytes / 1024 ** 3:.1f} GB"


# ---------------------------------------------------------------------------
# Category analyzers
# ---------------------------------------------------------------------------

def battery_findings(snap: DeviceSnapshot) -> list[DiagnosticFinding]:
    live, probes, info = snap.live, snap.probes, snap.info
    out: list[DiagnosticFinding] = []
    level, temp = live.get("batt_level"), live.get("batt_temp")
    status = live.get("batt_status") or "Unknown"
    dump = probes.get("battery_dump")

    if level is None:
        out.append(make_finding(
            category=Cat.BA, severity=Sev.INFORMATIONAL, status=Status.UNAVAILABLE,
            confidence=Conf.UNKNOWN, condition="Battery level could not be read",
            explanation="dumpsys battery did not return a level field, so no battery statement can be made.",
            probe_id="battery_dump", raw_reference=_probe_detail(probes, "battery_dump"),
            limitation="Android does not guarantee the battery service output for the shell user, "
                       "and some vendor builds replace it.",
            impact="Battery health and charge level stay unknown for this session.",
            info=info))
        return out

    raw = f"dumpsys battery: level={level} status={status} temperature={temp}"
    causes: tuple[str, ...] = ()
    actions: tuple[str, ...] = ()
    if level <= CRITICAL_BATTERY_PCT:
        sev, expl = Sev.HIGH, f"Battery is at {level}%, which is at the shutdown threshold."
        impact = "The device can power off during a long operation (a write or backup in progress)."
        actions = ("Charge the device before running changes or diagnostics.",)
    elif level <= LOW_BATTERY_PCT:
        sev, expl = Sev.MEDIUM, f"Battery is at {level}%, below the {LOW_BATTERY_PCT}% comfort threshold."
        impact = "Long ADB operations can be interrupted by a power-off."
        actions = ("Charge the device when convenient.",)
    else:
        sev, expl = Sev.INFORMATIONAL, f"Battery level is {level}% ({status})."
        impact = "Within the normal operating range."
    out.append(make_finding(
        category=Cat.BA, severity=sev, status=Status.VERIFIED, confidence=Conf.HIGH,
        condition=f"Battery level {level}%", explanation=expl, probe_id="battery_dump",
        raw_reference=raw, causes=causes, actions=actions, impact=impact, info=info))

    if temp is not None:
        if temp >= VERY_HOT_BATTERY_C:
            sev, expl = Sev.HIGH, (f"Battery temperature is {temp:.1f} °C, above the "
                                   f"{VERY_HOT_BATTERY_C:.0f} °C warning level.")
            impact = "Charging is throttled and long high-load sessions accelerate battery wear."
            actions = ("Stop heavy load and charging for a few minutes and re-check.",)
        elif temp >= HOT_BATTERY_C:
            sev, expl = Sev.MEDIUM, (f"Battery temperature is {temp:.1f} °C, above the "
                                     f"{HOT_BATTERY_C:.0f} °C comfort level.")
            impact = "Sustained heat reduces charge speed and battery lifespan."
            actions = ("Avoid charging while gaming or running benchmarks.",
                       "Check which app is using the CPU in the Diagnostics view.")
        else:
            sev, expl = Sev.INFORMATIONAL, f"Battery temperature is {temp:.1f} °C (normal)."
            impact = "Within the normal range."
        out.append(make_finding(
            category=Cat.BA, severity=sev, status=Status.VERIFIED, confidence=Conf.HIGH,
            condition=f"Battery temperature {temp:.1f} °C", explanation=expl,
            probe_id="battery_dump", raw_reference=raw, actions=actions, impact=impact,
            causes=("Sustained CPU/GPU load", "Charging while under load", "Warm environment"),
            info=info))

    if live.get("cur_ma") is not None:
        out.append(make_finding(
            category=Cat.BA, severity=Sev.INFORMATIONAL, status=Status.VERIFIED,
            confidence=Conf.HIGH, condition=f"Battery current {live['cur_ma']:.0f} mA",
            explanation="current_now is reported by the battery driver and is instantaneous; "
                        "a single sample is not a drain measurement.",
            probe_id="batt_current", raw_reference=f"current_now={live.get('cur_ma')} mA",
            impact="Reference value only.", info=info))
    elif any("batt_current" == k for k in probes):
        out.append(make_finding(
            category=Cat.BA, severity=Sev.INFORMATIONAL, status=Status.UNAVAILABLE,
            confidence=Conf.UNKNOWN, condition="Battery current is not exposed",
            explanation="The battery driver does not publish current_now to the shell user.",
            probe_id="batt_current", raw_reference=_probe_detail(probes, "batt_current"),
            limitation="Power draw cannot be measured on this device; no drain estimate is shown.",
            impact="No instantaneous current reading; battery percentage remains available.",
            info=info))
    return out


def memory_findings(snap: DeviceSnapshot) -> list[DiagnosticFinding]:
    live, probes, info = snap.live, snap.probes, snap.info
    out: list[DiagnosticFinding] = []
    used = live.get("ram_used_pct")
    total_kb, avail_kb = live.get("ram_total"), live.get("ram_avail")
    if used is None:
        out.append(make_finding(
            category=Cat.ME, severity=Sev.INFORMATIONAL, status=Status.UNAVAILABLE,
            confidence=Conf.UNKNOWN, condition="RAM usage could not be read",
            explanation="/proc/meminfo did not return MemTotal/MemAvailable.",
            probe_id="meminfo", raw_reference=_probe_detail(probes, "meminfo"),
            limitation="Memory analysis is unavailable on this device/build.",
            info=info))
        return out

    raw = f"/proc/meminfo: MemTotal={total_kb} kB MemAvailable={avail_kb} kB -> {used:.1f}% used"
    if used >= CRITICAL_RAM_PCT:
        sev, expl = Sev.HIGH, f"{used:.1f}% of RAM is in use with only {_gb((avail_kb or 0) * 1024)} available."
        impact = "app switches trigger reloads and low-memory kills."
        actions: tuple[str, ...] = ("Close apps you are not using.",
                                    "Enable App Standby / Adaptive Battery so unused apps stop holding memory.")
    elif used >= HIGH_RAM_PCT:
        sev, expl = Sev.MEDIUM, f"{used:.1f}% of RAM is in use ({_gb((avail_kb or 0) * 1024)} available)."
        impact = "Multi-tasking may evict background apps sooner than expected."
        actions = ("Review background apps in the Apps view.",)
    else:
        sev, expl = Sev.INFORMATIONAL, f"{used:.1f}% of RAM is in use ({_gb((avail_kb or 0) * 1024)} available)."
        impact = "Normal memory headroom."
        actions = ()
    out.append(make_finding(
        category=Cat.ME, severity=sev, status=Status.VERIFIED, confidence=Conf.HIGH,
        condition=f"RAM {used:.1f}% used", explanation=expl, probe_id="meminfo",
        raw_reference=raw, actions=actions, impact=impact, info=info))

    psi_some, psi_full = live.get("psi_some10"), live.get("psi_full10")
    if psi_some is not None:
        if psi_some >= MEMORY_PRESSURE_SOME10 or (psi_full or 0) >= MEMORY_PRESSURE_FULL10:
            sev = Sev.HIGH if psi_some >= MEMORY_PRESSURE_SOME10 * 2 else Sev.MEDIUM
            expl = (f"Memory pressure (PSI some avg10) is {psi_some:.1f}%, so tasks are stalling "
                    "waiting for reclaimable memory.")
            impact = "Visible stutter and longer app launches while pressure stays high."
            actions = ("Reduce concurrent background apps.", "Reboot if pressure stays high after closing apps.")
        else:
            sev = Sev.INFORMATIONAL
            expl = f"Memory pressure (PSI some avg10) is {psi_some:.1f}% - no reclaim stalls."
            impact = "No memory pressure problem detected."
            actions = ()
        out.append(make_finding(
            category=Cat.ME, severity=sev, status=Status.VERIFIED, confidence=Conf.HIGH,
            condition=f"Memory pressure {psi_some:.1f}%", explanation=expl, probe_id="psi",
            raw_reference=f"/proc/pressure/memory: some avg10={psi_some} full avg10={psi_full}",
            actions=actions, impact=impact, info=info))

    swap_total, swap_free = live.get("swap_total") or 0, live.get("swap_free") or 0
    if swap_total:
        swap_used_pct = 100.0 * (swap_total - swap_free) / swap_total
        out.append(make_finding(
            category=Cat.ME,
            severity=Sev.LOW if swap_used_pct >= 80 else Sev.INFORMATIONAL,
            status=Status.VERIFIED, confidence=Conf.HIGH,
            condition=f"zRAM/swap {swap_used_pct:.0f}% used",
            explanation=(f"{swap_total - swap_free} kB of {swap_total} kB compressed swap is in use. "
                         "High swap use on a low-RAM phone means apps are being compressed instead of kept in RAM."),
            probe_id="swaps", raw_reference=f"/proc/swaps: total={swap_total} free={swap_free}",
            impact=("Slight latency when switching to compressed apps." if swap_used_pct >= 80
                    else "Normal compression behaviour."),
            info=info))

    if getattr(snap.info, "is_low_ram", False):
        out.append(make_finding(
            category=Cat.ME, severity=Sev.INFORMATIONAL, status=Status.REPORTED,
            confidence=Conf.HIGH, condition="Android Go memory profile (ro.config.low_ram=true)",
            explanation="The phone is built for the Android Go memory profile, so the system keeps "
                        "fewer apps in RAM by design.",
            probe_id="props", raw_reference="ro.config.low_ram=true",
            impact="Aggressive background reclamation is expected behaviour, not a fault.",
            info=info))
    return out


def storage_findings(snap: DeviceSnapshot) -> list[DiagnosticFinding]:
    live, probes, info = snap.live, snap.probes, snap.info
    out: list[DiagnosticFinding] = []
    disk = live.get("disk")
    total_storage = getattr(info, "total_storage_bytes", 0) or 0
    if not disk:
        out.append(make_finding(
            category=Cat.STORAGE, severity=Sev.INFORMATIONAL, status=Status.UNAVAILABLE,
            confidence=Conf.UNKNOWN, condition="Storage usage could not be read",
            explanation="df -k /data returned no parsable row, so free space is unknown.",
            probe_id="df", raw_reference="df -k /data: no parsable output",
            limitation="Free storage cannot be reported for this device.",
            info=info))
        return out

    total_kb, used_kb, avail_kb = disk[0], disk[1], disk[2]
    free_bytes = avail_kb * 1024
    used_pct = 100.0 * used_kb / total_kb if total_kb else 0.0
    raw = f"df -k /data: total={total_kb} kB used={used_kb} kB available={avail_kb} kB ({used_pct:.0f}% used)"
    if free_bytes <= CRITICAL_STORAGE_FREE_BYTES:
        sev, expl = Sev.CRITICAL, f"Only {_gb(free_bytes)} free - Android needs headroom to update apps and cache."
        impact = "App updates, camera capture and OTA installs can fail."
        actions = ("Delete large files/apps now; check the Apps view for large user apps.",)
    elif free_bytes <= LOW_STORAGE_FREE_BYTES:
        sev, expl = Sev.MEDIUM, f"{_gb(free_bytes)} free ({used_pct:.0f}% used)."
        impact = "Low free space slows flash writes and can block app updates."
        actions = ("Free at least a few GB; check large apps in the Apps view.",)
    else:
        sev, expl = Sev.INFORMATIONAL, f"{_gb(free_bytes)} free of {_gb(total_kb * 1024)} ({used_pct:.0f}% used)."
        impact = "Healthy free space."
        actions = ()
    out.append(make_finding(
        category=Cat.STORAGE, severity=sev, status=Status.VERIFIED, confidence=Conf.HIGH,
        condition=f"{_gb(free_bytes)} free storage", explanation=expl, probe_id="df",
        raw_reference=raw, actions=actions, impact=impact,
        reversible=(sev != Sev.INFORMATIONAL) or None, info=info))
    if total_storage and abs(total_storage - total_kb * 1024) > total_kb * 1024 * 0.15:
        out.append(make_finding(
            category=Cat.STORAGE, severity=Sev.INFORMATIONAL, status=Status.REPORTED,
            confidence=Conf.MEDIUM, condition="Data partition is smaller than the advertised capacity",
            explanation=("df reports the /data partition; the vendor figure is raw flash. The difference is "
                         "normal (system partition, filesystem overhead, reserve blocks)."),
            probe_id="df", raw_reference=f"df total={total_kb} kB vs vendor {total_storage} bytes",
            impact="No action needed.", info=info))
    return out


def cpu_findings(snap: DeviceSnapshot) -> list[DiagnosticFinding]:
    live, probes, info = snap.live, snap.probes, snap.info
    out: list[DiagnosticFinding] = []
    policies = live.get("policies") or []
    cpu_pct = live.get("cpu_pct")
    cores = live.get("cores") or []
    online = sum(1 for c in cores if c[2])

    if policies:
        desc = "; ".join(
            f"{p['name']}: {int(p['cur']) // 1000 if p.get('cur') else '?'} MHz of "
            f"{int(p['hw_max']) // 1000 if p.get('hw_max') else '?'} MHz, governor {p.get('gov') or 'unknown'}"
            for p in policies)
        out.append(make_finding(
            category=Cat.CPU, severity=Sev.INFORMATIONAL, status=Status.VERIFIED,
            confidence=Conf.HIGH, condition=f"{len(policies)} CPU frequency cluster(s) readable",
            explanation=f"Current scaling frequencies: {desc}.",
            probe_id="cpufreq", raw_reference=desc, impact="Live frequency reference.",
            info=info))
    else:
        cpufreq_probe = probes.get("cpufreq")
        out.append(make_finding(
            category=Cat.CPU, severity=Sev.INFORMATIONAL,
            status=Status.RESTRICTED if cpufreq_probe is not None and cpufreq_probe.status == RESTRICTED
                   else Status.UNAVAILABLE,
            confidence=Conf.UNKNOWN, condition="CPU frequency is not readable",
            explanation="scaling_cur_freq is not exposed to the shell user on this build.",
            probe_id="cpufreq", raw_reference=_probe_detail(probes, "cpufreq"),
            limitation="Android 12+ commonly restricts cpufreq sysfs for the shell user. "
                       "This is a platform restriction, not a device fault.",
            impact="Frequency charts stay empty; load, cores and temperature are still measured.",
            info=info))

    if cpu_pct is not None:
        if cpu_pct >= HIGH_CPU_PCT:
            sev, expl = Sev.MEDIUM, (f"CPU load is {cpu_pct:.0f}% in this sample. A single sample is not "
                                     "sustained load, so this is flagged for observation only.")
            conf = Conf.LOW
        elif cpu_pct >= 60:
            sev, expl = Sev.LOW, f"CPU load is {cpu_pct:.0f}% in this sample."
            conf = Conf.LOW
        else:
            sev, expl = Sev.INFORMATIONAL, f"CPU load is {cpu_pct:.0f}% in this sample."
            conf = Conf.MEDIUM
        out.append(make_finding(
            category=Cat.CPU, severity=sev, status=Status.VERIFIED, confidence=conf,
            condition=f"CPU load {cpu_pct:.0f}%", explanation=expl, probe_id="proc_stat",
            raw_reference="/proc/stat delta between two samples",
            impact=("High load raises power use and heat." if sev != Sev.INFORMATIONAL
                    else "Load is in the normal range."),
            limitation="Load is computed from /proc/stat deltas and needs a second sample to be exact.",
            info=info))

    if cores and online:
        out.append(make_finding(
            category=Cat.CPU, severity=Sev.INFORMATIONAL, status=Status.VERIFIED,
            confidence=Conf.HIGH, condition=f"{online} of {len(cores)} CPU cores online",
            explanation=("Offline cores are parked by the scheduler to save power; that is normal, "
                         "not a defect."),
            probe_id="sysfs", raw_reference=f"/sys/devices/system/cpu/cpu*/online: {online}/{len(cores)} online",
            impact="No action needed.", info=info))
    return out


def gpu_findings(snap: DeviceSnapshot) -> list[DiagnosticFinding]:
    info = snap.info
    renderer = (getattr(info, "gpu_renderer", "") or "").strip()
    probe = snap.probes.get("gpu_string")
    exposed = bool(renderer) and "not exposed" not in renderer.lower()
    if exposed:
        return [make_finding(
            category=Cat.GPU, severity=Sev.INFORMATIONAL, status=Status.REPORTED,
            confidence=Conf.MEDIUM, condition=renderer,
            explanation="GPU renderer line taken from dumpsys SurfaceFlinger.",
            probe_id="gpu_string", raw_reference=renderer, impact="Hardware reference.",
            info=info)]
    return [make_finding(
        category=Cat.GPU, severity=Sev.INFORMATIONAL,
        status=(Status.RESTRICTED if probe is not None and probe.status == RESTRICTED
                else Status.UNAVAILABLE if probe is not None and not probe.ok else Status.NOT_PROBED),
        confidence=Conf.UNKNOWN, condition="GPU renderer is not exposed to the shell user",
        explanation=("Android 12+ stopped exposing the GLES/Vulkan banner of SurfaceFlinger to "
                     "unprivileged shells, so the GPU model cannot be read without root."),
        probe_id="gpu_string", raw_reference=_probe_detail(snap.probes, "gpu_string"),
        limitation="This is an Android restriction. The application does not guess the GPU model.",
        impact="GPU information stays unknown; no fabricated GPU data is shown.",
        info=info)]


def thermal_findings(snap: DeviceSnapshot) -> list[DiagnosticFinding]:
    live, probes, info = snap.live, snap.probes, snap.info
    out: list[DiagnosticFinding] = []
    status = live.get("thermal_status")
    names = {0: "None", 1: "Light", 2: "Moderate", 3: "Severe", 4: "Critical", 5: "Emergency", 6: "Shutdown"}
    if status is not None:
        if status >= 4:
            sev, impact = Sev.CRITICAL, "The system is throttling hard or preparing to shut down."
        elif status == 3:
            sev, impact = Sev.HIGH, "Sustained performance is reduced and charging may slow."
        elif status == 2:
            sev, impact = Sev.MEDIUM, "Performance starts to be limited."
        else:
            sev, impact = Sev.INFORMATIONAL, "No thermal throttling reported."
        out.append(make_finding(
            category=Cat.TH, severity=sev, status=Status.VERIFIED, confidence=Conf.HIGH,
            condition=f"Thermal status: {names.get(status, status)}",
            explanation=f"dumpsys thermalservice reports HAL thermal status {status} ({names.get(status, 'unknown')}).",
            probe_id="thermalservice", raw_reference=f"Thermal Status: {status}",
            impact=impact, actions=(("Let the device cool before heavy use.",) if sev != Sev.INFORMATIONAL else ()),
            info=info))

    zone_max = live.get("zone_max")
    zones = live.get("zones") or []
    if zone_max is not None:
        hottest = max(zones, key=lambda z: z[1]) if zones else None
        if zone_max >= VERY_HOT_ZONE_C:
            sev, expl = Sev.HIGH, f"Hottest thermal zone is {zone_max:.1f} °C."
        elif zone_max >= HOT_ZONE_C:
            sev, expl = Sev.MEDIUM, f"Hottest thermal zone is {zone_max:.1f} °C."
        else:
            sev, expl = Sev.INFORMATIONAL, f"Hottest thermal zone is {zone_max:.1f} °C."
        out.append(make_finding(
            category=Cat.TH, severity=sev, status=Status.VERIFIED, confidence=Conf.HIGH,
            condition=f"Thermal zones, maximum {zone_max:.1f} °C", explanation=expl,
            probe_id="thermal_zone",
            raw_reference="; ".join(f"{n}={t:.1f}" for n, t in zones[:8]),
            impact=("Sustained heat reduces performance and battery life."
                    if sev != Sev.INFORMATIONAL else "Temperatures are in the normal range."),
            limitation=("Zone names and count are vendor specific"
                        + (f"; hottest zone: {hottest[0]}" if hottest else "")),
            info=info))
    else:
        zone_probe = probes.get("thermal_zone")
        out.append(make_finding(
            category=Cat.TH, severity=Sev.INFORMATIONAL,
            status=Status.RESTRICTED if zone_probe is not None and zone_probe.status == RESTRICTED
                   else Status.UNAVAILABLE,
            confidence=Conf.UNKNOWN, condition="Thermal zone temperatures are not readable",
            explanation="No /sys/class/thermal/thermal_zone* value was readable by the shell user.",
            probe_id="thermal_zone", raw_reference=_probe_detail(probes, "thermal_zone"),
            limitation="Android can restrict thermal sysfs on newer builds.",
            impact="Thermal status from thermalservice is still used when available.",
            info=info))
    return out


def network_findings(snap: DeviceSnapshot) -> list[DiagnosticFinding]:
    net, info, probes = snap.net or {}, snap.info, snap.probes
    out: list[DiagnosticFinding] = []
    rssi = net.get("rssi")
    if rssi is not None:
        try:
            rssi_val = int(rssi)
        except (TypeError, ValueError):
            rssi_val = None
        if rssi_val is not None:
            sev = Sev.LOW if rssi_val <= WEAK_WIFI_RSSI else Sev.INFORMATIONAL
            out.append(make_finding(
                category=Cat.WI, severity=sev, status=Status.VERIFIED, confidence=Conf.HIGH,
                condition=f"Wi-Fi signal {rssi_val} dBm",
                explanation=(f"RSSI {rssi_val} dBm"
                             + (", a weak link that lowers throughput." if sev != Sev.INFORMATIONAL
                                else ", a healthy link.")),
                probe_id="wifi", raw_reference=f"dumpsys wifi mWifiInfo: RSSI={rssi_val}",
                impact=("Weak signal can look like slow internet." if sev != Sev.INFORMATIONAL
                        else "No Wi-Fi signal problem."),
                info=info))
    if net.get("speed") or net.get("freq"):
        out.append(make_finding(
            category=Cat.WI, severity=Sev.INFORMATIONAL, status=Status.REPORTED,
            confidence=Conf.MEDIUM,
            condition=f"Wi-Fi link {net.get('speed', '?')} Mbps on {net.get('freq', '?')} MHz",
            explanation="Link speed is the negotiated PHY rate, not measured internet throughput.",
            probe_id="wifi", raw_reference=str(net.get("raw", ""))[:200],
            impact="Reference value only.", info=info))

    ping = net.get("ping") or {}
    if ping.get("loss") is not None:
        loss, avg = ping.get("loss"), ping.get("avg")
        if loss > 0:
            sev = Sev.MEDIUM if loss >= 20 else Sev.LOW
            expl = f"{loss}% packet loss to the test host."
        elif avg is not None and avg > 150:
            sev, expl = Sev.LOW, f"Round-trip time averages {avg:.0f} ms."
        else:
            sev, expl = Sev.INFORMATIONAL, f"Ping loss 0%, average {avg or 0:.0f} ms."
        out.append(make_finding(
            category=Cat.NW, severity=sev, status=Status.VERIFIED, confidence=Conf.MEDIUM,
            condition="Network reachability" + (f" ({loss}% loss)" if ping.get("loss") else ""),
            explanation=expl, probe_id="ping",
            raw_reference=f"ping: loss={loss}% avg={avg}",
            impact=("Latency or packet loss affects online use."
                    if sev != Sev.INFORMATIONAL else "Network path is reachable."),
            limitation="Ping from the phone measures the phone's network, not your PC's.",
            info=info))
    elif "ping" in probes and not probes["ping"].ok:
        out.append(make_finding(
            category=Cat.NW, severity=Sev.INFORMATIONAL, status=Status.UNAVAILABLE,
            confidence=Conf.UNKNOWN, condition="Ping is not available to the shell user",
            explanation="The ping binary is not present or is blocked on this build.",
            probe_id="ping", raw_reference=_probe_detail(probes, "ping"),
            limitation="Reachability cannot be tested from the device.", info=info))

    dns = [d for d in (net.get("dns") or []) if d]
    if dns:
        out.append(make_finding(
            category=Cat.NW, severity=Sev.INFORMATIONAL, status=Status.REPORTED,
            confidence=Conf.MEDIUM, condition="DNS configuration: " + ", ".join(dns[:4]),
            explanation="Values reported by getprop / the settings provider.",
            probe_id="dns", raw_reference="; ".join(dns[:6]), impact="Reference value only.",
            info=info))
    return out


def bluetooth_findings(snap: DeviceSnapshot) -> list[DiagnosticFinding]:
    probe = snap.probes.get("bt_dump")
    if probe is None:
        status, expl = Status.NOT_PROBED, "The Bluetooth service has not been probed yet."
    elif probe.ok:
        status, expl = Status.VERIFIED, "dumpsys bluetooth_manager answered the shell user; the Bluetooth stack is reachable."
    elif probe.status == RESTRICTED:
        status, expl = Status.RESTRICTED, "dumpsys bluetooth_manager was denied to the shell user."
    else:
        status, expl = Status.UNAVAILABLE, "No Bluetooth service answered (adapter may be absent or powered off)."
    return [make_finding(
        category=Cat.BT, severity=Sev.INFORMATIONAL, status=status,
        confidence=Conf.MEDIUM if probe and probe.ok else Conf.UNKNOWN,
        condition="Bluetooth stack reachability", explanation=expl, probe_id="bt_dump",
        raw_reference=_probe_detail(snap.probes, "bt_dump"),
        limitation="Bluetooth codec/connection state can change between samples; no forged state is shown.",
        impact="No Bluetooth fault can be asserted from a single dumpsys call.", info=snap.info)]


def audio_findings(snap: DeviceSnapshot) -> list[DiagnosticFinding]:
    out: list[DiagnosticFinding] = []
    flinger, policy, vol = (snap.probes.get(k) for k in ("audio_flinger", "audio_policy", "media_volume"))
    reaches = [p for p in (flinger, policy) if p is not None and p.ok]
    blocked = [p for p in (flinger, policy) if p is not None and not p.ok]
    status = (Status.VERIFIED if reaches else
              Status.RESTRICTED if any(p.status == RESTRICTED for p in blocked) else
              Status.FAILED if any(p.status == FAILED for p in blocked) else
              Status.UNAVAILABLE if blocked else Status.NOT_PROBED)
    out.append(make_finding(
        category=Cat.AU, severity=Sev.INFORMATIONAL, status=status,
        confidence=Conf.MEDIUM if reaches else Conf.UNKNOWN,
        condition="Audio HAL reachability",
        explanation=("The audio policy / audio flinger services answered the shell user, so audio "
                     "configuration dumps are available." if reaches else
                     "Audio service dumps are not readable by the shell user on this build."),
        probe_id="audio_flinger",
        raw_reference="; ".join(_probe_detail(snap.probes, k) for k in ("audio_flinger", "audio_policy")),
        limitation="Audio quality (clipping, distortion) cannot be measured through ADB; only configuration is visible.",
        impact="Subjective audio quality cannot be diagnosed by this tool.",
        info=snap.info))
    if vol is not None:
        out.append(make_finding(
            category=Cat.AU, severity=Sev.INFORMATIONAL,
            status=Status.VERIFIED if vol.ok else Status.UNAVAILABLE,
            confidence=Conf.HIGH if vol.ok else Conf.UNKNOWN,
            condition="Media volume readable" if vol.ok else "Media volume is not readable",
            explanation="media volume --stream 3 --get reports the output stream volume." if vol.ok
                        else "The media shell command is missing on this build.",
            probe_id="media_volume", raw_reference=_probe_detail(snap.probes, "media_volume"),
            impact="Volume can be changed with the phone's buttons in either case.",
            info=snap.info))
    return out


def service_findings(snap: DeviceSnapshot) -> list[DiagnosticFinding]:
    """Aggregate blocked / failed shell probes into honest, non-fault findings.

    A restricted probe lowers diagnostic coverage. A failed probe is a tool error, not a
    device fault, so it is reported separately and never scored as a device problem.
    """
    blocked, failed = [], []
    for name, probe in sorted(snap.probes.items()):
        if probe.status in (RESTRICTED, UNAVAILABLE):
            blocked.append(name)
        elif probe.status == FAILED:
            failed.append(name)
    out: list[DiagnosticFinding] = []
    if blocked:
        out.append(make_finding(
            category=Cat.SERVICES, severity=Sev.INFORMATIONAL, status=Status.RESTRICTED,
            confidence=Conf.HIGH,
            condition=f"{len(blocked)} shell diagnostics restricted on this build",
            explanation=("These probes were denied or are absent for the unprivileged shell user: "
                         + ", ".join(blocked) + ". Android restricts them; the device is not faulty."),
            probe_id="probes", raw_reference="; ".join(f"{k}={snap.probes[k].status}" for k in blocked),
            limitation="Those metrics cannot be verified without root, which this app does not use.",
            impact="Affected readings show as 'not readable' instead of a guessed value.",
            info=snap.info))
    if failed:
        out.append(make_finding(
            category=Cat.SERVICES, severity=Sev.INFORMATIONAL, status=Status.FAILED,
            confidence=Conf.UNKNOWN,
            condition=f"{len(failed)} probe(s) failed to run",
            explanation=("The probe command itself did not complete: " + ", ".join(failed)
                         + ". The metric state is unknown, not healthy."),
            probe_id="probes", raw_reference="; ".join(f"{k}={snap.probes[k].status}" for k in failed),
            limitation="Re-run diagnostics; if it fails again the metric cannot be assessed here.",
            impact="Coverage is reduced for these checks.",
            info=snap.info))
    return out


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def cross_metric_findings(snap: DeviceSnapshot) -> list[DiagnosticFinding]:
    """Findings that only exist when two or more independent measurements agree.

    Each cross-check requires all of its inputs to be readable and to cross a threshold.
    A single noisy sample therefore cannot produce a warning, and no combination is invented.
    """
    live, info, out = snap.live, snap.info, []
    used, psi = live.get("ram_used_pct"), live.get("psi_some10")
    swap_total, swap_free = live.get("swap_total") or 0, live.get("swap_free") or 0
    swap_pct = (100.0 * (swap_total - swap_free) / swap_total) if swap_total else None

    if used is not None and used >= HIGH_RAM_PCT and (
            (psi or 0) >= MEMORY_PRESSURE_SOME10 or (swap_pct or 0) >= 80):
        sev = (Sev.HIGH if used >= CRITICAL_RAM_PCT or (psi or 0) >= 2 * MEMORY_PRESSURE_SOME10
               else Sev.MEDIUM)
        out.append(make_finding(
            category=Cat.ME, severity=sev, status=Status.VERIFIED, confidence=Conf.HIGH,
            condition="Memory pressure confirmed by RAM, PSI and swap",
            explanation=(f"{used:.1f}% of RAM is in use AND memory pressure is {_fmt(psi, '%')}"
                         + (f" with {swap_pct:.0f}% of compressed swap used." if swap_pct is not None
                            else ".") +
                         " Two independent signals agree, so this is a real bottleneck, not a single-sample artefact."),
            probe_id="cross:memory",
            raw_reference=(f"ram_used_pct={used:.1f}; psi_some10={psi}; swap_used_pct="
                           f"{swap_pct if swap_pct is None else round(swap_pct, 1)}"),
            causes=("Many background apps", "Low physical RAM for the current workload"),
            actions=("Close apps you are not using and re-check in Live Monitor.",),
            impact="App switches reload and background apps are killed.",
            reversible=True, info=info))

    temp, cpu_pct = live.get("batt_temp"), live.get("cpu_pct")
    charging = str(live.get("batt_status") or "").strip().lower() == "charging"
    if temp is not None and temp >= HOT_BATTERY_C and charging and (cpu_pct or 0) >= 60:
        sev = Sev.HIGH if temp >= VERY_HOT_BATTERY_C else Sev.MEDIUM
        out.append(make_finding(
            category=Cat.BA, severity=sev, status=Status.VERIFIED, confidence=Conf.MEDIUM,
            condition="Battery heats up while charging under CPU load",
            explanation=(f"Battery is {temp:.1f} °C while charging and CPU load is {cpu_pct:.0f}%. "
                         "The combination explains the heat better than either value alone."),
            probe_id="cross:battery-load",
            raw_reference=f"batt_temp={temp}; batt_status={live.get('batt_status')}; cpu_pct={cpu_pct}",
            causes=("Charging plus sustained CPU load", "Case or warm environment"),
            actions=("Stop heavy use while charging and re-check the temperature.",),
            impact="Charging slows and battery wear increases while hot.",
            reversible=True, info=info))

    zone = live.get("zone_max")
    if zone is not None and zone >= HOT_ZONE_C and (cpu_pct or 0) >= 60:
        out.append(make_finding(
            category=Cat.TH, severity=Sev.MEDIUM, status=Status.VERIFIED, confidence=Conf.MEDIUM,
            condition="Thermal zone heat tracks high CPU load",
            explanation=(f"Hottest thermal zone is {zone:.1f} °C while CPU load is {cpu_pct:.0f}%. "
                         "Sustained load is the plausible source; a single reading is not a benchmark."),
            probe_id="cross:cpu-thermal",
            raw_reference=f"zone_max={zone}; cpu_pct={cpu_pct}",
            causes=("Sustained app workload",), actions=("Identify the active app, then re-check after it stops.",),
            impact="Sustained clocks may be reduced by thermal throttling.", reversible=True, info=info))

    disk = live.get("disk")
    apps = list(snap.apps or [])
    if disk and disk[2] * 1024 <= LOW_STORAGE_FREE_BYTES and apps:
        user_apps = [a for a in apps if not getattr(a, "system", False)]
        out.append(make_finding(
            category=Cat.STORAGE, severity=Sev.MEDIUM, status=Status.VERIFIED, confidence=Conf.HIGH,
            condition=f"Low free space with {len(user_apps)} user apps installed",
            explanation=(f"Only {_gb(disk[2] * 1024)} is free while {len(user_apps)} user apps "
                         "are installed. The app list is the actionable part: it shows what can be removed."),
            probe_id="cross:storage-apps",
            raw_reference=f"df available={disk[2]} kB; pm list packages -3={len(user_apps)}",
            causes=("Large app cache/data", "Many installed user apps"),
            actions=("Review large user apps in App Manager and uninstall what you do not use.",),
            impact="App updates and camera capture can fail when storage is exhausted.", reversible=True, info=info))

    net = snap.net or {}
    rssi = _int_or_none(net.get("rssi"))
    loss = (net.get("ping") or {}).get("loss")
    if rssi is not None and rssi <= WEAK_WIFI_RSSI and loss:
        out.append(make_finding(
            category=Cat.WI, severity=Sev.MEDIUM, status=Status.VERIFIED, confidence=Conf.MEDIUM,
            condition="Weak Wi-Fi signal is consistent with packet loss",
            explanation=(f"RSSI is {rssi} dBm (weak) and the phone reports {loss}% packet loss. "
                         "The link quality is the likely cause; DNS or the remote host was not isolated."),
            probe_id="cross:wifi-loss",
            raw_reference=f"RSSI={rssi} dBm; ping loss={loss}%",
            causes=("Distance from the access point", "2.4 GHz congestion"),
            actions=("Move closer to the access point or compare with mobile data.",),
            impact="Throughput and latency suffer even with a fast internet plan.", reversible=True, info=info))
    return out


def app_findings(snap: DeviceSnapshot) -> list[DiagnosticFinding]:
    apps = list(snap.apps or [])
    if not apps:
        return []
    user = [a for a in apps if not getattr(a, "system", False)]
    system = [a for a in apps if getattr(a, "system", False)]
    disabled = [a for a in apps if not getattr(a, "enabled", True)]
    return [make_finding(
        category=Cat.APPS, severity=Sev.INFORMATIONAL, status=Status.VERIFIED,
        confidence=Conf.HIGH,
        condition=(f"{len(user)} user app{'s' if len(user) != 1 else ''}, "
                   f"{len(system)} system app{'s' if len(system) != 1 else ''}"),
        explanation=(f"pm list packages reports {len(user)} third-party packages and "
                     f"{len(system)} system packages; {len(disabled)} package(s) are disabled."),
        probe_id="pm", raw_reference=f"pm list packages -3: {len(user)}; -s: {len(system)}; disabled: {len(disabled)}",
        impact="Reference inventory. ADB cannot uninstall or disable system apps without root.",
        info=snap.info)]


def compatibility_findings(snap: DeviceSnapshot) -> list[DiagnosticFinding]:
    info = snap.info
    out: list[DiagnosticFinding] = []
    sdk = getattr(info, "sdk_version", 0) or 0
    if not sdk:
        out.append(make_finding(
            category=Cat.COMPAT, severity=Sev.INFORMATIONAL, status=Status.NOT_PROBED,
            confidence=Conf.UNKNOWN,
            condition="Android version was not reported",
            explanation="ro.build.version.sdk was empty, so compatibility cannot be decided.",
            probe_id="props", raw_reference="ro.build.version.sdk=<empty>",
            limitation="Run the diagnostics again after the device reports its properties.",
            impact="Compatibility stays unknown for this session.", info=info))
    elif sdk < 26:
        out.append(make_finding(
            category=Cat.COMPAT, severity=Sev.HIGH, status=Status.UNSUPPORTED,
            confidence=Conf.HIGH,
            condition=f"Android API {sdk} is below the supported minimum (26)",
            explanation="The settings/appops features this app relies on exist, but behaviour on "
                        "Android 7 and older is not supported or tested.",
            probe_id="props", raw_reference=f"ro.build.version.sdk={sdk}",
            impact="Some operations may fail; use read-only pages only.",
            limitation="The app was tested on Android 8+ only.", info=info))
    else:
        out.append(make_finding(
            category=Cat.COMPAT, severity=Sev.INFORMATIONAL, status=Status.REPORTED,
            confidence=Conf.HIGH,
            condition=f"Android API {sdk} is supported",
            explanation=f"The device reports Android {getattr(info, 'android_version', '?')} (API {sdk}).",
            probe_id="props", raw_reference=f"ro.build.version.sdk={sdk}",
            impact="All non-root features are available unless a probe says otherwise.",
            info=info))
    if getattr(info, "soc_published", ""):
        out.append(make_finding(
            category=Cat.COMPAT, severity=Sev.INFORMATIONAL, status=Status.REPORTED,
            confidence=Conf.HIGH,
            condition=f"Vendor-published SoC: {info.soc_published}",
            explanation="The marketing SoC name comes from the vendor's published specifications, "
                        "not from the phone. The phone itself reports "
                        f"{getattr(info, 'soc_model', 'unknown')}.",
            probe_id="device_db", raw_reference=getattr(info, "soc_published_source", ""),
            limitation="Shared chip codenames are never converted into a marketing name.",
            impact="Reference information only.", info=info))
    if getattr(info, "is_root", False):
        out.append(make_finding(
            category=Cat.COMPAT, severity=Sev.INFORMATIONAL, status=Status.REPORTED,
            confidence=Conf.MEDIUM, condition="'su' binary present on the device",
            explanation="Root is present, but this app never uses it; all operations run as the ADB shell user.",
            probe_id="root", raw_reference="su binary found", impact="No behaviour change.",
            info=info))
    return out


def configuration_findings(snap: DeviceSnapshot) -> list[DiagnosticFinding]:
    """System settings that the app may offer to change - suggestions, never faults."""
    settings, info = snap.settings or {}, snap.info
    out: list[DiagnosticFinding] = []
    anim = [settings.get("global/window_animation_scale"),
            settings.get("global/transition_animation_scale"),
            settings.get("global/animator_duration_scale")]
    known = [a for a in anim if a is not None]
    if known and all(a == "1.0" for a in known):
        out.append(make_finding(
            category=Cat.SW, severity=Sev.INFORMATIONAL, status=Status.VERIFIED,
            confidence=Conf.HIGH,
            condition="Animation scales are at 1.0x (factory default)",
            explanation="Reducing the three animation scales to 0.5x shortens UI animations; "
                        "it does not make the CPU faster or reduce real load time.",
            probe_id="settings_get",
            raw_reference="global/window_animation_scale=1.0, transition=1.0, animator=1.0",
            impact="Optional usability preference only.",
            reversible=True, info=info))
    standby = settings.get("global/app_standby_enabled")
    adaptive = settings.get("global/adaptive_battery_management_enabled")
    if (standby is not None and standby != "1") or (adaptive is not None and adaptive != "1"):
        out.append(make_finding(
            category=Cat.SW, severity=Sev.LOW, status=Status.VERIFIED, confidence=Conf.HIGH,
            condition="App Standby / Adaptive Battery is disabled",
            explanation="Android's background restriction buckets are switched off, so unused apps "
                        "can keep waking up and holding memory.",
            probe_id="settings_get",
            raw_reference=f"app_standby_enabled={standby}, adaptive_battery_management_enabled={adaptive}",
            impact="More background wake-ups and RAM use than necessary on a low-RAM phone.",
            reversible=True, info=info))
    dns_mode = settings.get("global/private_dns_mode")
    if dns_mode in ("off", "opportunistic"):
        out.append(make_finding(
            category=Cat.NW, severity=Sev.INFORMATIONAL, status=Status.VERIFIED,
            confidence=Conf.HIGH,
            condition=f"Private DNS mode is '{dns_mode}'",
            explanation=("DNS queries are not encrypted with a named DoT host. This affects name "
                         "resolution only, not connection speed to game servers."),
            probe_id="settings_get", raw_reference=f"global/private_dns_mode={dns_mode}",
            impact="No fault; an optional privacy/reliability improvement is available.",
            reversible=True, info=info))
    return out


# ---------------------------------------------------------------------------
# Recommendations
# ---------------------------------------------------------------------------

def _rec(finding: DiagnosticFinding, rec_type: Rec, title: str, description: str,
         reversible: bool = True, impact: str = "low", effort: str = "low",
         confidence: Conf | None = None) -> DiagnosticRecommendation:
    return DiagnosticRecommendation(
        id=str(uuid.uuid4()), finding_id=finding.id, recommendation_type=rec_type,
        title=title, description=description, reversible=reversible,
        confidence=confidence or finding.confidence, evidence_ref=finding.id,
        estimated_effort=effort, estimated_impact=impact)


def build_recommendations(result: DiagnosticResult, snap: DeviceSnapshot) -> list[DiagnosticRecommendation]:
    """Derive concrete, non-placebo recommendations from the findings actually produced."""
    recs: list[DiagnosticRecommendation] = []
    sdk = getattr(snap.info, "sdk_version", 0) or 0
    by_cat: dict[Cat, list[DiagnosticFinding]] = {}
    for findings in result.findings.values():
        for f in findings:
            by_cat.setdefault(f.category, []).append(f)

    def first(cat: Cat, min_sev: Sev = Sev.LOW) -> DiagnosticFinding | None:
        cands = [f for f in by_cat.get(cat, []) if _SEV_ORDER[f.severity] <= _SEV_ORDER[min_sev]]
        return cands[0] if cands else None

    f = first(Cat.ME, Sev.MEDIUM)
    if f:
        standby = TWEAK_BY_ID["app_standby"]
        recs.append(_rec(f, Rec.TWEAK, "Limit background work of unused apps",
                         "Enable App Standby and Adaptive Battery: " + standby.purpose + " "
                         + safety_note(standby, sdk),
                         reversible=True, impact="medium"))
    standby_finding = next((f for f in by_cat.get(Cat.SW, [])
                            if "standby" in f.detected_condition.lower()), None)
    if standby_finding:
        standby = TWEAK_BY_ID["app_standby"]
        recs.append(_rec(standby_finding, Rec.TWEAK, "Re-enable App Standby / Adaptive Battery",
                         standby.purpose + " " + safety_note(standby, sdk),
                         reversible=True, impact="medium"))
    anim_finding = next((f for f in by_cat.get(Cat.SW, [])
                         if "animation" in f.detected_condition.lower()), None)
    if anim_finding:
        recs.append(_rec(anim_finding, Rec.TWEAK, "Reduce animation scales to 0.5x",
                         "Shortens window/transition/animator durations. This is a perceived-speed "
                         "improvement, not a real performance gain; the previous values are backed up.",
                         reversible=True, impact="low"))
    f = first(Cat.STORAGE, Sev.MEDIUM)
    if f:
        recs.append(_rec(f, Rec.INFO, "Free up storage space",
                         "Uninstall or move apps you do not use. Android needs free space for updates, "
                         "dexopt and the camera cache. This tool cannot delete files for you.",
                         reversible=False, impact="high", effort="medium"))
    f = first(Cat.BA, Sev.MEDIUM)
    if f:
        recs.append(_rec(f, Rec.INFO, "Reduce heat and charge stress",
                         "Stop heavy load while charging and re-check the battery temperature in "
                         "Live Monitor after a few minutes.", reversible=True, impact="medium"))
    f = first(Cat.TH, Sev.MEDIUM)
    if f:
        recs.append(_rec(f, Rec.INFO, "Let the device cool down before heavy use",
                         "Sustained thermal throttling lowers clocks. Remove the case during long "
                         "sessions and avoid direct sunlight.", reversible=True, impact="medium"))
    f = first(Cat.NW, Sev.LOW)
    if f:
        recs.append(_rec(f, Rec.INFO, "Re-check the network path",
                         "Weak Wi-Fi signal or packet loss can look like a slow phone. Move closer to "
                         "the access point or use mobile data to compare.", reversible=True))
    f = first(Cat.WI, Sev.LOW)
    if f:
        recs.append(_rec(f, Rec.INFO, "Improve Wi-Fi signal strength",
                         "RSSI below -75 dBm limits throughput regardless of the internet plan.",
                         reversible=True))
    f = first(Cat.CPU, Sev.MEDIUM)
    if f:
        recs.append(_rec(f, Rec.INFO, "Identify what is loading the CPU",
                         "Leave Live Monitor running for a minute and check which pages/apps are open. "
                         "A single sample is not proof of a background bug.", reversible=True))
    # Always explain restrictions - never suggest "fixing" a platform restriction.
    restricted = [f for f in result.get_findings_by_status(Status.RESTRICTED)]
    restricted += [f for f in result.get_findings_by_status(Status.UNAVAILABLE)]
    restricted += [f for f in result.get_findings_by_status(Status.UNSUPPORTED)]
    if restricted:
        recs.append(_rec(restricted[0], Rec.UNSUPPORTED, "No action needed for Android restrictions",
                         f"{len(restricted)} metric(s) are restricted by Android on this build. They are "
                         "reported as unavailable instead of guessed, and there is nothing to repair.",
                         reversible=True, impact="low", confidence=Conf.HIGH))
    return recs


def safety_note(tweak, sdk: int) -> str:
    state = tweak_safety(tweak, sdk)
    if state == UNSUPPORTED:
        return f"(Not supported: needs Android API {tweak.min_sdk}.)"
    return f"Safety: {state}. Reversible: the original value is backed up before the write."


# ---------------------------------------------------------------------------
# Snapshot / result helpers
# ---------------------------------------------------------------------------

def device_capability(snap: DeviceSnapshot) -> DeviceCapability | None:
    info = snap.info
    if info is None:
        return None
    adapter = getattr(snap, "adapter", None)
    return DeviceCapability(
        serial=getattr(info, "serial", "") or "",
        manufacturer=getattr(info, "manufacturer", "") or "",
        model=getattr(info, "model", "") or "",
        sdk_version=getattr(info, "sdk_version", 0) or 0,
        hardware_platform=getattr(info, "hardware_platform", "") or "",
        soc_model=getattr(info, "soc_model", "") or "",
        soc_source=getattr(info, "soc_source", "") or "raw-identifier",
        adapter_id=getattr(adapter, "adapter_id", "generic"),
        is_root=bool(getattr(info, "is_root", False)),
        is_low_ram=bool(getattr(info, "is_low_ram", False)),
        cpu_architecture=getattr(info, "cpu_architecture", "Unknown") or "Unknown",
        total_ram_bytes=(snap.live.get("ram_total") or 0) * 1024,
        storage_bytes=getattr(info, "total_storage_bytes", 0) or 0,
        gpu_renderer=getattr(info, "gpu_renderer", "") or "",
        compatible_features={c.name: c.status.startswith("Verified") for c in snap.caps},
        incompatible_features={c.name: c.details for c in snap.caps
                               if c.status.startswith(("Unavailable", "Restricted"))},
        adapter_capabilities=tuple(f"{c.category}: {c.name} = {c.status}" for c in snap.caps),
    )


def probe_coverage(probes: dict) -> dict[str, int]:
    """Count probe outcomes; coverage is how many checks actually returned usable data."""
    counts = {"ok": 0, "restricted": 0, "unavailable": 0, "failed": 0}
    for probe in (probes or {}).values():
        key = probe.status if probe.status in counts else "unavailable"
        counts[key] += 1
    counts["total"] = len(probes or {})
    return counts


def snapshot_metrics(snap: DeviceSnapshot) -> dict[str, Any]:
    """Small numeric summary kept with a diagnostic session for history/trends."""
    live = snap.live or {}
    disk = live.get("disk")
    return {
        "cpu_pct": live.get("cpu_pct"),
        "ram_used_pct": live.get("ram_used_pct"),
        "ram_avail_mb": live.get("ram_avail_mb"),
        "batt_level": live.get("batt_level"),
        "batt_temp": live.get("batt_temp"),
        "batt_status": live.get("batt_status"),
        "zone_max": live.get("zone_max"),
        "storage_free_gb": round(disk[2] * 1024 / 1024 ** 3, 2) if disk else None,
        "storage_used_pct": round(100.0 * disk[1] / disk[0], 1) if disk and disk[0] else None,
        "app_count": len(snap.apps or []),
    }


def analyze(snap: DeviceSnapshot) -> DiagnosticResult:
    """Run every analyzer and assemble one result. Pure function: no device access."""
    info = snap.info
    result = DiagnosticResult(device_serial=getattr(info, "serial", "") or "")
    for analyzer in (battery_findings, memory_findings, storage_findings, cpu_findings,
                     gpu_findings, thermal_findings, network_findings, bluetooth_findings,
                     audio_findings, service_findings, app_findings, compatibility_findings,
                     configuration_findings, cross_metric_findings):
        for finding in analyzer(snap):
            result.add_finding(finding)
    for rec in build_recommendations(result, snap):
        result.add_recommendation(rec)
    result.device_capability = device_capability(snap)
    result.metrics = snapshot_metrics(snap)
    result.coverage_inputs = probe_coverage(snap.probes)
    health = HealthAssessment.assess_from_findings(result)
    counts = {sev.name.lower(): len(result.get_findings_by_severity(sev)) for sev in Sev}
    result.assessment_notes = (
        f"Health: {health.status.name.lower()}"
        + (f" ({health.score}/100)" if health.score is not None else " (not scored)")
        + f". Coverage: {health.coverage if health.coverage is not None else 'n/a'}%."
        + f" Confidence: {health.confidence if health.confidence is not None else 'n/a'}%."
        + " " + ", ".join(f"{k}={v}" for k, v in counts.items() if v)
        + ". Informational findings include normal Android restrictions or reference values, "
          "which are not faults."
    )
    return result


def health_for(result: DiagnosticResult) -> HealthAssessment:
    return HealthAssessment.assess_from_findings(result)


def tweak_advice(settings: dict, sdk_version: int = 0) -> list[dict[str, Any]]:
    """Which registry tweaks are worth offering for the current settings snapshot.

    Returns dicts: tweak, state ('recommended' | 'already' | 'unsupported'), detail.
    Only reports a tweak as recommended when the current value is genuinely different.
    """
    from .tweaks import tweak_safety, UNSUPPORTED as UNSUP

    rows: list[dict[str, Any]] = []
    for t in TWEAKS:
        state = tweak_safety(t, sdk_version)
        keys = [f"{ns}/{k}" for ns, k, _, _ in t.settings]
        current = [settings.get(k) for k in keys]
        if state == UNSUP:
            rows.append(dict(tweak=t, state="unsupported",
                             detail=f"Requires Android API {t.min_sdk} (device API {sdk_version})"))
            continue
        if all(settings.get(f"{ns}/{k}") == rec for ns, k, rec, _ in t.settings):
            rows.append(dict(tweak=t, state="already", detail="Already at the recommended value"))
        else:
            rows.append(dict(tweak=t, state="recommended",
                             detail=f"Current: {', '.join('unset' if c is None else str(c) for c in current)}"
                                    f" -> recommended: {', '.join(rec for _, _, rec, _ in t.settings)}"))
    return rows
