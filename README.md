# RedmiA5 Control Center 2.1

A Windows desktop diagnostics and management suite for Android phones, built for a **Redmi A5
(25028RN03I, "serenity", Unisoc ums9230, Android 15 Go)** and usable with any ADB-reachable
device through manufacturer adapters.

The design goal is honesty: every number is measured or explicitly marked as unavailable, health
is separated from coverage and confidence, and every change is explained, confirmed, backed up and
reversible. **No root, no cloud, no fabricated metrics.**

---

## Quick start

1. Install **Python 3.10+** (3.15 is tested) and tick *"Add python.exe to PATH"*.
2. Double-click **`install.bat`** once.
3. Enable USB debugging on the phone, connect it and accept the RSA prompt.
4. Double-click **`run.bat`**.

`install.bat`, `run.bat` and `install_and_run.bat` are `%~dp0`-relative, work from a double click,
reuse an existing `.venv`, install only into it, and verify both PySide6 and the app imports.
There is no exact PySide6 pin: `requirements.txt` asks for `PySide6>=6.8` because older pins have
no wheels for current Python versions.

ADB is located from the Settings path, `ADB_PATH`, a `platform-tools` folder next to `main.py`,
`ANDROID_HOME` / `ANDROID_SDK_ROOT`, then `PATH`. ADB is not bundled.

---

## Diagnostic Intelligence 2.0

### Three separate indicators

| Indicator | Meaning | How it is computed |
|-----------|---------|--------------------|
| **Device health** | Condition of what was actually measured | Informational findings are clean, LOW counts half, MEDIUM/HIGH count against; CRITICAL or too little evidence → no score |
| **Diagnostic coverage** | How much of the device could be assessed | Share of capability probes that returned usable data; restricted, unavailable and failed probes reduce it |
| **Confidence** | How reliable the conclusions are | Weighted by evidence type: verified (100%), reported (85%), estimated (55%) |

Missing or restricted information therefore **never** produces a perfect score. With no
diagnostics the values are `not run` / `N/A`, not `100`.

### Findings

Each finding carries title, category, severity (Critical → Informational), status
(Verified, Reported, Estimated, Restricted, Unavailable, Unsupported, Failed, Unknown,
Not probed), confidence, evidence (probe id + raw reference + timestamp), explanation, possible
impact, possible causes, recommendation, reversibility and diagnostic limitation. Android
restrictions are reported as `Restricted`, never as a device fault.

### Cross-metric analysis

Cross-checks only fire when independent measurements agree, so one noisy sample cannot create a
warning:

* RAM usage **and** memory pressure/swap → confirmed memory bottleneck,
* battery temperature **and** charging **and** CPU load → heat caused by charging under load,
* thermal zone **and** CPU load → sustained load heat,
* low free storage **and** installed user apps → actionable storage finding,
* weak Wi-Fi RSSI **and** packet loss → link-quality explanation.

### Diagnostic history

