"""Device scripts and parsers. No Qt here, so everything is unit-testable."""
from __future__ import annotations
import re, time
from .device import DeviceInfo, identify_soc_detail
from .device_db import published_soc
from .adapters.factory import get_adapter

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
for k in ro.product.manufacturer ro.product.brand ro.product.model ro.product.device ro.product.name ro.build.product ro.build.version.release ro.build.version.sdk ro.build.version.incremental ro.build.version.security_patch ro.build.fingerprint ro.build.display.id ro.board.platform ro.hardware ro.soc.manufacturer ro.soc.model ro.product.board ro.boot.hardware ro.hardware.egl ro.hardware.vulkan ro.product.cpu.abi ro.product.cpu.abilist ro.config.low_ram ro.boot.flash.locked ro.boot.verifiedbootstate ro.lmk.use_psi ro.lmk.low ro.lmk.medium ro.lmk.critical ro.lmk.kill_heaviest_task ro.miui.ui.version.name ro.miui.ui.version.code ro.build.version.oneui ro.boot.warranty_bit ro.nothing.os.version ro.build.version.opporom; do echo "$k=$(getprop $k)"; done
echo @@cpuinfo; grep -E 'Hardware|CPU part|CPU implementer|model name' /proc/cpuinfo | sort | uniq -c
echo @@nproc; nproc
echo @@gpu; dumpsys SurfaceFlinger 2>/dev/null | grep -m2 -E 'GLES|Vulkan'
echo @@display; wm size 2>/dev/null; wm density 2>/dev/null
echo @@vm; cat /proc/sys/vm/swappiness 2>/dev/null; cat /sys/block/zram0/comp_algorithm 2>/dev/null
echo @@dt; (cat /proc/device-tree/model 2>/dev/null; echo; cat /proc/device-tree/compatible 2>/dev/null; echo; cat /sys/devices/soc0/machine 2>/dev/null) | tr '\000' ' '
echo @@root; (which su 2>/dev/null || ls /system/bin/su 2>/dev/null || ls /system/xbin/su 2>/dev/null) && echo "su_found" || echo "su_none"
echo @@df; df -k /data 2>/dev/null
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


_GPU_API = re.compile(r"(?i)\b(OpenGL ES|Vulkan)\s*(\d+(?:\.\d+)*)")
_GPU_DRIVER = re.compile(r"\b(V@[\w.\-]+)")


def gpu_details(raw: str) -> dict:
    """Turn a SurfaceFlinger renderer dump into short, readable fields.

    The raw renderer line can be hundreds of characters long (driver build paths, GIT hashes),
    which stretches any card that shows it. The UI therefore displays only these fields and keeps
    the untouched string in ``raw`` for evidence/reporting; nothing is guessed when a field is
    absent.
    """
    text = (raw or "").strip()
    info = {"available": False, "vendor": "", "device": "", "apis": [], "driver": "",
            "summary": "", "detail": "", "raw": text}
    if not text or "not exposed" in text.lower():
        return info
    vendor = device = driver = ""
    apis: list[str] = []
    for chunk in text.split("|"):
        chunk = chunk.strip()
        if not chunk:
            continue
        m = re.match(r"(?i)^(GLES|OpenGL ES|Vulkan)\s*:\s*(.*)$", chunk)
        prefix = ""
        if m:
            prefix = "OpenGL ES" if m.group(1).upper() in ("GLES", "OPENGL ES") else "Vulkan"
            chunk = m.group(2).strip()
        fields = [f.strip() for f in chunk.split(",") if f.strip()]
        if not fields:
            continue
        if len(fields) >= 2:
            vendor = vendor or fields[0]
            device = device or fields[1]
            blob = " ".join(fields[2:])
        else:
            blob = fields[0]
            if prefix:
                api_hit = _GPU_API.search(f"{prefix} {blob}")
            else:
                api_hit = _GPU_API.search(blob)
            if api_hit is None:
                device = device or blob
            blob = ""
        api_hit = _GPU_API.search(blob)
        if api_hit:
            name = "OpenGL ES" if api_hit.group(1).upper() in ("GLES", "OPENGL ES") else "Vulkan"
            api = f"{name} {api_hit.group(2)}"
            if api not in apis:
                apis.append(api)
        drv = _GPU_DRIVER.search(blob)
        if drv and not driver:
            driver = drv.group(1)
    # The mock/simple form "GLES: ARM Mali-G57" carries no commas: the whole tail is the renderer.
    if not device:
        first = text.split("|", 1)[0]
        tail = re.sub(r"(?i)^(GLES|OpenGL ES|Vulkan)\s*:\s*", "", first).strip()
        device = tail
    device = re.sub(r"\s*\((?:TM|R)\)", "", device).strip()
    info.update(available=bool(device or vendor or apis), vendor=vendor, device=device,
                apis=apis, driver=driver)
    summary = device or vendor
    detail = " · ".join(p for p in (vendor, ", ".join(apis), driver) if p)
    info["summary"], info["detail"] = summary, detail or "reported by SurfaceFlinger"
    return info


