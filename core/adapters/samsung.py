"""Samsung OneUI compatibility adapter."""
from __future__ import annotations
from .base import BaseAdapter, Capability, STATUS_NOT_DETECTED, STATUS_REPORTED


class SamsungAdapter(BaseAdapter):
    adapter_id = "samsung"
    manufacturer_name = "Samsung"

    def detect_capabilities(self) -> list[Capability]:
        caps = super().detect_capabilities()
        props = self.device.props

        # 1. One UI version. ro.build.version.oneui is 5 digits (e.g. 60100 -> 6.1); the older
        #    ro.build.version.sep is 6 digits (e.g. 150000 -> One UI 6.0, i.e. SEP major - 9).
        oneui = props.get("ro.build.version.oneui", "").strip()
        sep = props.get("ro.build.version.sep", "").strip()
        code = oneui or sep
        ver_str = None
        if code.isdigit():
            v = int(code)
            if oneui and v < 100000:
                ver_str = f"One UI {v // 10000}.{(v % 10000) // 100}"
            elif v >= 100000 and v // 10000 - 9 > 0:
                ver_str = f"One UI {v // 10000 - 9}.{(v % 10000) // 100}"
        if code:
            caps.append(Capability("OEM Framework", ver_str or f"One UI (build code {code})", STATUS_REPORTED,
                                   f"{'ro.build.version.oneui' if oneui else 'ro.build.version.sep'}={code}"))
        else:
            caps.append(Capability("OEM Framework", "Samsung build (no One UI property)", STATUS_NOT_DETECTED,
                                   "ro.build.version.oneui / sep not set"))

        # 2. Knox Warranty Status
        warranty = props.get("ro.boot.warranty_bit", "").strip()
        if warranty == "0":
            caps.append(Capability("Security", "Samsung Knox", "Valid (0x0)", "Knox container and warranty bit intact"))
        elif warranty == "1":
            caps.append(Capability("Security", "Samsung Knox", "Tripped (0x1)", "Knox warranty bit has been tripped (custom binary/root)"))
        else:
            caps.append(Capability("Security", "Samsung Knox", "Not Reported", "Warranty bit not exposed via getprop"))

        self.capabilities = caps
        return caps

    def get_display_badge(self) -> str:
        oneui = self.device.props.get("ro.build.version.oneui", "")
        return f"Samsung Adapter {'(OneUI)' if oneui else ''}".strip()
