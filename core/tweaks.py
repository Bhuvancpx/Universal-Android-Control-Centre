"""Registry of every modification the app can make. Nothing outside this file is ever written
to the phone (apart from per-app background restriction, see engine.py).
All entries run as the unprivileged adb 'shell' user - no root.

Every entry carries an explicit safety class so the UI never presents a change without saying
how risky it is:

  Safe        the change cannot damage data or break a service; one value is written
  Reversible  a normal Android setting is written and the previous value is backed up
  Advanced    behaviour-changing (network, background work); needs a confirmation dialog
  Unsupported the device/Android version does not meet the entry's requirements
  Restricted  Android/OEM denies the write (detected at run time, never assumed)

Nothing here is claimed to raise FPS or CPU speed. Each entry states what actually changes.
"""
from __future__ import annotations
from dataclasses import dataclass

SAFE = "Safe"
REVERSIBLE = "Reversible"
ADVANCED = "Advanced"
UNSUPPORTED = "Unsupported"
RESTRICTED = "Restricted"
SAFETY_LEVELS = (SAFE, REVERSIBLE, ADVANCED, UNSUPPORTED, RESTRICTED)


@dataclass(frozen=True)
class Tweak:
    id: str
    title: str
    category: str
    settings: tuple          # ((namespace, key, recommended, android_default_or_None), ...)
    purpose: str
    impact: str
    level: str = "Reversible ADB"
    one_click: bool = False  # included in the "one-click safe optimise"
    min_sdk: int = 0         # minimum Android SDK version required; 0 means any version
    safety: str = REVERSIBLE
    changes: str = ""        # exactly which key/value is written
    downside: str = ""       # what the user may notice afterwards
    verify: str = "each written key is read back and compared with the recommended value"


@dataclass(frozen=True)
class Action:
    id: str
    title: str
    script: str
    purpose: str
    note: str
    safety: str = ADVANCED


TWEAKS = (
    Tweak("anim_window", "Window animation scale 0.5x", "Responsiveness",
          (("global", "window_animation_scale", "0.5", "1.0"),),
          "Halves window open/close animation time.",
          "UI feels faster. Does not change CPU speed or real load time.",
          one_click=True, safety=SAFE,
          changes="global/window_animation_scale 1.0 -> 0.5 (or removes the override)",
          downside="Window open/close animations look faster or abrupt. No app data changes."),
    Tweak("anim_transition", "Transition animation scale 0.5x", "Responsiveness",
          (("global", "transition_animation_scale", "0.5", "1.0"),),
          "Halves screen-to-screen transition time.",
          "Quicker app navigation feel; zero cost.",
          one_click=True, safety=SAFE,
          changes="global/transition_animation_scale 1.0 -> 0.5",
          downside="Screen transitions animate for half as long. Nothing else changes."),
    Tweak("anim_animator", "Animator duration scale 0.5x", "Responsiveness",
          (("global", "animator_duration_scale", "0.5", "1.0"),),
          "Halves in-app animator durations.",
          "Snappier scrolling/menus. Some apps may look abrupt; set back to 1.0 if so.",
          one_click=True, safety=SAFE,
          changes="global/animator_duration_scale 1.0 -> 0.5",
          downside="In-app animations (menus, ripples) run at half duration; a few apps look abrupt."),
    Tweak("app_standby", "App Standby enabled", "Background activity",
          (("global", "app_standby_enabled", "1", "1"),),
          "Keeps Android's standby buckets active so rarely used apps are restricted.",
          "Only changes anything if standby had been switched off; otherwise no-op.",
          safety=REVERSIBLE, min_sdk=28,
          changes="global/app_standby_enabled -> 1",
          downside="Rarely used apps may sync less often in the background. Apps you open regularly are unaffected."),
    Tweak("adaptive_battery", "Adaptive Battery enabled", "Background activity",
          (("global", "adaptive_battery_management_enabled", "1", "1"),),
          "Learns usage and limits background work of unused apps.",
          "Less background drain and RAM use; no-op if already on.",
          safety=REVERSIBLE, min_sdk=28,
          changes="global/adaptive_battery_management_enabled -> 1",
          downside="Battery management may delay notifications from apps you rarely open."),
    Tweak("private_dns", "Private DNS (Cloudflare, DoT)", "Network",
          (("global", "private_dns_mode", "hostname", "opportunistic"),
           ("global", "private_dns_specifier", "one.one.one.one", None)),
          "Encrypted DNS to 1.1.1.1; helps if your ISP resolver is slow or unreliable.",
          "Can speed up name lookups. It does NOT lower in-game ping or change the route to servers.",
          safety=ADVANCED, min_sdk=28,
          changes="global/private_dns_mode -> hostname, global/private_dns_specifier -> one.one.one.one",
          downside="If 1.1.1.1 is unreachable, app name lookups can fail until you press Revert. "
                   "Captive-portal logins (hotel/airport Wi-Fi) may need this switched back first."),
)

ACTIONS = (
    Action("trim_cached", "Trim cached background processes", "am kill-all",
           "Kills only cached (not foreground / not running services) processes to free RAM now.",
           "Android restarts what it needs; those apps cold-start next time. Nothing is lost "
           "and no setting is changed, so there is nothing to roll back.", SAFE),
    Action("dexopt", "Run background dexopt now", "cmd package bg-dexopt-job",
           "Compiles pending apps ahead of time so they launch faster.",
           "Uses CPU/battery for a few minutes. Best done while charging.", ADVANCED),
    Action("trim_storage", "Run storage maintenance (TRIM)", "sm idle-maint run",
           "Triggers TRIM/idle maintenance so flash storage keeps its write speed.",
           "Run while charging. Effect is modest with plenty of free space.", SAFE),
)

TWEAK_BY_ID = {t.id: t for t in TWEAKS}
ACTION_BY_ID = {a.id: a for a in ACTIONS}

ONE_CLICK_TWEAKS = tuple(t for t in TWEAKS if t.one_click)


def tweak_safety(t: Tweak, sdk_version: int | None = None) -> str:
    """Effective safety class for a concrete device.

    Unsupported is decided from the Android version requirement; Restricted can only be
    learned by actually running the write, so it is never guessed here.
    """
    if sdk_version and t.min_sdk and sdk_version < t.min_sdk:
        return UNSUPPORTED
    return t.safety


def safety_reason(t: Tweak, sdk_version: int | None = None) -> str:
    """Short human sentence explaining the effective safety class."""
    if sdk_version and t.min_sdk and sdk_version < t.min_sdk:
        return f"Requires Android API {t.min_sdk} (this device reports API {sdk_version})"
    if t.safety == SAFE:
        return "Only writes an animation/auxiliary setting. Nothing can break."
    if t.safety == ADVANCED:
        return "Changes network or background behaviour - read the downside and confirm."
    return "Writes one Android setting; the previous value is backed up and can be reverted."


def describe_change(t: Tweak) -> str:
    """The exact keys touched, for the confirmation dialog and the report."""
    if t.changes:
        return t.changes
    return "; ".join(f"{ns}/{k}: {rec}" for ns, k, rec, _ in t.settings)
