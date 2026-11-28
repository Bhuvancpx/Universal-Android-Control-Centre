"""Capability registry built from the probes that actually ran on the device.

Each capability has an explicit status:

  SUPPORTED           every probe it depends on returned usable data
  PARTIALLY_SUPPORTED its required probe(s) work, but a detail probe is restricted, absent,
                      failed or has not run, so its evidence is incomplete
  RESTRICTED          Android/SELinux denied a required probe, so the capability is blocked
  UNAVAILABLE         a required tool, file or service is absent on this build
  UNKNOWN             a required probe ran but failed, so the state cannot be judged
  NOT_TESTED          no relevant probe has run yet (nothing is assumed)

A restriction is never softened into "partial" when the probe it blocks is the one the
capability actually depends on; :func:`_status_from_probes` holds that precedence.

Adapter-reported capabilities are folded in as observed evidence without replacing the probe
results; where an adapter knows a feature but no probe covers it, the entry is NOT_TESTED.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Iterable

from .probes import FAILED, OK, RESTRICTED, UNAVAILABLE


class CapabilityStatus(Enum):
    SUPPORTED = "supported"
    PARTIALLY_SUPPORTED = "partially_supported"
    RESTRICTED = "restricted"
    UNAVAILABLE = "unavailable"
    UNKNOWN = "unknown"
    NOT_TESTED = "not_tested"


STATUS_LABELS = {
    CapabilityStatus.SUPPORTED: "Supported",
    CapabilityStatus.PARTIALLY_SUPPORTED: "Partially supported",
    CapabilityStatus.RESTRICTED: "Restricted",
    CapabilityStatus.UNAVAILABLE: "Unavailable",
    CapabilityStatus.UNKNOWN: "Unknown",
    CapabilityStatus.NOT_TESTED: "Not tested",
}
STATUS_RANK = {
    CapabilityStatus.SUPPORTED: 0,
    CapabilityStatus.PARTIALLY_SUPPORTED: 1,
    CapabilityStatus.RESTRICTED: 2,
    CapabilityStatus.UNAVAILABLE: 3,
    CapabilityStatus.UNKNOWN: 4,
    CapabilityStatus.NOT_TESTED: 5,
}


@dataclass(frozen=True)
class CapabilitySpec:
    """A capability the app knows how to test."""

    id: str
    name: str
    category: str
    probes: tuple[str, ...]
    description: str = ""
    requires_root: bool = False
    # Probes that add detail but are not needed for the capability to work. A restriction on
    # one of these makes the capability partial; a restriction on a required probe blocks it.
    optional_probes: tuple[str, ...] = ()


SPECS: tuple[CapabilitySpec, ...] = (
    CapabilitySpec("cpu_telemetry", "CPU load telemetry", "Telemetry",
                   ("proc_stat",), "Reads aggregate CPU time from /proc/stat."),
    CapabilitySpec("memory_telemetry", "Memory telemetry", "Telemetry",
                   ("meminfo",), "Reads MemTotal/MemAvailable from /proc/meminfo."),
    CapabilitySpec("memory_pressure", "Memory pressure (PSI)", "Telemetry",
                   ("psi",), "Reads /proc/pressure/memory for reclaim stalls."),
    CapabilitySpec("swap_state", "zRAM / compressed swap", "Telemetry",
                   ("zram",), "Reads the zRAM block device size."),
    CapabilitySpec("thermal_zones", "Thermal zone temperatures", "Thermal",
                   ("thermal_zone",), "Reads /sys/class/thermal."),
    CapabilitySpec("thermal_service", "Android thermal status service", "Thermal",
                   ("thermalservice",), "Reads dumpsys thermalservice."),
    CapabilitySpec("battery_status", "Battery state", "Battery",
                   ("battery_dump",), "Reads dumpsys battery."),
    CapabilitySpec("battery_current", "Battery current sensor", "Battery",
                   ("batt_current",), "Reads current_now; instantaneous, not a rate."),
    CapabilitySpec("cpu_frequency", "CPU frequency scaling", "CPU",
                   ("cpufreq",), "Reads scaling_cur_freq for policy0."),
    CapabilitySpec("settings_read", "Settings provider read", "Settings",
                   ("settings_get",), "Reads global settings through the settings provider."),
    CapabilitySpec("appops_control", "AppOps background control", "Apps",
                   ("appops",), "Reads RUN_ANY_IN_BACKGROUND for the shell package."),
    CapabilitySpec("gpu_identity", "GPU identity", "GPU",
                   ("gpu_string",), "Reads the GLES renderer from SurfaceFlinger."),
    CapabilitySpec("shell_exec", "Shell execution", "Core",
                   ("uid",), "Confirms a shell identity without root."),
    CapabilitySpec("scratch_write", "Writable scratch space", "Core",
                   ("tmp_write",), "Writes one file under /data/local/tmp and removes it."),
    CapabilitySpec("external_storage", "Shared storage listing", "Storage",
                   ("sdcard",), "Lists /storage/emulated/0."),
    CapabilitySpec("network_reachability", "ICMP reachability", "Network",
                   ("ping",), "Runs a loopback ping on the phone."),
    CapabilitySpec("log_access", "Logcat read", "Core",
                   ("logcat",), "Reads the last log line."),
    CapabilitySpec("audio_stack", "Audio HAL", "Audio",
                   ("audio_flinger", "audio_policy"), "Reaches the audio services.",
                   optional_probes=("audio_policy",)),
    CapabilitySpec("bluetooth_stack", "Bluetooth stack", "Connectivity",
                   ("bt_dump",), "Reads dumpsys bluetooth_manager."),
    CapabilitySpec("media_volume", "Media volume control", "Audio",
                   ("media_volume",), "Reads the media stream volume."),
)
SPEC_BY_ID = {spec.id: spec for spec in SPECS}


@dataclass
class CapabilityRecord:
    id: str
    name: str
    category: str
    status: CapabilityStatus
    evidence: str = ""
    probes: tuple[str, ...] = ()
    source: str = "probe"
    description: str = ""

    @property
    def label(self) -> str:
        return STATUS_LABELS.get(self.status, self.status.name.title())

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "status": self.status.name,
            "label": self.label,
            "evidence": self.evidence,
            "probes": list(self.probes),
            "source": self.source,
            "description": self.description,
        }


@dataclass
class CapabilityRegistry:
    records: tuple[CapabilityRecord, ...] = ()
    generated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    notes: str = ""

    def get(self, capability_id: str) -> CapabilityRecord | None:
        return next((r for r in self.records if r.id == capability_id), None)

    def by_status(self, status: CapabilityStatus) -> list[CapabilityRecord]:
        return [r for r in self.records if r.status is status]

    def count(self, *statuses: CapabilityStatus) -> int:
        return sum(1 for r in self.records if r.status in statuses)

    @property
    def tested(self) -> int:
        return sum(1 for r in self.records if r.status is not CapabilityStatus.NOT_TESTED)

    @property
    def supported(self) -> int:
        return self.count(CapabilityStatus.SUPPORTED)

    @property
    def partial(self) -> int:
        return self.count(CapabilityStatus.PARTIALLY_SUPPORTED)

    @property
    def blocked(self) -> int:
        return self.count(CapabilityStatus.RESTRICTED, CapabilityStatus.UNAVAILABLE)

    @property
    def coverage_pct(self) -> int | None:
        if not self.records:
            return None
        return int(round(100.0 * (self.supported + self.partial) / len(self.records)))

    def counts(self) -> dict[str, int]:
        return {s.name: self.count(s) for s in CapabilityStatus}

    def categories(self) -> dict[str, list[CapabilityRecord]]:
        out: dict[str, list[CapabilityRecord]] = {}
        for record in self.records:
            out.setdefault(record.category, []).append(record)
        return out

    def matrix_rows(self) -> list[list[str]]:
        return [[r.category, r.name, r.label, r.evidence, "probe" if r.source == "probe"
                 else "adapter"] for r in self.records]

    def to_dict(self) -> dict[str, Any]:
        return {
            "generated_at": self.generated_at.isoformat(),
            "counts": self.counts(),
            "coverage_pct": self.coverage_pct,
            "records": [r.to_dict() for r in self.records],
            "notes": self.notes,
        }


def _status_from_probes(probes: dict, keys: tuple[str, ...],
                        optional: tuple[str, ...] = ()) -> tuple[CapabilityStatus, str]:
    """Resolve one capability from its probe outcomes.

    Precedence, from strongest to weakest evidence about the capability itself:

      NOT_TESTED          no probe for it has run (nothing is assumed, not even failure)
      RESTRICTED          a *required* probe was denied, so the capability is blocked
      UNAVAILABLE         a required tool/file/service is absent on this build
      UNKNOWN             a required probe ran but failed, so nothing can be concluded
      SUPPORTED           every probe answered and every one answered OK
      PARTIALLY_SUPPORTED everything else: the required probes worked, but a detail probe
                          (or a probe that never ran) did not, so the data is incomplete

    A restriction on an optional probe does not block a capability whose required probe works;
    it makes it partial. A restriction on a required probe is never reported as partial support,
    because the capability itself cannot be used.
    """
    found = [(name, probes.get(name)) for name in keys if probes.get(name) is not None]
    if not found:
        return (CapabilityStatus.NOT_TESTED,
                "No probe has run yet for " + ", ".join(keys))

    optional_set = {name for name in optional if name in keys}
    required = [name for name in keys if name not in optional_set]
    statuses = {name: str(getattr(probe, "status", "")) for name, probe in found}
    detail = "; ".join(
        f"{name}: {statuses[name]}"
        + (f" ({str(getattr(probe, 'detail', ''))[:60]})" if getattr(probe, "detail", "") else "")
        for name, probe in found)

    # Required probes decide whether the capability is usable at all. When a spec has no
    # required probe left, every probe it ran is treated as required.
    core = [name for name in required if name in statuses] or list(statuses)
    for blocked_status in (CapabilityStatus.RESTRICTED, CapabilityStatus.UNAVAILABLE,
                           CapabilityStatus.UNKNOWN):
        wanted = {CapabilityStatus.RESTRICTED: RESTRICTED,
                  CapabilityStatus.UNAVAILABLE: UNAVAILABLE,
                  CapabilityStatus.UNKNOWN: FAILED}[blocked_status]
        if any(statuses.get(name) == wanted for name in core):
            return blocked_status, detail

    missing_keys = sorted(set(keys) - set(statuses))
    if len(statuses) == len(keys) and all(status == OK for status in statuses.values()):
        return CapabilityStatus.SUPPORTED, detail
    if missing_keys:
        return (CapabilityStatus.PARTIALLY_SUPPORTED,
                detail + "; not run: " + ", ".join(missing_keys))
    # Every probe ran but at least one detail probe was restricted, absent or failed while the
    # required probes all answered: the capability works, its evidence is incomplete.
    return CapabilityStatus.PARTIALLY_SUPPORTED, detail


_ADAPTER_STATUS = {
    "Verified (probed)": CapabilityStatus.SUPPORTED,
    "Reported by device": CapabilityStatus.SUPPORTED,
    "Unavailable (probe failed)": CapabilityStatus.UNAVAILABLE,
    "Restricted by Android": CapabilityStatus.RESTRICTED,
    "Not probed": CapabilityStatus.NOT_TESTED,
    "Not detected": CapabilityStatus.UNAVAILABLE,
}


def build_registry(snap: Any = None, adapter: Any = None,
                   probes: dict | None = None) -> CapabilityRegistry:
    """Build the registry from a snapshot (or explicit probes/adapter). Never raises."""
    source = probes
    if source is None:
        source = getattr(snap, "probes", None) if snap is not None else None
    probe_map = dict(source) if isinstance(source, dict) else {}
    adapter = adapter if adapter is not None else getattr(snap, "adapter", None)

    records: list[CapabilityRecord] = []
    seen: set[str] = set()
    for spec in SPECS:
        status, evidence = _status_from_probes(probe_map, spec.probes, spec.optional_probes)
        records.append(CapabilityRecord(
            id=spec.id, name=spec.name, category=spec.category, status=status,
            evidence=evidence, probes=spec.probes, source="probe",
            description=spec.description))
        seen.add(spec.id)

    # Fold in adapter-reported capabilities without hiding probe evidence.
    adapter_caps: Iterable[Any] = ()
    if adapter is not None:
        adapter_caps = getattr(adapter, "capabilities", ()) or ()
    for cap in adapter_caps:
        name = str(getattr(cap, "name", "") or "")
        if not name:
            continue
        raw_status = str(getattr(cap, "status", "") or "")
        status = _ADAPTER_STATUS.get(raw_status, CapabilityStatus.UNKNOWN)
        cap_id = "adapter:" + name.strip().lower().replace(" ", "_")[:48]
        if cap_id in seen:
            continue
        seen.add(cap_id)
        records.append(CapabilityRecord(
            id=cap_id, name=name, category=str(getattr(cap, "category", "Adapter") or "Adapter"),
            status=status, evidence=str(getattr(cap, "details", "") or raw_status),
            probes=(), source="adapter",
            description="Reported by the manufacturer adapter"))

    records.sort(key=lambda r: (STATUS_RANK[r.status], r.category, r.name))
    notes = ("A capability is supported only when its probe returned usable data. 'Not tested' "
             "means no probe has run; it is never treated as unsupported or as working.")
    return CapabilityRegistry(records=tuple(records), notes=notes)


__all__ = [
    "SPECS",
    "SPEC_BY_ID",
    "CapabilityRecord",
    "CapabilityRegistry",
    "CapabilitySpec",
    "CapabilityStatus",
    "STATUS_LABELS",
    "STATUS_RANK",
    "_status_from_probes",
    "build_registry",
]
