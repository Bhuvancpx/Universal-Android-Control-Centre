"""Device health scoring for the dashboard. Pure Python: no Qt, no ADB.

The score is ``clamp(100 - sum(penalties), 0, 100)`` over the checks below.
A check that cannot be read contributes no penalty, so the score is only
reported when at least ``MIN_AVAILABLE`` of the four sensor checks could
actually be read. Below that the dashboard shows an em dash instead of a
number: "one reading was fine" is not evidence that the device is healthy.

Penalty thresholds are unchanged from the reviewed implementation. The only
adjustment is per-signal evaluation of the battery check: the previous code
fell back to ``level or 100`` / ``temp or 0``, so a device that reported
neither value scored a perfect battery.

States are deliberately four-way (pass / warn / fail / unavailable) so the
dashboard can show real information gaps rather than counting them as passing.
"""
from __future__ import annotations

from dataclasses import dataclass

from . import parsers as P

PASS, WARN, FAIL, UNAVAILABLE = "pass", "warn", "fail", "unavailable"

CHECK_KEYS = ("battery", "thermal", "memory", "storage", "link")
SCORED_KEYS = ("battery", "thermal", "memory", "storage")

# A score needs this many readable sensor checks (2 of 4).
MIN_AVAILABLE = 2

# ---------------------------------------------------------------- thresholds
BATT_LEVEL_OK, BATT_LEVEL_FAIR = 20, 10          # % charge
BATT_TEMP_OK, BATT_TEMP_WARN = 40.0, 45.0        # battery temperature, deg C
THERMAL_STATUS_OK, THERMAL_STATUS_WARN = 1, 2    # dumpsys thermalservice status
MEM_PSI_WARN, MEM_PSI_FAIL = 1.0, 5.0            # /proc/pressure/memory some avg10
STORAGE_FREE_OK, STORAGE_FREE_WARN = 0.20, 0.10  # free / total on /data

BATT_PEN_WARN, BATT_PEN_FAIL = 10, 25
THERMAL_PEN_WARN, THERMAL_PEN_FAIL = 12, 25
MEM_PEN_WARN, MEM_PEN_FAIL = 10, 20
STORAGE_PEN_WARN, STORAGE_PEN_FAIL = 10, 25


@dataclass(frozen=True)
class Check:
    """One row of the health card."""

    key: str
    state: str = UNAVAILABLE
    text: str = "—"
    penalty: int = 0
    available: bool = False


@dataclass(frozen=True)
class Health:
    """The full evaluation: score (None when not meaningful), rows and wording."""

    score: int | None
    checks: tuple[Check, ...]
    penalty: int
    verdict: str            # pill tone: success | warning | danger | muted
    verdict_text: str
    footer: str
    available: int

    def get(self, key: str) -> Check:
        for check in self.checks:
            if check.key == key:
                return check
        return Check(key)


# ------------------------------------------------------------------- checks
def battery_check(level: int | None, temp: float | None) -> Check:
    """Charge level and temperature are scored separately.

    A missing temperature no longer reads as a good temperature: the row says
    "Level only" and the verdict comes from the level alone.
    """
    lp = None if level is None else (0 if level >= BATT_LEVEL_OK else
                                     BATT_PEN_WARN if level >= BATT_LEVEL_FAIR else BATT_PEN_FAIL)
    tp = None if temp is None else (0 if temp <= BATT_TEMP_OK else
                                    BATT_PEN_WARN if temp <= BATT_TEMP_WARN else BATT_PEN_FAIL)
    if lp is None and tp is None:
        return Check("battery", UNAVAILABLE, "N/A")

    penalty = max(p for p in (lp, tp) if p is not None)
    state = FAIL if penalty >= BATT_PEN_FAIL else WARN if penalty else PASS
    if lp is None:
        text = {0: "Temp only", BATT_PEN_WARN: "Warm", BATT_PEN_FAIL: "Hot"}[penalty]
    elif tp is None:
        text = {0: "Level only", BATT_PEN_WARN: "Fair", BATT_PEN_FAIL: "Low"}[penalty]
    elif penalty == 0:
        text = "Good"
    elif penalty == BATT_PEN_WARN:
        text = "Fair"
    else:
        text = "Low" if lp == BATT_PEN_FAIL else "Hot"
    return Check("battery", state, text, penalty, True)


