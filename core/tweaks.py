"""Registry of every modification the app can make. Nothing outside this file is ever written
to the phone (apart from per-app background restriction and the gaming session, see engine.py).
All entries run as the unprivileged adb 'shell' user - no root."""
from __future__ import annotations
from dataclasses import dataclass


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


@dataclass(frozen=True)
class Action:
    id: str
    title: str
    script: str
    purpose: str
    note: str


TWEAKS = (
    Tweak("anim_window", "Window animation scale 0.5x", "Responsiveness",
          (("global", "window_animation_scale", "0.5", "1.0"),),
          "Halves window open/close animation time.",
          "UI feels faster. Does not change CPU speed or real load time.", one_click=True),
    Tweak("anim_transition", "Transition animation scale 0.5x", "Responsiveness",
          (("global", "transition_animation_scale", "0.5", "1.0"),),
          "Halves screen-to-screen transition time.",
          "Quicker app navigation feel; zero cost.", one_click=True),
    Tweak("anim_animator", "Animator duration scale 0.5x", "Responsiveness",
          (("global", "animator_duration_scale", "0.5", "1.0"),),
          "Halves in-app animator durations.",
          "Snappier scrolling/menus. Some apps may look abrupt; set back to 1.0 if so.", one_click=True),
    Tweak("app_standby", "App Standby enabled", "Background activity",
          (("global", "app_standby_enabled", "1", "1"),),
          "Keeps Android's standby buckets active so rarely used apps are restricted.",
          "Only changes anything if standby had been switched off; otherwise no-op.", one_click=True),
    Tweak("adaptive_battery", "Adaptive Battery enabled", "Background activity",
          (("global", "adaptive_battery_management_enabled", "1", "1"),),
          "Learns usage and limits background work of unused apps.",
          "Less background drain and RAM use; no-op if already on.", one_click=True),
    Tweak("private_dns", "Private DNS (Cloudflare, DoT)", "Network",
          (("global", "private_dns_mode", "hostname", "opportunistic"),
           ("global", "private_dns_specifier", "one.one.one.one", None)),
          "Encrypted DNS to 1.1.1.1; helps if your ISP resolver is slow or unreliable.",
          "Can speed up name lookups. It does NOT lower in-game ping or change the route to servers."),
)

ACTIONS = (
    Action("trim_cached", "Trim cached background processes", "am kill-all",
           "Kills only cached (not foreground / not running services) processes to free RAM now.",
           "Android restarts what it needs; those apps cold-start next time. Not reversible, nothing is lost."),
    Action("dexopt", "Run background dexopt now", "cmd package bg-dexopt-job",
           "Compiles pending apps ahead of time so they launch faster.",
           "Uses CPU/battery for a few minutes. Best done while charging."),
    Action("trim_storage", "Run storage maintenance (TRIM)", "sm idle-maint run",
           "Triggers TRIM/idle maintenance so flash storage keeps its write speed.",
           "Run while charging. Effect is modest with ~20 GB free."),
)

TWEAK_BY_ID = {t.id: t for t in TWEAKS}
