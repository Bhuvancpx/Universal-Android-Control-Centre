"""Vendor-published specifications for known devices. These are NOT read from the phone: the UI shows
them separately and labelled with their source. A device is only matched by manufacturer + codename."""
from __future__ import annotations

# (manufacturer, codename) -> (published SoC marketing name, source)
PUBLISHED_SOC = {
    ("xiaomi", "serenity"): ("Unisoc T7250", "Xiaomi published specifications for Redmi A5 (mi.com)"),
}


def published_soc(manufacturer: str, codename: str):
    return PUBLISHED_SOC.get(((manufacturer or "").strip().lower(), (codename or "").strip().lower()))
