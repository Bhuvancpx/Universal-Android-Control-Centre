"""Passive performance recorder: collects the monitor's samples, summarises them and writes CSV.
It never touches the phone."""
from __future__ import annotations
import csv, re, time
from pathlib import Path
from . import parsers as P

# (key, label, unit)
SUMMARY_METRICS = [("cpu_pct", "CPU load", "%"), ("cpu_freq_mhz", "CPU frequency (cluster avg)", " MHz"),
                   ("ram_used_pct", "RAM used", "%"), ("ram_avail_mb", "RAM available", " MB"),
                   ("psi_some10", "Memory pressure (PSI some avg10)", ""), ("psi_full10", "Memory pressure (PSI full avg10)", ""),
                   ("batt_temp", "Battery temperature", " °C"), ("zone_max", "Hottest thermal zone", " °C"),
                   ("cur_ma", "Battery current", " mA")]


def cpu_freq_mhz(d):
    f = [p["cur"] / 1000 for p in d.get("policies", []) if p.get("cur")]
    return sum(f) / len(f) if f else None


def cpu_freq_pct(d):
    r = [100.0 * p["cur"] / p["hw_max"] for p in d.get("policies", []) if p.get("cur") and p.get("hw_max")]
    return sum(r) / len(r) if r else None


def flatten(d) -> dict:
    row = {k: d.get(k) for k in ("cpu_pct", "ram_used_pct", "ram_avail_mb", "psi_some10", "psi_full10",
                                 "batt_temp", "batt_level", "batt_status", "cur_ma", "zone_max", "thermal_status")}
    row["cpu_freq_mhz"] = cpu_freq_mhz(d)
    for p in d.get("policies", []):
        row[f"freq_{p['name']}_mhz"] = p["cur"] / 1000 if p.get("cur") else None
    return row


class Recorder:
    def __init__(self):
        self.label, self.samples, self.t0, self.t1, self.active = "", [], None, None, False

    def start(self, label=""):
        self.label, self.samples, self.t0, self.t1, self.active = label.strip(), [], time.time(), None, True

    def add(self, d):
        if self.active:
            self.samples.append(d)

    def stop(self):
        if self.active:
            self.active, self.t1 = False, time.time()

    def elapsed(self):
        return (self.t1 or time.time()) - self.t0 if self.t0 else 0.0

    def summary(self) -> str:
        rows = [flatten(s) for s in self.samples]
        out = [f"Session: {self.label or '(unnamed)'}   {len(rows)} samples over {self.elapsed():.0f} s"]
        for key, name, unit in SUMMARY_METRICS:
            v = [r[key] for r in rows if r.get(key) is not None]
            out.append(f"{name:<36} " + (f"avg {sum(v) / len(v):.1f}{unit}   min {min(v):.1f}{unit}   max {max(v):.1f}{unit}" if v else "not readable on this device"))
        ts = [r["thermal_status"] for r in rows if r.get("thermal_status") is not None]
        out.append(f"{'Worst thermal status':<36} {P.THERMAL_NAMES.get(max(ts), 'n/a') if ts else 'n/a'}")
        out.append("\nThese are system metrics, not an FPS benchmark.")
        return "\n".join(out)

    def default_path(self, folder) -> Path:
        slug = re.sub(r"[^A-Za-z0-9_-]+", "_", self.label)[:40].strip("_")
        return Path(folder) / f"session_{slug + '_' if slug else ''}{time.strftime('%Y%m%d_%H%M%S')}.csv"

    def to_csv(self, path):
        rows = [flatten(s) for s in self.samples]
        freq_cols = sorted({k for r in rows for k in r if k.startswith("freq_")})
        cols = ["cpu_pct", "cpu_freq_mhz"] + freq_cols + ["ram_used_pct", "ram_avail_mb", "psi_some10", "psi_full10",
                                                          "batt_temp", "batt_level", "batt_status", "cur_ma", "zone_max", "thermal_status"]
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["elapsed_s", "time"] + cols)
            for s, r in zip(self.samples, rows):
                w.writerow([round(s["t"] - self.t0, 1), time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(s["t"]))]
                           + [("" if r.get(c) is None else (round(r[c], 2) if isinstance(r[c], float) else r[c])) for c in cols])
        return str(path)
