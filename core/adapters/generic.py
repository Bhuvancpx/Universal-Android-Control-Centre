"""Generic Android compatibility adapter for any AOSP / standard Android device."""
from __future__ import annotations
from .base import BaseAdapter, Capability, STATUS_NOT_DETECTED, STATUS_REPORTED


class GenericAndroidAdapter(BaseAdapter):
    adapter_id = "generic"
    manufacturer_name = "Generic Android"

    def detect_capabilities(self) -> list[Capability]:
        caps = super().detect_capabilities()
        caps.append(Capability("OEM Extensions", "No OEM extension recognised", STATUS_NOT_DETECTED,
                               "No manufacturer-specific properties known to this app were found (this does not prove stock Android)"))
        self.capabilities = caps
        return caps
