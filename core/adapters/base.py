"""Base architecture for manufacturer compatibility adapters.

Capability statuses are evidence-based:
  Verified (probed)           a probe ran on the device and returned valid data
  Unavailable (probe failed)  a probe ran and the feature is missing / returned nothing usable
  Restricted by Android       a probe was denied by permissions / SELinux
  Not probed                  no probe has been run yet: nothing is assumed
  Reported by device          read from a system property (evidence, not a functional test)
  Not detected                nothing recognised"""
from __future__ import annotations
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..probes import OK, RESTRICTED

if TYPE_CHECKING:
    from ..device import DeviceInfo
    from ..adb import Adb
    from ..tweaks import Tweak, Action

STATUS_VERIFIED = "Verified (probed)"
STATUS_UNAVAILABLE = "Unavailable (probe failed)"
STATUS_RESTRICTED = "Restricted by Android"
STATUS_NOT_PROBED = "Not probed"
STATUS_REPORTED = "Reported by device"
STATUS_NOT_DETECTED = "Not detected"


@dataclass
class Capability:
    category: str      # e.g. "Core Diagnostics", "OEM Framework", "Hardware Platform"
    name: str
    status: str        # one of the STATUS_* values (or a value read straight from a property, e.g. Knox)
    details: str       # the evidence behind the status


class BaseAdapter:
    """Abstract base adapter. Functional capabilities come ONLY from probes that were run."""
    adapter_id: str = "generic"
    manufacturer_name: str = "Generic Android"

    def __init__(self, device: "DeviceInfo", adb: "Adb | None" = None, probes: dict | None = None):
        self.device = device
        self.adb = adb
        self.probes: dict = dict(probes or {})
        self.capabilities: list[Capability] = []

    def update_probes(self, probes: dict) -> list[Capability]:
        """Re-evaluate every capability after (new) probe results arrive."""
        self.probes = dict(probes or {})
        return self.detect_capabilities()

    def _probe_cap(self, category: str, name: str, keys: list[str], note: str = "") -> Capability:
        found = [self.probes[k] for k in keys if k in self.probes]
        if not found:
            return Capability(category, name, STATUS_NOT_PROBED, "Run the device probe to verify this feature" + (f". {note}" if note else ""))
        bad = [p for p in found if not p.ok]
        if not bad and len(found) == len(keys):
            return Capability(category, name, STATUS_VERIFIED, "; ".join(f"{p.name}: {p.detail[:50]}" for p in found) + (f". {note}" if note else ""))
        status = STATUS_RESTRICTED if any(p.status == RESTRICTED for p in bad) else STATUS_UNAVAILABLE
        why = "; ".join(f"{p.name}: {p.status} {p.detail[:50]}" for p in bad) or "not all probes ran"
        return Capability(category, name, status, why)

    def detect_capabilities(self) -> list[Capability]:
        d = self.device
        caps: list[Capability] = [
            self._probe_cap("Core Diagnostics", "CPU & memory telemetry (/proc/stat, /proc/meminfo)", ["proc_stat", "meminfo"]),
            self._probe_cap("ADB Settings Control", "Settings provider read access", ["settings_get"],
                            "Writes are additionally verified by read-back every time a tweak is applied"),
            self._probe_cap("AppOps Restriction", "Background execution control (cmd appops)", ["appops"]),
        ]
        abi = d.cpu_architecture if d.cpu_architecture != "Unknown" else None
        caps.append(Capability("Hardware", "CPU ABI / logical cores", STATUS_REPORTED if abi else STATUS_NOT_DETECTED,
                               f"ABI {abi or 'not reported'}, {d.cpu_cores} logical core(s) as reported by the device"))
        if d.is_low_ram:
            caps.append(Capability("System Profile", "Android Go Edition", STATUS_REPORTED, "ro.config.low_ram=true"))
        else:
            caps.append(Capability("System Profile", "Standard Android memory profile", STATUS_REPORTED, "ro.config.low_ram is not set to true"))

        uid = self.probes.get("uid")
        if uid is not None and uid.ok:
            if "uid=0" in uid.detail:
                caps.append(Capability("Privilege Level", "Root shell", STATUS_VERIFIED, uid.detail[:60]))
            else:
                caps.append(Capability("Privilege Level", "Unprivileged ADB shell", STATUS_VERIFIED, uid.detail[:60] + "; root-only features stay disabled"))
        elif d.is_root:
            caps.append(Capability("Privilege Level", "su binary present", STATUS_REPORTED, "An 'su' binary was found; this app does not use it"))
        else:
            caps.append(Capability("Privilege Level", "Privilege level", STATUS_NOT_PROBED, "Run the device probe (id) to verify"))

        self.capabilities = caps
        return caps

    def get_custom_tweaks(self) -> list["Tweak"]:
        """Return manufacturer-specific verified tweaks. Default: empty list."""
        return []

    def get_custom_actions(self) -> list["Action"]:
        """Return manufacturer-specific verified actions. Default: empty list."""
        return []

    def get_display_badge(self) -> str:
        """Short label describing the adapter and device status for the UI."""
        return f"{self.manufacturer_name} Adapter"
