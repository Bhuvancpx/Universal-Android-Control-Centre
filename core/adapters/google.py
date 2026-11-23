"""Google Pixel compatibility adapter."""
from __future__ import annotations
from .base import BaseAdapter, Capability, STATUS_NOT_DETECTED, STATUS_REPORTED


class GooglePixelAdapter(BaseAdapter):
    adapter_id = "google"
    manufacturer_name = "Google Pixel"

    def detect_capabilities(self) -> list[Capability]:
        caps = super().detect_capabilities()
        platform = self.device.hardware_platform.lower()

        is_tensor = any(t in platform for t in ("gs101", "gs201", "zuma", "zumapro", "tensor"))
        caps.append(Capability("Hardware Platform", self.device.soc_model, STATUS_REPORTED,
                               f"Platform identifier {self.device.hardware_platform}" + (" (Tensor family)" if is_tensor else "")))
        caps.append(Capability("OEM Framework", "Pixel build", STATUS_REPORTED,
                               f"Build {self.device.build_id}"))

        self.capabilities = caps
        return caps

    def get_display_badge(self) -> str:
        return f"Google Pixel ({self.device.model})"
