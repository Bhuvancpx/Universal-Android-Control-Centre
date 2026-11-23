"""Motorola / Lenovo compatibility adapter."""
from __future__ import annotations
from .base import BaseAdapter, Capability, STATUS_NOT_DETECTED, STATUS_REPORTED


class MotorolaAdapter(BaseAdapter):
    adapter_id = "motorola"
    manufacturer_name = "Motorola"

    def detect_capabilities(self) -> list[Capability]:
        caps = super().detect_capabilities()
        props = self.device.props

        moto_build = props.get("ro.mot.build.version.sdk_int", "") or props.get("ro.vendor.build.version.incremental", "")
        caps.append(Capability("OEM Framework", "Motorola MyUX / Hello UI", STATUS_REPORTED if moto_build else STATUS_NOT_DETECTED,
                               f"Motorola build property: {moto_build}" if moto_build else "No Motorola build property found"))

        self.capabilities = caps
        return caps
