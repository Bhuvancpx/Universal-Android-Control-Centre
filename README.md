# UNIVERSAL ANDROID CONTROL CENTER

Modern Windows (PySide6) management and diagnostic suite for Android devices (USB and Wireless ADB), supporting multiple manufacturers (Xiaomi/Redmi/POCO, Samsung, Google Pixel, Motorola, OnePlus/OPPO/Realme, Nothing, and generic AOSP).
Physical reference target: **Redmi A5 (25028RN03I, "serenity"), Unisoc T606 (ums9230), Android 15 Go**.

No root required. Every change is confirmed, backed up, verified by read-back, auto-rolled back on failure, logged and reversible.

## Install & Run
1. Install Python 3.10+ (tick "Add Python to PATH").
2. Connect your Android device via USB (or pair over Wireless ADB) and accept the RSA prompt.
3. Double-click `install.bat` once, then `run.bat`.
   - `adb.exe` is auto-located from platform-tools, PATH, `ADB_PATH`, or `ANDROID_HOME`; or use **Set adb.exe…**.
4. Run tests:
   ```powershell
   .venv\Scripts\python -m unittest discover tests
   ```

## Architecture
```
main.py                     Application entrypoint (Adb -> Store -> UI)
core/
  adb.py                    ADB locator, multi-device tracking, wireless connect, stdin script runner
  device.py                 Universal hardware profiling & chipset detection (Unisoc, MTK, Snapdragon, Tensor, etc.)
  adapters/                 Manufacturer compatibility adapter system
    base.py                 BaseAdapter & Capability contracts
    generic.py              Generic AOSP fallback
    xiaomi.py               Xiaomi / Redmi / POCO adapter (HyperOS, MIUI, Go Edition)
    samsung.py              Samsung OneUI & Knox adapter
    google.py               Google Pixel & Tensor adapter
    motorola.py             Motorola / Lenovo adapter
    bbk.py                  OnePlus / OPPO / Realme (ColorOS / OxygenOS) adapter
    nothing.py              Nothing OS adapter
    factory.py              Dynamic adapter resolution registry
  parsers.py                Device diagnostic scripts and pure Python parsers
  tweaks.py                 Immutable registry of managed tweaks and safe actions
  engine.py                 Backup -> apply -> verify -> auto-rollback -> audit history
  recorder.py               Passive telemetry recorder with CSV export
  store.py                  Persistence in %APPDATA%\UniversalAndroidControlCenter
ui/
  monitor_thread.py         Continuous multi-device monitoring thread with dynamic switching
  widgets.py                Sparklines, table builders, and QThreadPool background runner
  theme.py                  Dark modern stylesheet
  main_window.py            Multi-device selector and 8-page control interface
tests/
  test_core.py              Simulated phone engine and parser unit tests
  test_devices_adapters.py  Multi-device parsing, wireless ADB, hardware detection, adapter tests
```

## Features
* **Universal Multi-Device Support**: Seamlessly detect and switch between multiple connected USB devices, wireless ADB instances (`IP:port`), and emulators.
* **Verified Capability Reporting**: Each manufacturer adapter exposes only genuinely detected hardware and OS capabilities without placebo claims.
* **Non-Root Safety Guarantee**: No unverified writes. Zero modifications against ambiguous or disconnected devices.
* **Real-Time Hardware Telemetry**: Live CPU load, cluster frequencies, RAM usage, PSI memory pressure, battery temp, and thermal zones.
