"""Read-only capability probes. Nothing is reported as available unless the matching command was
actually run on the connected device and produced valid output. Each probe is classified:

  ok           the command ran and returned the expected kind of data
  restricted   Android/SELinux denied access (permission / not allowed)
  unavailable  the tool, file or service does not exist on this device
  failed       it ran but returned nothing usable

Probes only read; the only thing written is a throw-away folder under /data/local/tmp that is
removed in the same command (tmp_write)."""
from __future__ import annotations
import re
from dataclasses import dataclass

OK, RESTRICTED, UNAVAILABLE, FAILED = "ok", "restricted", "unavailable", "failed"

# (name, command, regex the output must match)
PROBES = [
    ("uid", "id", r"uid=\d+"),
    ("proc_stat", "cat /proc/stat", r"cpu\s+\d+"),
    ("meminfo", "cat /proc/meminfo", r"MemTotal"),
    ("settings_get", "sh -c 'settings get global window_animation_scale'", r"\S"),
    ("appops", "cmd appops get com.android.shell RUN_ANY_IN_BACKGROUND", r"RUN_ANY_IN_BACKGROUND|No operations"),
    ("cpufreq", "cat /sys/devices/system/cpu/cpufreq/policy0/scaling_cur_freq", r"^\d+"),
    ("thermal_zone", "cat /sys/class/thermal/thermal_zone0/temp", r"\d"),
    ("batt_current", "cat /sys/class/power_supply/battery/current_now", r"^-?\d+"),
    ("psi", "cat /proc/pressure/memory", r"some"),
    ("zram", "cat /sys/block/zram0/disksize", r"^\d+"),
    ("battery_dump", "dumpsys battery", r"level"),
    ("thermalservice", "sh -c 'dumpsys thermalservice | head -n 3'", r"\S"),
    ("gpu_string", "sh -c 'dumpsys SurfaceFlinger | grep -m1 GLES'", r"GLES"),
    ("find_stat", "sh -c \"find /system/bin -maxdepth 1 -name sh -exec stat -c '%s|%Y|%n' {} +\"", r"\d+\|\d+\|/system/bin/sh"),
    ("sdcard", "sh -c 'ls /storage/emulated/0 >/dev/null && echo listed'", r"listed"),
    ("md5sum", "sh -c 'echo x | md5sum'", r"[0-9a-f]{32}"),
    ("date_epoch", "date +%s", r"^\d{9,}"),
    ("dd", "sh -c 'dd if=/dev/zero of=/dev/null bs=1k count=1 2>&1'", r"copied|records|bytes"),
    ("tmp_write", "sh -c 'mkdir -p /data/local/tmp/rac_probe && echo ok > /data/local/tmp/rac_probe/x && cat /data/local/tmp/rac_probe/x; rm -rf /data/local/tmp/rac_probe'", r"^ok"),
    ("media_volume", "media volume --stream 3 --get", r"volume is \d+"),
    ("audio_flinger", "sh -c 'dumpsys media.audio_flinger | head -n 3'", r"\S"),
    ("audio_policy", "sh -c 'dumpsys media.audio_policy | head -n 3'", r"\S"),
    ("bt_dump", "sh -c 'dumpsys bluetooth_manager | head -n 3'", r"\S"),
    ("logcat", "logcat -d -t 1", r"\S"),
    ("ip_route", "ip route", r"\S"),
    ("ping", "ping -c 1 -W 1 127.0.0.1", r"1 (packets )?received|bytes from"),
    ("resolve_wav", "cmd package resolve-activity --brief -a android.intent.action.VIEW -t audio/wav", r"/"),
    ("resolve_record", "cmd package resolve-activity --brief -a android.provider.MediaStore.RECORD_SOUND", r"/"),
]

_FUNC = r'''t() { n=$1; shift; o=$("$@" 2>&1 </dev/null); rc=$?; o=$(printf '%s' "$o" | head -n 3 | tr '\n' ' ' | cut -c1-160); echo "@@$n|$rc|$o"; }'''
PROBE_SCRIPT = _FUNC + "\n" + "\n".join(f"t {n} {cmd}" for n, cmd, _ in PROBES)

_RESTRICTED = re.compile(r"permission denied|operation not permitted|not allowed|securityexception|avc:", re.I)
_UNAVAILABLE = re.compile(r"not found|no such file|can't find service|unknown command|inaccessible|no service|does not exist|failed to", re.I)
_VALIDATORS = {n: re.compile(v) for n, _, v in PROBES}


@dataclass
class Probe:
    name: str
    status: str
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.status == OK


def classify(name: str, rc: int, detail: str) -> Probe:
    d = (detail or "").strip()
    if _RESTRICTED.search(d):
        return Probe(name, RESTRICTED, d)
    if rc == 127 or _UNAVAILABLE.search(d):
        return Probe(name, UNAVAILABLE, d)
    if rc != 0:
        return Probe(name, FAILED, d or f"exit code {rc}")
    v = _VALIDATORS.get(name)
    if v and not v.search(d):
        return Probe(name, FAILED, d or "no output")
    return Probe(name, OK, d)


def parse_probes(text: str) -> dict:
    out = {}
    for line in (text or "").split("\n"):
        m = re.match(r"^@@(\w+)\|(-?\d+)\|(.*)$", line)
        if m:
            out[m.group(1)] = classify(m.group(1), int(m.group(2)), m.group(3))
    return out


def run_probes(adb, timeout: int = 90, cancel_token=None) -> dict:
    """Run every probe on the device behind `adb` (an Adb or a pinned Session). Missing results
    stay absent unless the probe script itself timed out, in which case unreached probes are
    recorded as FAILED with the timeout reason."""
    if cancel_token is not None:
        cancel_token.check()
    r = adb.sh(PROBE_SCRIPT, timeout=timeout, check=False)
    if cancel_token is not None:
        cancel_token.check()
    parsed = parse_probes(r.out)
    if r.rc == -9 or (not r.ok and "TIMEOUT" in (r.out or "").upper()):
        detail = (r.out or f"TIMEOUT after {timeout}s").strip()
        for name, _, _ in PROBES:
            if name not in parsed:
                parsed[name] = Probe(name, FAILED, detail)
    return parsed
