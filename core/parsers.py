"""Device scripts and parsers. No Qt here, so everything is unit-testable."""
from __future__ import annotations
import re, time

LIVE = r"""
echo @@meminfo; cat /proc/meminfo
echo @@stat; head -n 1 /proc/stat
echo @@swaps; cat /proc/swaps
echo @@psi; cat /proc/pressure/memory 2>/dev/null
echo @@cpu
for p in /sys/devices/system/cpu/cpufreq/policy*; do echo "$p|$(cat $p/scaling_cur_freq 2>/dev/null)|$(cat $p/scaling_min_freq 2>/dev/null)|$(cat $p/scaling_max_freq 2>/dev/null)|$(cat $p/cpuinfo_max_freq 2>/dev/null)|$(cat $p/scaling_governor 2>/dev/null)|$(cat $p/scaling_available_governors 2>/dev/null)|$(cat $p/related_cpus 2>/dev/null)"; done
echo @@cores
for c in /sys/devices/system/cpu/cpu[0-9]*; do echo "${c##*/}|$(cat $c/cpufreq/scaling_cur_freq 2>/dev/null)|$(cat $c/online 2>/dev/null)"; done
echo @@battery; dumpsys battery
echo @@current; cat /sys/class/power_supply/battery/current_now 2>/dev/null
echo @@zones
for z in /sys/class/thermal/thermal_zone*; do echo "$(cat $z/type 2>/dev/null)|$(cat $z/temp 2>/dev/null)"; done
echo @@tstatus; dumpsys thermalservice 2>/dev/null | grep -m1 -i 'Thermal Status'
echo @@df; df -k /data
"""

STATIC = r"""
echo @@props
for k in ro.product.model ro.product.device ro.product.name ro.build.version.release ro.build.version.sdk ro.build.display.id ro.board.platform ro.hardware ro.hardware.egl ro.hardware.vulkan ro.product.cpu.abi ro.config.low_ram ro.boot.flash.locked ro.boot.verifiedbootstate ro.lmk.use_psi ro.lmk.low ro.lmk.medium ro.lmk.critical ro.lmk.kill_heaviest_task; do echo "$k=$(getprop $k)"; done
echo @@cpuinfo; grep -E 'Hardware|CPU part|CPU implementer|model name' /proc/cpuinfo | sort | uniq -c
echo @@nproc; nproc
echo @@gpu; dumpsys SurfaceFlinger 2>/dev/null | grep -m2 -E 'GLES|Vulkan'
echo @@vm; cat /proc/sys/vm/swappiness 2>/dev/null; cat /sys/block/zram0/comp_algorithm 2>/dev/null
"""

MEMINFO_PROCS = "dumpsys meminfo 2>/dev/null | grep -m40 -E '^ +[0-9,]+K: '"
PKG_BG = r"""
for p in $(pm list packages -3 | cut -d: -f2); do echo "$p|$(cmd appops get $p RUN_ANY_IN_BACKGROUND 2>&1 | head -n 1)"; done
"""

AUDIO = r"""
echo '@@Audio policy: A2DP / codec / offload'
dumpsys media.audio_policy 2>/dev/null | grep -iE 'a2dp|codec|offload|sampling|format' | head -n 50
echo '@@Audio flinger: sample rate / format / HAL'
dumpsys media.audio_flinger 2>/dev/null | grep -iE 'sample rate|HAL format|Output thread|hal version' | head -n 40
echo '@@Active effect chains'
dumpsys media.audio_flinger 2>/dev/null | grep -iE -A2 'effect chains|Effect ID' | head -n 40
echo '@@Bluetooth stack: codec / AVRCP / offload'
dumpsys bluetooth_manager 2>/dev/null | grep -iE 'codec|a2dp|offload|avrcp' | head -n 60
echo '@@Audio / Bluetooth properties'
getprop | grep -iE 'a2dp|bluetooth|audio|offload'
"""

NET = r"""
echo @@wifi; dumpsys wifi 2>/dev/null | grep -m1 'mWifiInfo'
echo @@dns; getprop net.dns1; getprop net.dns2; settings get global private_dns_mode; settings get global private_dns_specifier
echo @@mobile; getprop gsm.operator.alpha; getprop gsm.network.type; getprop gsm.sim.state
echo @@mobile_data; settings get global mobile_data 2>/dev/null
echo @@addr; ip -f inet addr 2>/dev/null
echo @@addr6; ip -f inet6 addr 2>/dev/null
echo @@route; ip route 2>/dev/null
echo @@route6; ip -6 route 2>/dev/null
"""

