"""Xiaomi / Redmi / POCO compatibility adapter."""
from __future__ import annotations
from .base import (BaseAdapter, Capability, STATUS_NOT_DETECTED, STATUS_NOT_PROBED, STATUS_REPORTED,
                   STATUS_UNAVAILABLE, STATUS_VERIFIED)


class XiaomiRedmiAdapter(BaseAdapter):
    adapter_id = "xiaomi"
    manufacturer_name = "Xiaomi / Redmi"

    def detect_capabilities(self) -> list[Capability]:
        caps = super().detect_capabilities()
        props, d = self.device.props, self.device

        # 1. HyperOS / MIUI / Go: read from build properties (evidence, not a functional test)
        miui_ver = props.get("ro.miui.ui.version.name", "").strip()
        miui_code = props.get("ro.miui.ui.version.code", "").strip()
        if miui_ver:
            flavor = "Xiaomi HyperOS" if miui_ver.startswith("V8") else f"MIUI {miui_ver}"
            caps.append(Capability("OEM Framework", flavor, STATUS_REPORTED,
                                   f"ro.miui.ui.version.name={miui_ver} (code {miui_code or 'n/a'})"))
        elif d.is_low_ram:
            caps.append(Capability("OEM Framework", "Xiaomi Android Go Edition", STATUS_REPORTED,
                                   "ro.config.low_ram=true on a Xiaomi device; no MIUI/HyperOS version property found"))
        else:
            caps.append(Capability("OEM Framework", "Xiaomi build (no MIUI/HyperOS property)", STATUS_NOT_DETECTED,
                                   "ro.miui.ui.version.name is not set"))

        # 2. Hardware platform exactly as the device reports it; the vendor-published chip is separate
        caps.append(Capability("Hardware Platform", d.soc_model, STATUS_REPORTED,
                               f"Source: {d.soc_source or 'device properties'}; platform identifier: {d.hardware_platform}"))
        if d.soc_published:
            caps.append(Capability("Hardware Platform", f"Vendor-published SoC: {d.soc_published}", "Not read from device",
                                   f"{d.soc_published_source}. Shown for reference only; the device did not report this name."))

        # 3. Speaker cleaning: no hardware interface is ever assumed. The only thing that can be
        #    tested is whether a media player exists to play a software tone.
        wav, vol = self.probes.get("resolve_wav"), self.probes.get("media_volume")
        if wav is None:
            status, why = STATUS_NOT_PROBED, "Run the device probe to check whether a media player is available."
        elif wav.ok:
            status = "Software tone playback possible"
            why = "A media player app can open audio files (resolve_wav probe)."
            if vol is not None and not vol.ok:
                why += " Volume could not be read, so set it manually."
        else:
            status, why = STATUS_UNAVAILABLE, f"No app found that can play audio files ({wav.status})."
        caps.append(Capability("Acoustic Cleaning", "Speaker Dust/Water Ejection", status,
                               "No hardware speaker-cleaning interface was probed or assumed. " + why +
                               " Tones are not guaranteed to remove dust or water."))
        self.capabilities = caps
        return caps

    def get_display_badge(self) -> str:
        if self.device.is_low_ram:
            return f"Redmi Go Adapter ({self.device.soc_model})"
        return f"Xiaomi / Redmi Adapter ({self.device.soc_model})"