def parse_static(text: str, serial: str = "") -> dict:
    s = split_sections(text)
    props = {}
    for l in s.get("props", []):
        if "=" in l:
            k, v = l.split("=", 1)
            props[k.strip()] = v.strip()
    gpu = " | ".join(l.strip() for l in s.get("gpu", []) if l.strip()) or "not exposed to shell"
    cpuinfo = [l.strip() for l in s.get("cpuinfo", []) if l.strip()]
    nproc_str = (s.get("nproc") or ["1"])[0].strip()
    nproc = int(nproc_str) if nproc_str.isdigit() else 1
    vm = [l.strip() for l in s.get("vm", []) if l.strip()]

    # Hardware & SoC Identification
    dt = " ".join(l.strip() for l in s.get("dt", []) if l.strip())
    soc = identify_soc_detail(props, cpuinfo, dt)
    hw_plat, soc_name = soc.platform, soc.name

    # Root probe
    root_lines = [l.strip() for l in s.get("root", []) if l.strip()]
    is_root = any("su_found" in l for l in root_lines)
    root_detail = "Root (su) available" if is_root else "Unprivileged ADB Shell"

    # Storage parsing
    df_lines = [l.strip() for l in s.get("df", []) if l.strip()]
    total_storage = 0
    if len(df_lines) > 1:
        parts = df_lines[1].split()
        if len(parts) >= 2 and parts[1].isdigit():
            total_storage = int(parts[1]) * 1024

    sdk_val = _int(props.get("ro.build.version.sdk")) or 0
    is_low_ram = props.get("ro.config.low_ram", "").lower() == "true"

    # Display: `wm size` / `wm density` report the real panel; absent output stays empty.
    display_lines = [l.strip() for l in s.get("display", []) if l.strip()]
    resolution = ""
    density = 0
    for line in display_lines:
        m = re.search(r"Physical size:\s*(\d+x\d+)", line)
        if m and not resolution:
            resolution = m.group(1)
        m = re.search(r"Physical density:\s*(\d+)", line)
        if m and not density:
            density = int(m.group(1))

    dev_info = DeviceInfo(
        serial=serial,
        manufacturer=props.get("ro.product.manufacturer") or props.get("ro.product.brand") or "Unknown",
        brand=props.get("ro.product.brand") or "Unknown",
        model=props.get("ro.product.model") or "Android Device",
        codename=props.get("ro.product.device") or props.get("ro.build.product") or "unknown",
        android_version=props.get("ro.build.version.release") or "Unknown",
        sdk_version=sdk_val,
        build_fingerprint=props.get("ro.build.fingerprint") or "",
        build_id=props.get("ro.build.display.id") or "",
        hardware_platform=hw_plat,
        soc_model=soc_name,
        soc_source=soc.source,
        cpu_architecture=props.get("ro.product.cpu.abi") or "Unknown",
        cpu_cores=nproc,
        cpu_summary="; ".join(cpuinfo) or "n/a",
        gpu_renderer=gpu,
        display_resolution=resolution,
        display_density=density,
        total_storage_bytes=total_storage,
        is_low_ram=is_low_ram,
        is_root=is_root,
        root_detail=root_detail,
        bootloader_locked=props.get("ro.boot.flash.locked") or "Unknown",
        props=props
    )

    pub = published_soc(dev_info.manufacturer, dev_info.codename)
    if pub:
        dev_info.soc_published, dev_info.soc_published_source = pub

    # Resolve manufacturer adapter (capabilities start as 'Not probed' until probes run)
    adapter = get_adapter(dev_info)

    # Universal Android compatibility: SDK >= 26 (Android 8.0+)
    compat_ok = sdk_val >= 26

    return dict(
        props=props,
        gpu=gpu,
        gpu_info=gpu_details(gpu),
        cpuinfo=cpuinfo,
        nproc=str(nproc),
        vm=vm,
        compat_ok=compat_ok,
        device_info=dev_info,
        adapter=adapter
    )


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


def parse_wifi(text: str) -> dict:
    s = split_sections(text)
    w = " ".join(s.get("wifi", []))
    g = lambda r: (re.search(r, w) or [None, None])[1]
    return dict(rssi=g(r"RSSI: (-?\d+)"), speed=g(r"Link speed: (\d+)"), freq=g(r"Frequency: (\d+)"),
                std=g(r"Wi-Fi standard: (\w+)"), dns=[x.strip() for x in s.get("dns", []) if x.strip()],
                mobile=[x.strip() for x in s.get("mobile", []) if x.strip()], raw=w)


def parse_ping(text: str) -> dict:
    loss = re.search(r"(\d+)% packet loss", text)
    rtt = re.search(r"= ([\d.]+)/([\d.]+)/([\d.]+)", text)
    return dict(loss=int(loss.group(1)) if loss else None,
                min=float(rtt.group(1)) if rtt else None, avg=float(rtt.group(2)) if rtt else None,
                max=float(rtt.group(3)) if rtt else None)


def codecs_found(text: str):
    return sorted({m.upper().replace(" ", "").replace("_", "").replace("-", "")
                   for m in re.findall(r"\b(SBC|AAC|LDAC|APTX[ _-]?HD|APTX|LC3|OPUS)\b", text, re.I)})