PROBES = [("CPU frequency policies", "/sys/devices/system/cpu/cpufreq/policy0/scaling_cur_freq"),
          ("Thermal zones", "/sys/class/thermal/thermal_zone0/temp"),
          ("Battery current", "/sys/class/power_supply/battery/current_now"),
          ("zRAM statistics", "/sys/block/zram0/disksize"),
          ("Memory pressure (PSI)", "/proc/pressure/memory"),
          ("CPU usage (/proc/stat)", "/proc/stat"),
          ("GPU devfreq", "/sys/class/devfreq"),
          ("I/O scheduler", "/sys/block/mmcblk0/queue/scheduler")]
PROBE_SCRIPT = "\n".join(f'(cat {p} >/dev/null 2>&1 || ls {p} >/dev/null 2>&1) && echo "{n}|ok" || echo "{n}|blocked"' for n, p in PROBES)

THERMAL_NAMES = {0: "None", 1: "Light", 2: "Moderate", 3: "Severe", 4: "Critical", 5: "Emergency", 6: "Shutdown"}
BATT_STATUS = {1: "Unknown", 2: "Charging", 3: "Discharging", 4: "Not charging", 5: "Full"}


def split_sections(text: str) -> dict:
    secs, cur = {}, None
    for line in text.split("\n"):
        if line.startswith("@@"):
            cur = line[2:].strip()
            secs[cur] = []
        elif cur is not None:
            secs[cur].append(line)
    return secs


def _int(x):
    x = (x or "").strip()
    return int(x) if re.fullmatch(r"-?\d+", x) else None


def parse_static(text: str) -> dict:
    s = split_sections(text)
    props = {}
    for l in s.get("props", []):
        if "=" in l:
            k, v = l.split("=", 1)
            props[k.strip()] = v.strip()
    gpu = " | ".join(l.strip() for l in s.get("gpu", []) if l.strip()) or "not exposed to shell"
    cpuinfo = [l.strip() for l in s.get("cpuinfo", []) if l.strip()]
    sdk = props.get("ro.build.version.sdk", "")
    compat_ok = props.get("ro.product.device", "") == "serenity" and sdk == "35"
    return dict(props=props, gpu=gpu, cpuinfo=cpuinfo,
                nproc=(s.get("nproc") or ["?"])[0].strip(), vm=[l.strip() for l in s.get("vm", []) if l.strip()],
                compat_ok=compat_ok)


