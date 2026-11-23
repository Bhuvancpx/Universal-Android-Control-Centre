"""Adapter registry and resolution factory."""
from __future__ import annotations
from typing import TYPE_CHECKING
from .base import BaseAdapter
from .generic import GenericAndroidAdapter
from .xiaomi import XiaomiRedmiAdapter
from .samsung import SamsungAdapter
from .motorola import MotorolaAdapter
from .bbk import OnePlusOppoRealmeAdapter
from .google import GooglePixelAdapter
from .nothing import NothingAdapter

if TYPE_CHECKING:
    from ..device import DeviceInfo
    from ..adb import Adb

_REGISTRY: list[tuple[set[str], type[BaseAdapter]]] = [
    ({"xiaomi", "redmi", "poco"}, XiaomiRedmiAdapter),
    ({"samsung"}, SamsungAdapter),
    ({"google"}, GooglePixelAdapter),
    ({"oneplus", "oppo", "realme"}, OnePlusOppoRealmeAdapter),
    ({"motorola", "moto", "lenovo"}, MotorolaAdapter),
    ({"nothing"}, NothingAdapter),
]


def register_adapter(identifiers: set[str], adapter_cls: type[BaseAdapter]) -> None:
    """Register or override an adapter for specific manufacturer/brand keys."""
    _REGISTRY.insert(0, ({k.lower() for k in identifiers}, adapter_cls))


def get_adapter(device: DeviceInfo, adb: Adb | None = None, probes: dict | None = None) -> BaseAdapter:
    """Resolve the appropriate adapter for the detected device."""
    mfg = (device.manufacturer or "").lower()
    brand = (device.brand or "").lower()

    for keys, cls in _REGISTRY:
        if mfg in keys or brand in keys:
            adapter = cls(device, adb, probes)
            adapter.detect_capabilities()
            return adapter

    # Fallback to universal generic adapter
    generic = GenericAndroidAdapter(device, adb, probes)
    generic.detect_capabilities()
    return generic
