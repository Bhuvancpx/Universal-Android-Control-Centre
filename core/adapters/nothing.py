"""Nothing OS compatibility adapter."""
from __future__ import annotations
from .base import BaseAdapter, Capability, STATUS_NOT_DETECTED, STATUS_REPORTED


class NothingAdapter(BaseAdapter):
    adapter_id = "nothing"
    manufacturer_name = "Nothing"

    def detect_capabilities(self) -> list[Capability]:
        caps = super().detect_capabilities()
        props = self.device.props

        nos_ver = props.get("ro.nothing.os.version", "").strip() or props.get("ro.build.version.nos", "").strip()
        caps.append(Capability("OEM Framework", f"Nothing OS {nos_ver}".strip(), STATUS_REPORTED if nos_ver else STATUS_NOT_DETECTED,
                               f"Nothing OS property: {nos_ver}" if nos_ver else f"Nothing device ({self.device.model}); no Nothing OS version property found"))

        self.capabilities = caps
        return caps
