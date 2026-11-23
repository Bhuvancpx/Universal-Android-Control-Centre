"""Minimal stand-in for PySide6 so the UI layer can be import/logic-tested on machines without Qt
(CI, sandboxes). It checks name resolution and update paths only; it is NOT a rendering test."""
import sys, types


class _Meta(type):
    def __getattr__(cls, n):
        if n.startswith("__"):
            raise AttributeError(n)
        return D()


class D(metaclass=_Meta):
    def __init__(self, *a, **k): pass
    def __getattr__(self, n):
        if n.startswith("__"):
            raise AttributeError(n)
        return D()
    def __call__(self, *a, **k): return D()
    def __iter__(self): return iter(())
    def __getitem__(self, i): return D()
    def __or__(self, o): return D()
    __ror__ = __or__
    def __bool__(self): return True
    def __int__(self): return 0
    def __index__(self): return 0
    def __len__(self): return 0
    def __float__(self): return 0.0
    def __str__(self): return ""
    def __add__(self, o): return self
    def __radd__(self, o): return o


class _Mod(types.ModuleType):
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        if name == "Slot":
            return lambda *a, **k: (lambda f: f)
        cls = type(name, (D,), {})
        setattr(self, name, cls)
        return cls


def install():
    for n in ("PySide6", "PySide6.QtCore", "PySide6.QtGui", "PySide6.QtWidgets"):
        sys.modules[n] = _Mod(n)