def thermal_check(status: int | None) -> Check:
    if status is None:
        return Check("thermal", UNAVAILABLE, "N/A")
    if status <= THERMAL_STATUS_OK:
        return Check("thermal", PASS, "Normal", 0, True)
    if status == THERMAL_STATUS_WARN:
        return Check("thermal", WARN, "Moderate", THERMAL_PEN_WARN, True)
    return Check("thermal", FAIL, P.THERMAL_NAMES.get(status, "High"), THERMAL_PEN_FAIL, True)


def memory_check(psi_some10: float | None) -> Check:
    if psi_some10 is None:
        return Check("memory", UNAVAILABLE, "N/A")
    if psi_some10 < MEM_PSI_WARN:
        return Check("memory", PASS, "Low", 0, True)
    if psi_some10 < MEM_PSI_FAIL:
        return Check("memory", WARN, "Moderate", MEM_PEN_WARN, True)
    return Check("memory", FAIL, "High", MEM_PEN_FAIL, True)


def storage_check(disk: tuple[int, int, int] | None) -> Check:
    if not disk or not disk[0]:
        return Check("storage", UNAVAILABLE, "N/A")
    free = disk[2] / disk[0]
    if free > STORAGE_FREE_OK:
        return Check("storage", PASS, "Healthy", 0, True)
    if free > STORAGE_FREE_WARN:
        return Check("storage", WARN, "Tight", STORAGE_PEN_WARN, True)
    return Check("storage", FAIL, "Low", STORAGE_PEN_FAIL, True)


def link_check(connected: bool) -> Check:
    """The ADB session is a fact, not a measurement; it never adds or removes points."""
    if not connected:
        return Check("link", UNAVAILABLE, "Offline")
    return Check("link", PASS, "Authorized", 0, False)


# ----------------------------------------------------------------- evaluate
def evaluate(sample: dict | None, connected: bool) -> Health:
    """Score the current sample. Never invents a value and never scores nothing."""
    if not connected:
        checks = tuple(Check(k, UNAVAILABLE, "—") for k in CHECK_KEYS)
        return Health(None, checks, 0, "muted", "Waiting for data",
                      "Waiting for the first device sample", 0)

    s = sample or {}
    checks = (
        battery_check(s.get("batt_level"), s.get("batt_temp")),
        thermal_check(s.get("thermal_status")),
        memory_check(s.get("psi_some10")),
        storage_check(s.get("disk")),
        link_check(True),
    )
    available = sum(1 for c in checks if c.available and c.state != UNAVAILABLE)
    penalty = sum(c.penalty for c in checks)
    score = max(0, min(100, 100 - penalty)) if available >= MIN_AVAILABLE else None

    passing = sum(1 for c in checks if c.state == PASS)
    warning = sum(1 for c in checks if c.state == WARN)
    failing = sum(1 for c in checks if c.state == FAIL)
    unknown = sum(1 for c in checks if c.state == UNAVAILABLE)

    if score is None:
        verdict, verdict_text = "muted", "Not enough data"
        summary = [f"{len(checks)} checks", f"{unknown} unavailable",
                   f"score needs {MIN_AVAILABLE} readable checks"]
    else:
        if failing:
            verdict, verdict_text = "danger", "Attention needed"
        elif warning:
            verdict, verdict_text = "warning", "Minor warnings"
        elif unknown:
            verdict, verdict_text = "muted", "Partial readings"
        else:
            verdict, verdict_text = "success", "All systems normal"
        summary = [f"{len(checks)} checks", f"{passing} passing"]
        if warning:
            summary.append(f"{warning} warning" + ("s" if warning != 1 else ""))
        if failing:
            summary.append(f"{failing} failing")
        if unknown:
            summary.append(f"{unknown} unavailable")

    return Health(score, checks, penalty, verdict, verdict_text,
                  "Live evaluation of the current sample · " + " · ".join(summary), available)
