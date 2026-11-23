"""Manufacturer compatibility adapters."""
from .base import BaseAdapter, Capability
from .generic import GenericAndroidAdapter
from .xiaomi import XiaomiRedmiAdapter
from .samsung import SamsungAdapter
from .motorola import MotorolaAdapter
from .bbk import OnePlusOppoRealmeAdapter
from .google import GooglePixelAdapter
from .nothing import NothingAdapter
from .factory import get_adapter, register_adapter

__all__ = [
    "BaseAdapter",
    "Capability",
    "GenericAndroidAdapter",
    "XiaomiRedmiAdapter",
    "SamsungAdapter",
    "MotorolaAdapter",
    "OnePlusOppoRealmeAdapter",
    "GooglePixelAdapter",
    "NothingAdapter",
    "get_adapter",
    "register_adapter",
]