def parse_live(text: str, prev_stat=None):
    s = split_sections(text)
    d = {"t": time.time()}
    mem = {}
    for l in s.get("meminfo", []):
        m = re.match(r"^([\w()]+):\s+(\d+)", l)
        if m:
            mem[m.group(1)] = int(m.group(2))
    tot, av = mem.get("MemTotal", 0), mem.get("MemAvailable", 0)
    d.update(ram_total=tot, ram_avail=av, ram_avail_mb=av / 1024 if tot else None,
             ram_used_pct=(100.0 * (tot - av) / tot) if tot else None,
             cached_kb=mem.get("Cached", 0), swap_total=mem.get("SwapTotal", 0), swap_free=mem.get("SwapFree", 0))
    # Extra meminfo readings the Memory page shows. Missing keys stay None so the
    # page can say "not reported" instead of drawing a real-looking zero.
    for key, field in (("MemFree", "mem_free_kb"), ("Buffers", "buffers_kb"),
                       ("Active", "active_kb"), ("Inactive", "inactive_kb"),
                       ("Slab", "slab_kb"), ("Shmem", "shmem_kb")):
        d[field] = mem.get(key)
    d["meminfo_raw"] = [l.strip() for l in s.get("meminfo", []) if l.strip()]
    d["zram_size"] = d["zram_used"] = 0
    for l in s.get("swaps", []):
        p = l.split()
        if len(p) >= 4 and "zram" in p[0]:
            d["zram_size"] += int(p[2]); d["zram_used"] += int(p[3])
    d["psi_some10"] = d["psi_full10"] = None
    for l in s.get("psi", []):
        m = re.match(r"(some|full) avg10=([\d.]+)", l)
        if m:
            d["psi_" + m.group(1) + "10"] = float(m.group(2))
    # CPU load from /proc/stat delta
    d["cpu_pct"], new_stat = None, prev_stat
    for l in s.get("stat", []):
        p = l.split()
        if p and p[0] == "cpu" and len(p) >= 8:
            v = [int(x) for x in p[1:9]]
            total, idle = sum(v), v[3] + v[4]
            new_stat = (total, idle)
            if prev_stat and total > prev_stat[0]:
                d["cpu_pct"] = 100.0 * (1 - (idle - prev_stat[1]) / (total - prev_stat[0]))
    pol = []
    for l in s.get("cpu", []):
        p = l.split("|")
        if len(p) < 8 or not any(x.strip() for x in p[1:]):
            continue
        pol.append(dict(name=p[0].rsplit("/", 1)[-1], cur=_int(p[1]), min=_int(p[2]), max=_int(p[3]),
                        hw_max=_int(p[4]), gov=p[5].strip() or None, avail=p[6].strip(), cpus=p[7].strip()))
    d["policies"] = pol
    d["cores"] = [(p[0], _int(p[1]), p[2].strip() != "0") for p in (l.split("|") for l in s.get("cores", [])) if len(p) == 3]
    b = {}
    for l in s.get("battery", []):
        if ": " in l:
            k, v = l.strip().split(": ", 1)
            b[k.strip()] = v.strip()
    d["batt_level"] = _int(b.get("level"))
    d["batt_temp"] = _int(b.get("temperature")) / 10 if _int(b.get("temperature")) is not None else None
    d["batt_mv"] = _int(b.get("voltage"))
    d["batt_status"] = BATT_STATUS.get(_int(b.get("status")), "Unknown")
    d["powered"] = [k for k in ("AC", "USB", "Wireless") if b.get(f"{k} powered") == "true"]
    cur = _int((s.get("current") or [""])[0])
    d["cur_ma"] = abs(cur) / 1000 if cur is not None else None
    zones = []
    for l in s.get("zones", []):
        p = l.split("|")
        t = _int(p[1]) if len(p) == 2 else None
        if t is not None:
            t = t / 1000 if abs(t) > 1000 else float(t)
            if 0 < t < 150:
                zones.append((p[0] or "zone", t))
    d["zones"] = zones
    d["zone_max"] = max((z[1] for z in zones), default=None)
    ts = re.search(r"(\d+)", " ".join(s.get("tstatus", [])))
    d["thermal_status"] = int(ts.group(1)) if ts else None
    # Keep the raw df rows too: the Storage page shows the filesystem, mount
    # point and block counts behind the parsed (total, used, available) tuple.
    d["df_raw"] = [l.strip() for l in s.get("df", []) if l.strip()]
    nums = " ".join(s.get("df", [])[1:]).split()
    d["disk"] = tuple(int(x) for x in nums[1:4]) if len(nums) >= 4 and all(x.isdigit() for x in nums[1:4]) else None
    return d, new_stat


def parse_procs(text: str):
    rows = []
    for l in text.split("\n"):
        m = re.match(r"^\s+([\d,]+)K: (.+?) \(pid (\d+)", l)
        if m:
            rows.append((int(m.group(1).replace(",", "")) / 1024, m.group(2), m.group(3)))
    return rows


_IPV4 = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")
_IPV6 = re.compile(r"^[0-9A-Fa-f:]*:[0-9A-Fa-f:]*$")
_NET_TYPES = {"2G", "3G", "4G", "5G", "LTE", "NR", "HSPA", "HSPA+", "EDGE",
              "GPRS", "CDMA", "EVDO", "UMTS", "UNKNOWN"}
_SIM_STATES = {"READY", "ABSENT", "PIN_REQUIRED", "PUK_REQUIRED",
               "NETWORK_LOCKED", "NOT_READY", "CARD_IO_ERROR", "LOADED"}


def parse_ip_addr(text: str) -> list:
    """Interfaces and addresses from `ip addr` output: [{iface, cidr, family}]."""
    entries, iface = [], None
    for line in (text or "").split("\n"):
        head = re.match(r"^\s*\d+:\s+([^:@\s]+)", line)
        if head:
            iface = head.group(1)
            continue
        m = re.search(r"\binet6?\s+([0-9A-Fa-f:.]+/\d+)", line)
        if m and iface:
            cidr = m.group(1)
            entries.append({"iface": iface, "cidr": cidr,
                            "family": "ipv6" if ":" in cidr else "ipv4"})
    return entries


