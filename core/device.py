"""Universal device detection and hardware profiling."""
from __future__ import annotations
import re
from dataclasses import dataclass, field


def _validate_props(props: dict) -> dict:
    """Ensure all property values are strings, as Android getprop returns.

    Android properties are always strings. This helper normalizes the props dict
    so downstream code can safely call .get() expecting string returns. Non-string
    values are converted to str; missing keys are handled by callers via .get() with
    default values.
    """
    if not isinstance(props, dict):
        return {}
    return {k: str(v) if v is not None else "" for k, v in props.items()}


@dataclass
class DeviceInfo:
    serial: str = ""
    manufacturer: str = "Unknown"
    brand: str = "Unknown"
    model: str = "Android Device"
    codename: str = "unknown"
    android_version: str = "Unknown"
    sdk_version: int = 0
    build_fingerprint: str = ""
    build_id: str = ""
    hardware_platform: str = "Unknown"
    soc_model: str = "Unknown"
    soc_source: str = ""            # where soc_model came from: ro.soc.model | codename-map | raw-identifier
    soc_published: str = ""         # vendor-published chip name (NOT read from the device)
    soc_published_source: str = ""
    cpu_architecture: str = "Unknown"
    cpu_cores: int = 1
    cpu_summary: str = ""
    gpu_renderer: str = ""
    display_resolution: str = ""     # "720x1600" as reported by `wm size`
    display_density: int = 0         # dpi as reported by `wm density`
    total_ram_bytes: int = 0
    total_storage_bytes: int = 0
    is_low_ram: bool = False
    is_root: bool = False
    root_detail: str = "Unrooted"
    bootloader_locked: str = "Unknown"
    props: dict = field(default_factory=dict)

    def __post_init__(self):
        # Normalize props to ensure all values are strings
        object.__setattr__(self, 'props', _validate_props(self.props))

    @property
    def display_title(self) -> str:
        """Readable device name: "Redmi A5", not "Redmi Redmi A5" and not just "Redmi"."""
        brand = self.brand if self.brand and self.brand.lower() != "unknown" else self.manufacturer
        brand = brand if brand and brand.lower() != "unknown" else ""
        model = self.model if self.model and self.model.lower() != "unknown" else ""
        if model and brand and model.lower().startswith(brand.lower()):
            return model
        return " ".join(p for p in (brand.title() if brand else "", model) if p) or "Android Device"

    @property
    def android_version_display(self) -> str:
        go_suffix = " Go Edition" if self.is_low_ram else ""
        sdk_str = f" (API {self.sdk_version})" if self.sdk_version else ""
        return f"Android {self.android_version}{go_suffix}{sdk_str}"


@dataclass
class SocInfo:
    platform: str
    name: str
    source: str     # "ro.soc.model" (authoritative) | "codename-map" (family lookup) | "raw-identifier" (as reported)


def identify_soc(props: dict, cpuinfo_lines: list[str], dt: str = "") -> tuple[str, str]:
    s = identify_soc_detail(props, cpuinfo_lines, dt)
    return s.platform, s.name


