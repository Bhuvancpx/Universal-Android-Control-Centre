# Universal Android Control Centre (UACC)

A Windows desktop app for Android device diagnostics, monitoring, and carefully managed ADB actions. The project was developed and exercised against a Redmi A5 running Android 15 Go; available readings and actions vary by device, Android version, and manufacturer firmware.

The app does not require root. Managed changes are backed up and verified, with rollback attempted when verification fails. Review each action before applying it.

## Run on Windows

1. Install Python 3.10 or later and enable **Add Python to PATH**.
2. Install Android SDK Platform-Tools, enable USB debugging on the device, connect it, and accept the RSA authorization prompt.
3. Double-click `UACC.bat` to create the local virtual environment, install dependencies, and start the app.

Alternatively, run `install.bat` once and then `run.bat`. ADB is searched for through `ADB_PATH`, `ANDROID_HOME`, `ANDROID_SDK_ROOT`, the project `platform-tools` folder, and `PATH`. If it is not found, use **Set adb.exe...** in the app.

## Features

- Device information and live battery, memory, storage, CPU, and connection status.
- Read-only diagnostics and capability checks that report unavailable device data rather than guessing.
- Performance recording with CSV export.
- Backups, change history, verification, and rollback support for managed settings.
- Device tools and system actions exposed only where the connected device supports them.

The app uses ADB capabilities rather than assuming every manufacturer exposes the same controls. Root-only actions, thermal-limit bypasses, overclocking, flashing, and unsupported "boost" claims are not offered.

## Dashboard preview

![UACC dashboard with synthetic fixture data](docs/screenshots/dashboard-fixture.png)

The screenshot shows fixture data for demonstration; it is not a live device reading.

## Project layout

```text
main.py             application entry point
core/               ADB, diagnostics, device data, safe actions, persistence
ui/                 main window, pages, components, widgets, and theme
tests/              offline unit and UI tests
requirements.txt    Python dependencies
install.bat         create the virtual environment and install dependencies
run.bat             launch the application
UACC.bat            one-click setup and launch
```

Run the test suite with:

```powershell
.\.venv\Scripts\python.exe -m unittest discover tests
```

App settings, history, reports, and logs are stored under `%APPDATA%\UniversalAndroidControlCentre`.
