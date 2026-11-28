"""Manufacturer intelligence: detection, OEM signals and honest, testable guidance.

This module does not replace the existing adapters; it reads their identity and folds in the
OEM properties already collected by the static parser. A manufacturer is only detected from
evidence, in this order: the reported manufacturer/brand property, then the OEM framework
properties, then the adapter the factory already selected. An adapter corroborates a brand
match but never overrides it, and a disagreement is recorded instead of being hidden. When
nothing matches, the generic profile is returned and explicitly labelled as a fallback.

Guidance is written as things to verify on the device, never as facts about a specific model.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass(frozen=True)
class ManufacturerProfile:
    id: str
    name: str
    keys: tuple[str, ...]                 # manufacturer/brand values that select this profile
    oem_props: tuple[str, ...] = ()       # properties that prove the OEM framework is present
    framework_label: str = ""
    restrictions: tuple[str, ...] = ()    # known behaviours worth verifying (not accusations)
    guidance: tuple[str, ...] = ()
    settings_and_tools: tuple[str, ...] = ()
    notes: str = ""


PROFILES: tuple[ManufacturerProfile, ...] = (
    ManufacturerProfile(
        "xiaomi", "Xiaomi / Redmi / POCO",
        ("xiaomi", "redmi", "poco"),
        ("ro.miui.ui.version.name", "ro.miui.ui.version.code"),
        "MIUI / HyperOS",
        ("Aggressive background management can stop apps the user expects to keep running.",
         "Autostart and battery-saver rules are OEM-specific settings and are read-only here.",
         "Some diagnostic shell commands are filtered by the vendor build."),
        ("Check the per-app battery saver in system settings before blaming an app for missed "
         "notifications.",
         "Re-run diagnostics after a reboot to see whether a finding is persistent."),
        ("settings get global app_standby_enabled", "settings get global adaptive_battery_management_enabled"),
        "OEM framework detection uses only the properties the build reports."),
    ManufacturerProfile(
        "samsung", "Samsung",
        ("samsung",),
        ("ro.build.version.oneui", "ro.boot.warranty_bit", "ro.config.knox"),
        "One UI",
        ("Knox status is readable from properties but is not modified by this app.",
         "Vendor power management may restrict background sync of unused apps."),
        ("Compare a finding with Samsung's own device care screen before changing anything.",),
        ("getprop ro.boot.warranty_bit", "getprop ro.config.knox"),
        ""),
    ManufacturerProfile(
        "google", "Google Pixel",
        ("google",),
        # No property is unique to Pixel: ro.build.version.preview_sdk and
        # ro.product.vendor.device exist on every AOSP-derived build, so using them as proof
        # would label unrelated devices as Google. Detection uses the reported brand only.
        (),
        "Pixel / AOSP with Google services",
        ("Pixel builds expose more of the standard Android diagnostics than most OEM builds.",),
        ("Use the standard Android battery and memory screens as the reference behaviour.",),
        (),
        ""),
    ManufacturerProfile(
        "bbk", "OnePlus / OPPO / realme",
        ("oneplus", "oppo", "realme", "bbk"),
        ("ro.build.version.opporom", "ro.rom.different.version", "ro.build.version.oplusrom"),
        "ColorOS / OxygenOS / realme UI",
        ("Background activity and startup management are vendor-controlled.",
         "The settings provider may reject writes that work on stock Android."),
        ("Check the vendor startup manager before changing background restrictions.",),
        ("getprop ro.build.version.opporom",),
        ""),
    ManufacturerProfile(
        "motorola", "Motorola",
        ("motorola", "moto", "lenovo"),
        ("ro.mot.build.customerid", "ro.moto.build.version"),
        "My UX",
        ("Power management is close to stock; fewer vendor-specific restrictions apply.",),
        ("Standard Android diagnostics usually describe this device accurately.",),
        (),
        ""),
    ManufacturerProfile(
        "nothing", "Nothing",
        ("nothing",),
        ("ro.nothing.os.version",),
        "Nothing OS",
        ("The build is close to AOSP; most standard telemetry is available.",),
        ("Use standard Android screens as the reference.",),
        (),
        ""),
)

GENERIC = ManufacturerProfile(
    "generic", "Generic Android",
    (),
    (),
    "No OEM framework property recognised",
    ("No manufacturer-specific behaviour is assumed for this device.",),
    ("Treat the standard Android result as the reference and re-run diagnostics to confirm a "
     "finding before acting on it.",),
    (),
    "No adapter matched the reported manufacturer or brand.",
)
PROFILE_BY_ID = {p.id: p for p in PROFILES}


@dataclass
class ManufacturerIntelligence:
    profile: ManufacturerProfile
    matched_by: str = ""
    is_generic: bool = True
    adapter_id: str = "generic"
    adapter_name: str = ""
    oem_signals: dict[str, str] = field(default_factory=dict)
    conflicts: tuple[str, ...] = ()
    detected_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def id(self) -> str:
        return self.profile.id

    @property
    def name(self) -> str:
        return self.profile.name

    @property
    def restrictions(self) -> tuple[str, ...]:
        return self.profile.restrictions

    @property
    def guidance(self) -> tuple[str, ...]:
        return self.profile.guidance

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "matched_by": self.matched_by,
            "is_generic": self.is_generic,
            "adapter_id": self.adapter_id,
            "adapter_name": self.adapter_name,
            "conflicts": list(self.conflicts),
            "framework": self.profile.framework_label,
            "oem_signals": dict(self.oem_signals),
            "restrictions": list(self.restrictions),
            "guidance": list(self.guidance),
            "settings_and_tools": list(self.profile.settings_and_tools),
            "notes": self.profile.notes,
        }


def _brand_match(candidates: set[str]) -> ManufacturerProfile | None:
    """First profile whose documented key equals a reported manufacturer/brand value."""
    for profile in PROFILES:
        if candidates & set(profile.keys):
            return profile
    return None


def _property_matches(props: dict) -> list[tuple[ManufacturerProfile, tuple[str, ...]]]:
    """Profiles whose OEM framework properties are actually present on this build.

    Only keys listed in a profile count, and an empty value is not evidence. Keys that exist on
    every AOSP build are deliberately absent from the profiles, so a generic property cannot
    select a manufacturer.
    """
    matches: list[tuple[ManufacturerProfile, tuple[str, ...]]] = []
    for profile in PROFILES:
        present = tuple(key for key in profile.oem_props
                        if str(props.get(key) or "").strip())
        if present:
            matches.append((profile, present))
    return matches


def identify(info: Any = None, adapter: Any = None) -> ManufacturerIntelligence:
    """Resolve the manufacturer profile from the reported identity, OEM properties, adapter.

    Order of evidence: the device's own manufacturer/brand property, then its OEM framework
    properties, then the adapter the factory already selected. An adapter never overrides a
    successful brand match: it corroborates it, and any disagreement is recorded instead of
    silently choosing one side.
    """
    manufacturer = str(getattr(info, "manufacturer", "") or "")
    brand = str(getattr(info, "brand", "") or "")
    props = getattr(info, "props", None)
    props = props if isinstance(props, dict) else {}
    adapter_id = str(getattr(adapter, "adapter_id", "") or "")
    adapter_name = str(getattr(adapter, "manufacturer_name", "") or "")
    adapter_profile = PROFILE_BY_ID.get(adapter_id) if adapter_id else None

    candidates = {manufacturer.strip().lower(), brand.strip().lower()} - {"", "unknown"}
    prop_matches = _property_matches(props)
    property_profile = prop_matches[0][0] if prop_matches else None

    brand_profile = _brand_match(candidates)
    reasons: list[str] = []
    if brand_profile is not None:
        reasons.append("manufacturer/brand property")
        chosen = brand_profile
    elif property_profile is not None:
        reasons.append("OEM framework property")
        chosen = property_profile
    elif adapter_profile is not None:
        reasons.append(f"adapter:{adapter_id}")
        chosen = adapter_profile
    else:
        return _result(GENERIC, "no manufacturer evidence", adapter_id, adapter_name, props,
                       is_generic=True)

    conflicts: list[str] = []
    if property_profile is not None and property_profile is not chosen:
        conflicts.append(
            f"The brand selects {chosen.name} but OEM properties "
            f"({', '.join(prop_matches[0][1])}) indicate {property_profile.name}; the brand was "
            "trusted and both are reported.")
    if adapter_profile is not None and adapter_profile is chosen:
        if f"adapter:{adapter_id}" not in reasons:
            reasons.append(f"adapter:{adapter_id} agrees")
    elif adapter_profile is not None and adapter_profile is not chosen:
        conflicts.append(
            f"The adapter reports {adapter_profile.name}, which disagrees with "
            f"{chosen.name} from the device properties.")
    elif adapter_id and adapter_id != "generic" and adapter_profile is None:
        conflicts.append(f"The adapter id '{adapter_id}' has no matching manufacturer profile.")

    return _result(chosen, " + ".join(reasons), adapter_id, adapter_name, props,
                   is_generic=False, conflicts=tuple(conflicts))


def _result(profile: ManufacturerProfile, matched_by: str, adapter_id: str,
            adapter_name: str, props: dict, is_generic: bool,
            conflicts: tuple[str, ...] = ()) -> ManufacturerIntelligence:
    signals = {key: str(props[key]) for key in profile.oem_props
               if str(props.get(key) or "").strip()}
    return ManufacturerIntelligence(
        profile=profile, matched_by=matched_by, is_generic=is_generic,
        adapter_id=adapter_id or "generic",
        adapter_name=adapter_name or ("Generic Android" if is_generic else profile.name),
        oem_signals=signals, conflicts=conflicts)


__all__ = [
    "GENERIC",
    "PROFILES",
    "PROFILE_BY_ID",
    "ManufacturerIntelligence",
    "ManufacturerProfile",
    "identify",
]
