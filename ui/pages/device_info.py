"""Device information: software, hardware, capabilities and raw properties.

Every row states where it came from. Values the device does not report are shown as
'not reported' rather than a guess.
"""
from __future__ import annotations

from PySide6.QtWidgets import QTabWidget, QWidget

from core.device_profile import PROVENANCE_LABELS
from core.parsers import gpu_details
from ..widgets import Badge, Card, fill_table, fit_table, label, make_table, scrollable, vbox


class DeviceInfoPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.header = label("No device information yet", "h1")
        self.sub = label("Select a connected device; information is read-only.", "sub")
        self.badge = Badge("Not loaded", "muted")

        self.t_soft = make_table(["Property", "Value", "Source"])
        self.t_hard = make_table(["Property", "Value", "Source"])
        self.t_profile = make_table(["Field", "Value", "Provenance", "Source"])
        self.t_caps = make_table(["Category", "Capability", "Status", "Evidence"])
        self.t_settings = make_table(["Managed setting", "Current value", "Recommended", "State"])
        self.t_props = make_table(["System property", "Value"])
        fit_table(self.t_soft, stretch_col=1)
        fit_table(self.t_hard, stretch_col=1)
        fit_table(self.t_profile, stretch_col=3)
        fit_table(self.t_caps, stretch_col=3)
        fit_table(self.t_settings, stretch_col=0)
        fit_table(self.t_props, stretch_col=1)

        tabs = QTabWidget()
        tabs.addTab(self._wrap(self.t_soft, "Reported by the Android build (getprop)."), "Software")
        tabs.addTab(self._wrap(self.t_hard, "Hardware as reported by the device (never guessed)."), "Hardware")
        tabs.addTab(self._wrap(
            self.t_profile,
            "Structured profile. Every value states its provenance: observed, reported, inferred, "
            "unavailable (blocked by Android/OEM) or unknown (nothing collected)."),
            "Device profile")
        tabs.addTab(self._wrap(self.t_caps,
                               "Capabilities after capability probes. 'Not probed' means no probe has run."),
                    "Capabilities")
        tabs.addTab(self._wrap(
            self.t_settings,
            "Android settings this app manages. Current values are read from the device; changes are "
            "only made from the Optimization page, with a confirmation and a backup."),
            "System settings")
        tabs.addTab(self._wrap(self.t_props, "Every property this app read, exactly as returned."), "System properties")

        root = vbox(self.header, self.sub, self.badge, tabs, margins=(22, 20, 22, 22), spacing=12)
        self.setLayout(root)
        self._tabs = tabs

    @staticmethod
    def _wrap(table, note: str) -> QWidget:
        w = QWidget()
        lay = vbox(note if isinstance(note, QWidget) else label(note, "note"), table, spacing=8)
        w.setLayout(lay)
        return scrollable(w)

    def update(self, info, parsed: dict | None = None, adapter=None, probes: dict | None = None):
        if info is None:
            self.header.setText("No device information yet")
            self.sub.setText("Select a connected device; information is read-only.")
            self.badge.set_tone("muted", "Not loaded")
            return
        self.header.setText(info.display_title)
        bits = [info.android_version_display]
        if info.serial:
            bits.append(f"serial {info.serial}")
        if info.codename and info.codename != "unknown":
            bits.append(f"codename {info.codename}")
        if info.build_id:
            bits.append(info.build_id)
        self.sub.setText(" · ".join(bits))
        self.badge.set_tone("ok" if info.sdk_version else "warn",
                            f"API {info.sdk_version}" if info.sdk_version else "API unknown")

        props = info.props or {}
        soft = [
            ("Android version", info.android_version, "ro.build.version.release"),
            ("API level", info.sdk_version or "not reported", "ro.build.version.sdk"),
            ("Build display", info.build_id or "not reported", "ro.build.display.id"),
            ("Security patch", props.get("ro.build.version.security_patch") or "not reported",
             "ro.build.version.security_patch"),
            ("Build fingerprint", info.build_fingerprint or "not reported", "ro.build.fingerprint"),
            ("Android Go profile", "yes" if info.is_low_ram else "no", "ro.config.low_ram"),
            ("Bootloader locked", info.bootloader_locked or "not reported", "ro.boot.flash.locked"),
            ("Root", info.root_detail or "not reported", "su binary presence"),
            ("OEM framework", self._oem(props), "vendor properties"),
        ]
        fill_table(self.t_soft, soft)

        gpu = gpu_details(info.gpu_renderer or "")
        hard = [
            ("SoC (reported by device)", info.soc_model or "not reported",
             info.soc_source or "device properties"),
            ("SoC (vendor published)", info.soc_published or "not published for this device",
             info.soc_published_source or "not read from the device"),
            ("Hardware platform", info.hardware_platform or "not reported", "ro.board.platform / ro.hardware"),
            ("CPU ABI", info.cpu_architecture or "not reported", "ro.product.cpu.abi"),
            ("CPU cores (logical)", info.cpu_cores or "not reported", "nproc"),
            ("CPU detail", info.cpu_summary or "not reported", "/proc/cpuinfo"),
            ("GPU vendor", gpu["vendor"] or "not reported", "dumpsys SurfaceFlinger"),
            ("GPU renderer", gpu["device"] or "not exposed to the shell user",
             "dumpsys SurfaceFlinger (Android 12+ restricts this)"),
            ("Graphics API", ", ".join(gpu["apis"]) or "not reported", "dumpsys SurfaceFlinger"),
            ("GPU driver", gpu["driver"] or "not reported", "dumpsys SurfaceFlinger"),
            ("Data partition", f"{info.total_storage_bytes / 1024 ** 3:.1f} GB"
             if info.total_storage_bytes else "not readable", "df -k /data"),
            ("RAM total", f"{info.total_ram_bytes / 1024 ** 3:.2f} GB" if info.total_ram_bytes
             else "read in Live Monitor (/proc/meminfo)", "/proc/meminfo"),
        ]
        fill_table(self.t_hard, hard)
        if gpu["available"]:
            # The raw renderer line can be hundreds of characters: keep it in a tooltip only.
            renderer_item = self.t_hard.item(7, 1)
            if renderer_item is not None:
                renderer_item.setToolTip(gpu["raw"])

        caps = list(getattr(adapter, "capabilities", []) or [])
        if not caps:
            caps = list((parsed or {}).get("adapter").capabilities) if (parsed or {}).get("adapter") else []
        rows = [[c.category, c.name, c.status, c.details] for c in caps]
        fill_table(self.t_caps, rows or [["-", "No capabilities detected yet", "-", "Run diagnostics to probe"]])
        self.badge.set_tone("ok", getattr(adapter, "manufacturer_name", "") or "Generic Android")

        prop_rows = sorted((k, v or "(empty)") for k, v in props.items())
        fill_table(self.t_props, prop_rows)

    def set_intelligence(self, intelligence):
        """Show the structured profile and manufacturer detection from the last analysis."""
        profile = getattr(intelligence, "profile", None)
        if profile is not None and profile.fields:
            rows = []
            for section, items in profile.sections().items():
                for item in items:
                    rows.append([f"{section} · {item.label}", item.display,
                                 PROVENANCE_LABELS.get(item.provenance, item.provenance.name),
                                 item.source or "-"])
            fill_table(self.t_profile, rows)
            manufacturer = getattr(intelligence, "manufacturer", None)
            if manufacturer is not None:
                self.badge.set_tone("info", f"{manufacturer.name} · profile "
                                            f"{profile.coverage_pct}% readable")
        else:
            self.t_profile.setRowCount(0)

    def set_settings(self, values: dict, sdk_version: int = 0):
        """Show the current value of every setting this app knows how to change."""
        from core.tweaks import TWEAKS, UNSUPPORTED, tweak_safety

        rows = []
        for t in TWEAKS:
            unsupported = tweak_safety(t, sdk_version or None) == UNSUPPORTED
            for ns, key, rec, default in t.settings:
                current = (values or {}).get(f"{ns}/{key}")
                if unsupported:
                    state = "needs newer Android"
                else:
                    state = "already recommended" if current == rec else "change available"
                rows.append([f"{t.title}: {ns}/{key}",
                             "unset (null)" if current is None else current,
                             rec, state])
        fill_table(self.t_settings,
                   rows or [["-", "not read yet", "-", "Run diagnostics or open Optimization"]])

    @staticmethod
    def _oem(props: dict) -> str:
        checks = [
            ("Xiaomi HyperOS/MIUI", props.get("ro.miui.ui.version.name")),
            ("Nothing OS", props.get("ro.nothing.os.version")),
            ("One UI", props.get("ro.build.version.oneui")),
            ("ColorOS/OxygenOS/Realme UI", props.get("ro.build.version.opporom") or props.get("ro.rom.different.version")),
        ]
        found = [f"{name} {ver}" for name, ver in checks if ver]
        return "; ".join(found) or "no OEM framework property found"
