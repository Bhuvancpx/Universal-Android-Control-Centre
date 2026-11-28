"""Structured device profile with provenance for every field.

The profile is assembled from data the app already collected: the static ``getprop`` snapshot,
one live sample and (optionally) the full parse result. Nothing is read from the phone here and
no field is filled with a plausible-looking placeholder.

Every field carries a :class:`Provenance` value:

  OBSERVED     measured live in this session (a probe or the live sample)
  REPORTED     declared by the device itself (build properties, adb serial)
  INFERRED     derived from other readable values, and labelled as such
  UNAVAILABLE  Android/OEM denied or removed the value
  UNKNOWN      no value is available and nothing explains why
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from enum import Enum
from typing import Any, Iterable


class Provenance(Enum):
    OBSERVED = "observed"
    REPORTED = "reported"
    INFERRED = "inferred"
    UNAVAILABLE = "unavailable"
    UNKNOWN = "unknown"


PROVENANCE_LABELS = {
    Provenance.OBSERVED: "Observed (measured this session)",
    Provenance.REPORTED: "Reported by the device",
    Provenance.INFERRED: "Inferred from other readings",
    Provenance.UNAVAILABLE: "Unavailable (Android/OEM restriction)",
    Provenance.UNKNOWN: "Unknown (no data collected)",
}

# Section -> field keys, in display order.
PROFILE_SECTIONS: dict[str, tuple[str, ...]] = {
    "Identity": ("serial", "manufacturer", "brand", "model", "codename"),
    "Software": ("android_version", "api_level", "build_id", "build_fingerprint",
                 "security_patch", "android_go"),
    "CPU": ("soc", "cpu_architecture", "cpu_cores", "cpu_summary"),
    "GPU": ("gpu_renderer",),
    "Memory": ("ram_total", "ram_available", "ram_used_pct"),
    "Storage": ("storage_total", "storage_free", "storage_used_pct"),
    "Display": ("display_resolution", "display_density"),
    "Battery": ("battery_level", "battery_status", "battery_temperature"),
    "Thermal": ("thermal_status", "hottest_zone"),
}


@dataclass(frozen=True)
class ProfileField:
    """One profile value together with where it came from."""

    key: str
    label: str
    value: Any = None
    provenance: Provenance = Provenance.UNKNOWN
    source: str = ""
    note: str = ""

    @property
    def available(self) -> bool:
        return self.provenance in (Provenance.OBSERVED, Provenance.REPORTED,
                                   Provenance.INFERRED) and self.value not in (None, "")

    @property
    def display(self) -> str:
        if not self.available:
            labels = {
                Provenance.UNAVAILABLE: "unavailable",
                Provenance.UNKNOWN: "unknown",
            }
            return labels.get(self.provenance, "unknown")
        if isinstance(self.value, float):
            return f"{self.value:.1f}"
        return str(self.value)

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "value": self.value if self.available else None,
            "display": self.display,
            "provenance": self.provenance.name,
            "source": self.source,
            "note": self.note,
        }


ANDROID_GO_YES = "yes"
ANDROID_GO_NO = "no"
_TRUE_TOKENS = {"true", "1", "yes", "on"}
_FALSE_TOKENS = {"false", "0", "no", "off"}


def android_go_state(low_ram: Any) -> tuple[str | None, Provenance]:
    """Map ``ro.config.low_ram`` to the three states Android Go can be in.

    ``True``  -> "yes", ``False`` -> "no", anything unreadable -> ``None`` (unknown).
    A missing property must never be presented as "no": that would claim the device is a
    standard Android build when the build simply did not report the value.
    """
    if low_ram is None:
        return None, Provenance.UNKNOWN
    if isinstance(low_ram, bool):
        return (ANDROID_GO_YES if low_ram else ANDROID_GO_NO), Provenance.REPORTED
    if isinstance(low_ram, (int, float)):
        return (ANDROID_GO_YES if low_ram else ANDROID_GO_NO), Provenance.REPORTED
    token = str(low_ram).strip().lower()
    if token in _TRUE_TOKENS:
        return ANDROID_GO_YES, Provenance.REPORTED
    if token in _FALSE_TOKENS:
        return ANDROID_GO_NO, Provenance.REPORTED
    return None, Provenance.UNKNOWN


# SoC provenance is classified from the source *kind*, not from one exact string. DeviceInfo.
# soc_source currently reports "ro.soc.model", "codename-map" or "raw-identifier", but a future
# source such as "codename-map:mt6765" must not silently become "reported".
_SOC_INFERRED_TOKENS = {"codename", "map", "mapping", "lookup", "table", "inferred", "derived"}


def soc_provenance(source: Any, value: Any = None) -> Provenance:
    """Provenance for the SoC field: a mapping table result is inferred, a direct read reported."""
    if value in (None, ""):
        return Provenance.UNKNOWN
    tokens = {token for token in re.split(r"[^a-z0-9]+", str(source or "").lower()) if token}
    if tokens & _SOC_INFERRED_TOKENS:
        return Provenance.INFERRED
    return Provenance.REPORTED


def _field(key: str, label: str, value: Any, provenance: Provenance, source: str,
           note: str = "") -> ProfileField:
    if value is None or value == "":
        # A missing value can never be presented as observed/reported/inferred.
        if provenance in (Provenance.OBSERVED, Provenance.REPORTED, Provenance.INFERRED):
            provenance = Provenance.UNKNOWN
        return ProfileField(key, label, None, provenance, source, note)
    return ProfileField(key, label, value, provenance, source, note)


def _num(value: Any, low: float | None = None, high: float | None = None) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    if low is not None and number < low:
        return None
    if high is not None and number > high:
        return None
    return number


def _gb(nbytes: float | None) -> str | None:
    if not nbytes:
        return None
    return f"{nbytes / 1024 ** 3:.2f} GB"


def _gb_from_kb(kb: float | None) -> str | None:
    if not kb:
        return None
    return f"{kb * 1024 / 1024 ** 3:.2f} GB"


@dataclass
class DeviceProfile:
    """All structured fields, grouped into sections, each with its provenance."""

    serial: str = ""
    fields: dict[str, ProfileField] = field(default_factory=dict)
    generated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    notes: str = ""

    # ------------------------------------------------------------ access
    def get(self, key: str) -> ProfileField | None:
        return self.fields.get(key)

    def value(self, key: str) -> Any:
        item = self.fields.get(key)
        return item.value if item is not None and item.available else None

    def display(self, key: str) -> str:
        item = self.fields.get(key)
        return item.display if item is not None else "unknown"

    def section(self, name: str) -> list[ProfileField]:
        return [self.fields[k] for k in PROFILE_SECTIONS.get(name, ()) if k in self.fields]

    def sections(self) -> dict[str, list[ProfileField]]:
        return {name: self.section(name) for name in PROFILE_SECTIONS}

    def missing(self) -> list[ProfileField]:
        return [f for f in self.fields.values() if not f.available]

    def unavailable(self) -> list[ProfileField]:
        return [f for f in self.fields.values() if f.provenance is Provenance.UNAVAILABLE]

    @property
    def known_count(self) -> int:
        return sum(1 for f in self.fields.values() if f.available)

    @property
    def coverage_pct(self) -> int | None:
        if not self.fields:
            return None
        return int(round(100.0 * self.known_count / len(self.fields)))

    def provenance_counts(self) -> dict[str, int]:
        counts = {p.name: 0 for p in Provenance}
        for item in self.fields.values():
            counts[item.provenance.name] += 1
        return counts

    def to_dict(self) -> dict[str, Any]:
        return {
            "serial": self.serial,
            "generated_at": self.generated_at.isoformat(),
            "coverage_pct": self.coverage_pct,
            "provenance_counts": self.provenance_counts(),
            "sections": {name: [f.to_dict() for f in items]
                         for name, items in self.sections().items()},
            "fields": {key: f.to_dict() for key, f in self.fields.items()},
            "missing": [f.key for f in self.missing()],
            "notes": self.notes,
        }


def security_patch_age_days(patch: str | None, today: date | None = None) -> int | None:
    """Age of an Android security patch level in days, or None if it cannot be parsed."""
    text = (patch or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return None
    try:
        parsed = datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None
    reference = today or datetime.now(timezone.utc).date()
    return max(0, (reference - parsed).days)


def build_profile(info: Any, live: dict | None = None, parsed: dict | None = None,
                  now: datetime | None = None) -> DeviceProfile:
    """Build the structured profile from already-collected data. Never raises for bad input."""
    live = live if isinstance(live, dict) else {}
    parsed = parsed if isinstance(parsed, dict) else {}
    props = getattr(info, "props", None)
    props = props if isinstance(props, dict) else {}
    fields: dict[str, ProfileField] = {}

    def add(item: ProfileField):
        fields[item.key] = item

    # ---------------------------------------------------------- identity
    add(_field("serial", "Serial", getattr(info, "serial", None) or None,
               Provenance.REPORTED, "adb devices", "USB or wireless debugging serial"))
    add(_field("manufacturer", "Manufacturer", getattr(info, "manufacturer", None),
               Provenance.REPORTED, "ro.product.manufacturer"))
    add(_field("brand", "Brand", getattr(info, "brand", None),
               Provenance.REPORTED, "ro.product.brand"))
    add(_field("model", "Model", getattr(info, "model", None),
               Provenance.REPORTED, "ro.product.model"))
    add(_field("codename", "Codename", getattr(info, "codename", None),
               Provenance.REPORTED, "ro.product.device"))

    # ---------------------------------------------------------- software
    add(_field("android_version", "Android version", getattr(info, "android_version", None),
               Provenance.REPORTED, "ro.build.version.release"))
    sdk = getattr(info, "sdk_version", None)
    add(_field("api_level", "API level", sdk or None, Provenance.REPORTED,
               "ro.build.version.sdk"))
    add(_field("build_id", "Build", getattr(info, "build_id", None),
               Provenance.REPORTED, "ro.build.display.id"))
    add(_field("build_fingerprint", "Build fingerprint",
               getattr(info, "build_fingerprint", None),
               Provenance.REPORTED, "ro.build.fingerprint"))
    patch = props.get("ro.build.version.security_patch") or None
    add(_field("security_patch", "Security patch", patch, Provenance.REPORTED,
               "ro.build.version.security_patch"))
    low_ram = getattr(info, "is_low_ram", None)
    go_value, go_provenance = android_go_state(low_ram)
    add(_field("android_go", "Android Go profile", go_value, go_provenance,
               "ro.config.low_ram",
               "ro.config.low_ram was not reported, so Android Go cannot be determined"
               if go_value is None else ""))

    # --------------------------------------------------------------- CPU
    soc = getattr(info, "soc_model", None)
    soc_source = str(getattr(info, "soc_source", "") or "")
    add(_field("soc", "SoC", soc, soc_provenance(soc_source, soc),
               soc_source or "ro.soc.model"))
    add(_field("cpu_architecture", "CPU ABI", getattr(info, "cpu_architecture", None),
               Provenance.REPORTED, "ro.product.cpu.abi"))
    cores = getattr(info, "cpu_cores", None)
    add(_field("cpu_cores", "CPU cores (logical)", cores if cores else None,
               Provenance.REPORTED, "nproc"))
    add(_field("cpu_summary", "CPU detail", getattr(info, "cpu_summary", None),
               Provenance.REPORTED, "/proc/cpuinfo"))

    # --------------------------------------------------------------- GPU
    gpu = getattr(info, "gpu_renderer", None)
    gpu_unknown = (not gpu) or "not exposed" in str(gpu).lower()
    add(_field("gpu_renderer", "GPU renderer", None if gpu_unknown else gpu,
               Provenance.UNAVAILABLE if gpu_unknown else Provenance.REPORTED,
               "dumpsys SurfaceFlinger",
               "SurfaceFlinger does not expose the renderer to the shell user"
               if gpu_unknown else ""))

    # ------------------------------------------------------------- memory
    total_kb = _num(live.get("ram_total"), low=1.0)
    avail_kb = _num(live.get("ram_avail"), low=0.0)
    used_pct = _num(live.get("ram_used_pct"), low=0.0, high=100.0)
    ram_total = _gb_from_kb(total_kb) or _gb(getattr(info, "total_ram_bytes", None))
    add(_field("ram_total", "RAM total", ram_total,
               Provenance.OBSERVED if total_kb else
               Provenance.REPORTED if getattr(info, "total_ram_bytes", None)
               else Provenance.UNKNOWN,
               "/proc/meminfo" if total_kb else "device properties"))
    add(_field("ram_available", "RAM available",
               f"{avail_kb / 1024:.0f} MB" if avail_kb is not None else None,
               Provenance.OBSERVED if avail_kb is not None else Provenance.UNKNOWN,
               "/proc/meminfo"))
    add(_field("ram_used_pct", "RAM in use", f"{used_pct:.1f}%" if used_pct is not None else None,
               Provenance.OBSERVED if used_pct is not None else Provenance.UNKNOWN,
               "/proc/meminfo"))

    # ------------------------------------------------------------ storage
    disk = live.get("disk")
    total_storage = getattr(info, "total_storage_bytes", None)
    if isinstance(disk, (list, tuple)) and len(disk) >= 3:
        total_i, used_i, avail_i = (int(disk[0]), int(disk[1]), int(disk[2]))
        add(_field("storage_total", "Data partition", _gb(total_i * 1024),
                   Provenance.OBSERVED, "df -k /data"))
        add(_field("storage_free", "Free space", _gb(avail_i * 1024),
                   Provenance.OBSERVED, "df -k /data"))
        pct = (100.0 * used_i / total_i) if total_i else None
        add(_field("storage_used_pct", "Space in use",
                   f"{pct:.0f}%" if pct is not None else None,
                   Provenance.OBSERVED, "df -k /data"))
    else:
        add(_field("storage_total", "Data partition", _gb(total_storage),
                   Provenance.REPORTED if total_storage else Provenance.UNKNOWN,
                   "df -k /data"))
        add(_field("storage_free", "Free space", None,
                   Provenance.UNKNOWN, "df -k /data",
                   "The live df sample has not been collected yet"))
        add(_field("storage_used_pct", "Space in use", None,
                   Provenance.UNKNOWN, "df -k /data"))

    # ------------------------------------------------------------ display
    resolution = str(getattr(info, "display_resolution", "") or "").strip()
    density = getattr(info, "display_density", 0) or 0
    add(_field("display_resolution", "Resolution",
               f"{resolution} px" if resolution else None,
               Provenance.REPORTED if resolution else Provenance.UNKNOWN,
               "wm size",
               "`wm size` returned no physical size" if not resolution else ""))
    add(_field("display_density", "Density",
               f"{density} dpi" if density else None,
               Provenance.REPORTED if density else Provenance.UNKNOWN,
               "wm density",
               "`wm density` returned no physical density" if not density else ""))

    # ------------------------------------------------------------ battery
    level = _num(live.get("batt_level"), low=0.0, high=100.0)
    status = (live.get("batt_status") or "").strip() or None
    temp = _num(live.get("batt_temp"), low=-40.0, high=150.0)
    add(_field("battery_level", "Charge level", f"{level:.0f}%" if level is not None else None,
               Provenance.OBSERVED if level is not None else Provenance.UNKNOWN,
               "dumpsys battery"))
    add(_field("battery_status", "Charge state", status,
               Provenance.OBSERVED if status else Provenance.UNKNOWN,
               "dumpsys battery"))
    add(_field("battery_temperature", "Battery temperature",
               f"{temp:.1f} °C" if temp is not None else None,
               Provenance.OBSERVED if temp is not None else Provenance.UNKNOWN,
               "dumpsys battery"))

    # ------------------------------------------------------------ thermal
    thermal_status = live.get("thermal_status")
    zone = _num(live.get("zone_max"), low=-40.0, high=150.0)
    add(_field("thermal_status", "Android thermal status",
               thermal_status if thermal_status is not None else None,
               Provenance.OBSERVED if thermal_status is not None else Provenance.UNAVAILABLE,
               "dumpsys thermalservice",
               "The thermal service did not report a status" if thermal_status is None else ""))
    add(_field("hottest_zone", "Hottest thermal zone",
               f"{zone:.1f} °C" if zone is not None else None,
               Provenance.OBSERVED if zone is not None else Provenance.UNAVAILABLE,
               "/sys/class/thermal",
               "No readable thermal zone was found" if zone is None else ""))

    reference = now or datetime.now(timezone.utc)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=timezone.utc)
    notes = ("Fields are filled only from data this session collected. A value the device never "
             "reported is marked unknown, and one Android blocked is marked unavailable; neither "
             "is filled with a guess.")
    return DeviceProfile(serial=str(getattr(info, "serial", "") or ""), fields=fields,
                         generated_at=reference, notes=notes)


__all__ = [
    "PROFILE_SECTIONS",
    "PROVENANCE_LABELS",
    "DeviceProfile",
    "ProfileField",
    "Provenance",
    "android_go_state",
    "build_profile",
    "security_patch_age_days",
    "soc_provenance",
]