def parse_routes(text: str) -> dict:
    """Default gateway and device from `ip route` output, plus every raw line."""
    lines = [l.strip() for l in (text or "").split("\n") if l.strip()]
    gateway = dev = None
    for line in lines:
        if not line.startswith("default"):
            continue
        via = re.search(r"via (\S+)", line)
        link = re.search(r"dev (\S+)", line)
        if via and gateway is None:
            gateway = via.group(1)
        if link and dev is None:
            dev = link.group(1)
    return {"gateway": gateway, "dev": dev, "lines": lines}


def parse_wifi(text: str) -> dict:
    s = split_sections(text)
    w = " ".join(s.get("wifi", []))
    g = lambda r: (re.search(r, w) or [None, None])[1]

    ssid = g(r"SSID: ([^,]+)")
    if ssid is not None:
        ssid = ssid.strip().strip('"')
        if not ssid or "unknown ssid" in ssid.lower() or ssid.lower() == "null":
            ssid = None

    # The script prints dns1, dns2, then the Private DNS mode and specifier.
    dns_raw = [x.strip() for x in s.get("dns", []) if x.strip()]
    dns_servers = [x for x in dns_raw if _IPV4.match(x) or _IPV6.match(x)]
    rest = [x for x in dns_raw if x not in dns_servers]

    mobile = [x.strip() for x in s.get("mobile", []) if x.strip()]
    carrier = net_type = sim_state = None
    for entry in mobile:
        key = entry.upper()
        if key in _NET_TYPES and net_type is None:
            net_type = entry
        elif key in _SIM_STATES and sim_state is None:
            sim_state = entry
        elif carrier is None:
            carrier = entry

    data_raw = (s.get("mobile_data") or [""])[0].strip().lower()
    mobile_data = {"1": True, "true": True, "yes": True,
                   "0": False, "false": False, "no": False}.get(data_raw)

    addr4 = parse_ip_addr("\n".join(s.get("addr", [])))
    addr6 = parse_ip_addr("\n".join(s.get("addr6", [])))
    routes = parse_routes("\n".join(s.get("route", [])))
    routes6 = parse_routes("\n".join(s.get("route6", [])))

    return dict(rssi=g(r"RSSI: (-?\d+)"), speed=g(r"Link speed: (\d+)"), freq=g(r"Frequency: (\d+)"),
                std=g(r"Wi-Fi standard: (\w+)"), dns=dns_raw, mobile=mobile, raw=w,
                ssid=ssid, dns_servers=dns_servers,
                private_dns_mode=rest[0] if rest else None,
                private_dns_specifier=rest[1] if len(rest) > 1 else None,
                carrier=carrier, net_type=net_type, sim_state=sim_state,
                mobile_data=mobile_data, addr4=addr4, addr6=addr6,
                route=routes, route6=routes6)


def parse_ping(text: str) -> dict:
    loss = re.search(r"(\d+)% packet loss", text)
    rtt = re.search(r"= ([\d.]+)/([\d.]+)/([\d.]+)", text)
    return dict(loss=int(loss.group(1)) if loss else None,
                min=float(rtt.group(1)) if rtt else None, avg=float(rtt.group(2)) if rtt else None,
                max=float(rtt.group(3)) if rtt else None)


def parse_static_async(serial: str, adb=None) -> dict:
    """Re-run the STATIC script on a device and return the parsed result.

    Used by the Device Information refresh button. Accepts an optional Adb
    instance to reuse the application's existing ADB handle; if none is passed,
    creates a minimal one for the serial only.
    """
    from .adb import Adb
    if adb is None:
        adb = Adb()
    adb.serial = serial
    r = adb.sh(STATIC, check=False)
    if not r.ok:
        raise RuntimeError(r.out[:300] if r.out else "ADB command failed")
    return parse_static(r.out)


def codecs_found(text: str):
    return sorted({m.upper().replace(" ", "").replace("_", "").replace("-", "")
                   for m in re.findall(r"\b(SBC|AAC|LDAC|APTX[ _-]?HD|APTX|LC3|OPUS)\b", text, re.I)})