def identify_soc_detail(props: dict, cpuinfo_lines: list[str], dt: str = "") -> SocInfo:
    """Identify the SoC from what the device reports, without guessing.

    Order: ro.soc.model (authoritative, Android 12+) -> family codename tables where the codename maps
    to one product line -> the raw identifiers exactly as reported. Shared codenames (e.g. Unisoc
    ums9230, used by several different marketing chips) are NEVER turned into a marketing name."""
    platform = props.get("ro.board.platform", "").strip().lower()
    hardware = props.get("ro.hardware", "").strip().lower()
    soc_mfg = props.get("ro.soc.manufacturer", "").strip()
    soc_model = props.get("ro.soc.model", "").strip()
    cpu_hardware = ""
    for line in cpuinfo_lines:
        if "Hardware" in line and ":" in line:
            cpu_hardware = line.split(":", 1)[1].strip().lower()
            break

    # 1. Direct SoC properties (Android 12+)
    if soc_model:
        mfg = soc_mfg or "SoC"
        return SocInfo(platform or hardware or "unknown", f"{mfg} {soc_model}".strip(), "ro.soc.model")

    all_tokens = f"{platform} {hardware} {cpu_hardware} {props.get('ro.product.board', '').lower()} {dt.lower()}"

    # 2. Unisoc / Spreadtrum. Codenames such as ums9230 are shared by several marketing chips, so only
    #    the device-reported codename is shown; the marketing name must come from ro.soc.model (above).
    if re.search(r"\b(ums\d+\w*|sc\d{4}\w*|sp\d{4}\w*)|sprd|unisoc|spreadtrum", all_tokens):
        m = re.search(r"\b(ums\d+\w*|sc\d{4}\w*)", all_tokens)
        code = (m.group(1) if m else (platform or hardware or cpu_hardware)).lower()
        return SocInfo(code, f"Unisoc {code} (codename reported by device; marketing name not reported)", "raw-identifier")

    # 3. MediaTek check
    if platform.startswith("mt") or hardware.startswith("mt") or "mediatek" in all_tokens:
        mt_map = {
            "mt6765": "MediaTek Helio G35/P35 (MT6765)",
            "mt6768": "MediaTek Helio G85/G80 (MT6768)",
            "mt6769": "MediaTek Helio G85/G88 (MT6769)",
            "mt6789": "MediaTek Helio G99 (MT6789)",
            "mt6762": "MediaTek Helio P22/G25 (MT6762)",
            "mt6833": "MediaTek Dimensity 700 / 6020 (MT6833)",
            "mt6877": "MediaTek Dimensity 900 / 1080 (MT6877)",
            "mt6893": "MediaTek Dimensity 1200 (MT6893)",
            "mt6983": "MediaTek Dimensity 9000 (MT6983)",
            "mt6989": "MediaTek Dimensity 9300 (MT6989)",
        }
        for code, label in mt_map.items():
            if code in all_tokens:
                return SocInfo(code, label, "codename-map")
        target = platform or hardware or "mediatek"
        return SocInfo(target, f"MediaTek {target.upper()}", "raw-identifier")

    # 4. Qualcomm Snapdragon check
    if platform.startswith("sm") or platform.startswith("qcom") or hardware.startswith("qcom") or "qualcomm" in all_tokens:
        qc_map = {
            "sm8650": "Qualcomm Snapdragon 8 Gen 3 (SM8650)",
            "sm8550": "Qualcomm Snapdragon 8 Gen 2 (SM8550)",
            "sm8450": "Qualcomm Snapdragon 8 Gen 1 (SM8450)",
            "sm8350": "Qualcomm Snapdragon 888 (SM8350)",
            "sm8250": "Qualcomm Snapdragon 865 (SM8250)",
            "sm8150": "Qualcomm Snapdragon 855 (SM8150)",
            "sm7475": "Qualcomm Snapdragon 7+ Gen 2 (SM7475)",
            "sm7325": "Qualcomm Snapdragon 778G (SM7325)",
            "sm6375": "Qualcomm Snapdragon 695 5G (SM6375)",
            "sm6225": "Qualcomm Snapdragon 680 (SM6225)",
            "sm4375": "Qualcomm Snapdragon 4 Gen 1 (SM4375)",
            "sm4450": "Qualcomm Snapdragon 4 Gen 2 (SM4450)",
        }
        for code, label in qc_map.items():
            if code in all_tokens:
                return SocInfo(code, label, "codename-map")
        target = platform or hardware or "qcom"
        return SocInfo(target, f"Qualcomm Snapdragon ({target})", "raw-identifier")

    # 5. Samsung Exynos check
    if platform.startswith("exynos") or hardware.startswith("exynos") or platform.startswith("universal"):
        return SocInfo(platform, f"Samsung Exynos ({platform})", "raw-identifier")

    # 6. Google Tensor check
    if platform in ("gs101", "gs201", "zuma", "zumapro"):
        tensor_map = {
            "gs101": "Google Tensor G1",
            "gs201": "Google Tensor G2",
            "zuma": "Google Tensor G3",
            "zumapro": "Google Tensor G4",
        }
        return SocInfo(platform, tensor_map.get(platform, f"Google Tensor ({platform})"), "codename-map")

    # Generic fallback: return exact reported strings without speculation
    detected_platform = platform or hardware or cpu_hardware or "Unknown Platform"
    return SocInfo(detected_platform, detected_platform, "raw-identifier")