Every run is saved automatically as JSON under
`%APPDATA%\UniversalAndroidControlCenter\diagnostics\<serial>\` (per device, newest kept, foreign
serials rejected on read). The history page shows:

* saved sessions with health/score/coverage/confidence/finding counts,
* comparison with the previous session: new findings, resolved findings, severity changes and
  metric deltas,
* trends for battery temperature, RAM use, free storage, CPU load and health score,
* recurring problems seen in at least three sessions.

---

## Pages (20, grouped sidebar)

**Overview** — Dashboard: device header, ADB/connection status, health/coverage/confidence/issues
cards, hardware overview (CPU, GPU, RAM, storage, battery), live tiles that state whether they are
live or the last snapshot, six quick actions, warnings.

**Diagnostics** — Diagnostic intelligence (filters by severity/category/status/search, detail
panel with expandable technical evidence, intelligence summary), **Device intelligence**
(correlations, insights, capability matrix, structured profile with provenance, manufacturer
detection, contradictions, shared measurement sources and the historical comparison), Hardware,
Battery, Memory, Storage, Thermal, Network, Bluetooth, Audio. Category pages share one
implementation and the same analysed result.

**Management** — App manager (user apps only for disable/uninstall, details, permissions, launch,
background restriction), System settings (current values of every managed setting, read-only),
ADB tools (presets, custom commands, risk confirmation, pinned target).

**Performance** — Live monitor (CPU, frequencies, RAM, pressure, battery, thermals, storage; pause,
record, CSV export), Optimization center (safety filter, exact keys, benefit, downside, risk,
reversibility, backed-up originals, confirmations, snapshots, revert).

**Data** — Diagnostic history, Reports (TXT/JSON/HTML with findings, evidence, coverage,
confidence, restricted metrics, limitations).

**System** — Settings (ADB path/version, wireless ADB, data folder, legacy backups, log), About
(methodology, runtime, data folder).

---

## Safety model

Change entries declare **Safe / Reversible / Advanced / Unsupported / Restricted**. Applying reads
the current value, backs it up per device, writes, reads back, and restores automatically if the
read-back does not match. Revert, reset-to-default, snapshots and "revert everything this app
changed" are in the Optimization center. Only user apps can be disabled or uninstalled; system
packages are refused. No action is ever applied automatically.

Everything runs as the unprivileged ADB shell user; root-only metrics stay unavailable and are
listed as such in reports.

---

## Tests

```powershell
.venv\Scripts\python.exe -m unittest discover tests
```

**399 tests**, all passing, covering ADB error handling/timeouts/serial pinning, parsers, adapters,
diagnostic scoring (health/coverage/confidence, missing and restricted metrics), cross-metric
rules, recommendations, per-device history isolation/comparison/trends/recurring problems, report
rendering, configurable report storage (default folder, persistence, invalid/read-only/unavailable
paths, creation, filename collisions, reset), app management, installer configuration, optimization
safety, the Phase 2 intelligence stack (profile provenance, capability statuses, manufacturer
detection, contradictions, shared-source grouping, historical comparison, explanations, insights,
risk-classified recommendations and their report sections) and offscreen UI tests (navigation and
quick actions, diagnostics, reports, monitoring lifecycle, disconnected devices, GPU renderer
formatting, responsive card reflow and no horizontal page scrolling at 980px).
Device interaction is simulated ADB output — no physical phone is used by the suite.

---

## Project layout

```
main.py                     entry point: Store → logging → QApplication → ADB → MainWindow
core/
  adb.py                    adb discovery, device classification, serial-pinned sessions, timeouts
  device.py, device_db.py   device profile + SoC identification, vendor specs kept separate
  parsers.py                device scripts and pure parsers (static / live / network / audio)
  probes.py                 read-only capability probes (ok/restricted/unavailable/failed)
  diagnostics.py            finding, recommendation, health/coverage/confidence models
  diagnostics_engine.py     per-category analyzers, cross-metric checks, recommendations
  diagnostic_history.py     session persistence, comparison, trends, recurring problems
  device_profile.py         structured profile with per-field provenance
  capability_registry.py    capability statuses derived only from probes that ran
  manufacturer_intel.py     extensible manufacturer detection and guidance
  correlation_engine.py     relationships between measurements (6 rule categories)
  diagnostic_reasoning.py   contradictions, shared-source groups, historical comparison
  explanations.py           what/why/evidence/confidence/severity/next-step explanations
  insights.py               actionable insights from profile, capabilities, findings, history
  optimization_intel.py     risk-classified, reversible recommendations
  intelligence.py           aggregate facade used by the UI and reports
  apps.py                   app inventory, details, permissions, guarded operations
  tweaks.py                 change registry with safety classes and exact keys
  engine.py                 backup → apply → verify → automatic rollback, per device
  report.py                 TXT / JSON / HTML report builder
  store.py, recorder.py     per-device state, change history, snapshots, logs, CSV recorder
  adapters/                 Xiaomi, Samsung, Pixel, Motorola, BBK, Nothing, generic
ui/
  nav.py                    grouped sidebar with non-selectable section headers
  main_window.py            page registry, device selector, async job wiring, history saving
  monitor_thread.py         single monitor worker with pause/resume
  theme.py                  design tokens and the dark QSS
  widgets.py                cards, score cards, badges, metric tiles, tables, sparkline, jobs
  pages/                    dashboard, diagnostics, category, hardware, apps, system settings,
                            console, monitor, optimize, history, reports, settings, about
