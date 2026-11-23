"""OnePlus / OPPO / Realme (ColorOS / OxygenOS / RealmeUI) compatibility adapter."""
from __future__ import annotations
from .base import BaseAdapter, Capability, STATUS_NOT_DETECTED, STATUS_REPORTED


class OnePlusOppoRealmeAdapter(BaseAdapter):
    adapter_id = "bbk"
    manufacturer_name = "OnePlus / OPPO / Realme"

    def detect_capabilities(self) -> list[Capability]:
        caps = super().detect_capabilities()
        props = self.device.props

        coloros = props.get("ro.build.version.opporom", "").strip() or props.get("ro.rom.different.version", "").strip()
        brand = self.device.brand.lower()
        if coloros:
            ui_name = "OxygenOS" if "oneplus" in brand else ("Realme UI" if "realme" in brand else "ColorOS")
            caps.append(Capability("OEM Framework", f"{ui_name} ({coloros})", STATUS_REPORTED,
                                   f"OEM version property: {coloros}"))
        else:
            caps.append(Capability("OEM Framework", f"{self.device.brand.title()} Firmware", STATUS_NOT_DETECTED,
                                   "No ColorOS/OxygenOS/Realme UI version property found"))

        self.capabilities = caps
        return caps