tests/                      unit, integration and offscreen UI tests
archive/stage1/             backups of the files rewritten in the previous stage
```

---

## Known limitations

* No physical phone was available during development: device-facing behaviour is verified against
  simulated ADB output and the UI is verified offscreen. The first real diagnostics run is the
  definitive capability check for your build.
* No root: restricted metrics stay restricted; FPS, audio quality and real power draw are not
  measurable over ADB and are not reported.
* App storage size is shown only when the shell user may read it.
* History compares sessions of one serial only; there is no cross-device merge, by design.

## Diagnostic Correlation Engine

### Overview

The Diagnostic Correlation Engine analyses already-collected diagnostic data and identifies
meaningful relationships between measurements. Instead of reporting isolated findings (e.g.
"RAM usage: High", "Storage usage: High"), UACC can now explain what those findings might
indicate when considered together.

### Supported correlation categories

| Category | Description | Typical evidence |
|----------|-------------|-----------------|
| **Memory pressure** | High RAM use confirmed by independent signals (PSI, swap) | RAM %, PSI some avg10%, zRAM/swap % |
| **Storage constraints** | Low free space with high utilisation or many installed apps | Free GB on /data, df used%, pm list packages -3 |
| **Thermal** | Heat with performance indicators or Android-reported throttling | Thermal zone °C, Android thermal status, CPU load % |
| **Battery** | Discharge while under CPU load (drain rate not invented) | Batt status=Discharging, CPU load %, batt temperature |
| **Network instability** | Measured packet loss with latency or weak signal | Ping loss %, avg latency ms, Wi-Fi RSSI dBm |
| **System stability** | Repeated diagnostic-tool failures (tool-level, not device-level) | Probe failures, restricted probes, failed probes |

### Confidence and severity

Each correlation carries both a **confidence** level and a **severity** level, computed independently:

- **Confidence** says how well the readable evidence supports the relationship: `High` (≥2 independent sources agree), `Medium` (1 verified + reported/weak), or `Low` (weak-only or single source). A high-confidence finding is not automatically critical.
- **Severity** says how much the relationship matters if it is real: `Critical` → `High` → `Medium` → `Low` → `Informational`. These are ranked 0–4 independently of confidence.

### How to use Device Intelligence

1. Connect an Android device via USB and accept the RSA prompt.
2. In UACC, go to the **Device intelligence** page in the sidebar (added in Phase 2).
3. The page will analyse the last diagnostic result and display correlation cards, one per relationship found.
4. Each card shows the title, severity badge, confidence badge, supporting evidence, what is still unknown, and a recommended investigation step.
5. Use the severity filter (All / Critical / High / Medium / Low / Informational) to focus on particular relationships.
6. Refresh the analysis any time; it re-uses the already-collected data and makes no new ADB calls.

### Known limitations

* No root access, no automatic device modifications.
- No drain-rate measurements are invented from a single sample.
- Battery status must be `Discharging` for the battery correlation to appear.
- The engine only analyses data from the most recent diagnostic run; historical sessions beyond the freshness window (≥180 min) have their confidence lowered and are documented as such.

## Phase 2 intelligence stack

All of it is pure analysis over data the app already collected: no ADB call, probe or file read
runs on the GUI thread.

* **Structured device profile** — identity, software, CPU, GPU, memory, storage, display, battery
  and thermal fields. Every field carries `OBSERVED`, `REPORTED`, `INFERRED`, `UNAVAILABLE` or
  `UNKNOWN`; a blocked value is never filled with a guess.
* **Capability registry** — `SUPPORTED`, `PARTIALLY_SUPPORTED`, `RESTRICTED`, `UNAVAILABLE`,
  `UNKNOWN` or `NOT_TESTED`, derived from the probes that actually ran plus adapter evidence.
* **Manufacturer intelligence** — Xiaomi/Redmi/POCO, Samsung, Pixel, OnePlus/OPPO/realme,
  Motorola and Nothing profiles with OEM properties and verification guidance; generic fallback
  when nothing matches. Existing adapters are reused, not duplicated.
* **Diagnostic reasoning** — contradictions between readable values are reported instead of being
  silently dropped, correlations that share a probe are grouped, and the newest two sessions are
  compared (metric deltas, new and resolved correlations).
* **Explanations** — each finding and correlation answers what happened, why it matters, what the
  evidence is, its confidence and severity, what to investigate next, and what is still unknown.
* **Insights** — actionable observations derived from the profile, capabilities, findings,
  correlations, manufacturer behaviour and recurring history.
* **Optimization intelligence** — recommendations carry evidence, expected benefit, potential
  drawback, compatibility, `SAFE`/`LOW`/`MODERATE`/`RESTRICTED` risk, reversibility and the
  permission required. Nothing is applied automatically, no root or destructive action is
  proposed, and every device change still goes through the existing confirmed, backed-up flow.
* **Reports** — executive summary, profile with provenance, capability matrix, findings,
  correlations, contradictions, insights, risk-classified recommendations, missing evidence and
  the historical comparison, in TXT, JSON and HTML.

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| `adb.exe not found` | Settings → ADB executable → auto-detect or browse to `platform-tools\adb.exe` |
| Device not listed | Accept the RSA prompt, try another cable/port, press Scan devices |
| `unauthorized` | Unlock the phone and allow USB debugging |
| Installer reports a broken venv | Delete `.venv`, run `install.bat` again |
| Need logs | `%APPDATA%\UniversalAndroidControlCenter\app.log` (also in Settings) |
