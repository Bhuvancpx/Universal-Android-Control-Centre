"""Persistent state: original values (for rollback), change history, snapshots, logs, config."""
from __future__ import annotations
import json, logging, os, sys, tempfile, time
from logging.handlers import RotatingFileHandler
from pathlib import Path


_TEST_DIR = None


def _test_data_dir() -> Path:
    """One throwaway data folder per test process (never the user's real one)."""
    global _TEST_DIR
    if _TEST_DIR is None:
        _TEST_DIR = Path(tempfile.mkdtemp(prefix="uacc-tests-"))
    return _TEST_DIR


class Store:
    def __init__(self):
        # UACC_DATA_DIR points the app at a specific folder. A test process (one
        # that imported unittest) always gets a throwaway folder, so running the
        # suite can never overwrite the user's real config, history or reports.
        base = Path(os.environ["UACC_DATA_DIR"]) if os.environ.get("UACC_DATA_DIR") else None
        if base is None and "unittest" in sys.modules:
            base = _test_data_dir()
        if base is None:
            base = Path(os.environ.get("APPDATA") or Path.home()) / "UniversalAndroidControlCentre"
        self.dir = base
        for sub in ("snapshots", "reports"):
            (base / sub).mkdir(parents=True, exist_ok=True)
        self.state_file, self.hist_file = base / "state.json", base / "history.jsonl"
        self.cfg_file, self.log_file = base / "config.json", base / "app.log"
        self.state = self._load(self.state_file, {})
        for k, v in (("originals", {}), ("apps", {})):
            self.state.setdefault(k, v)
        self.cfg = self._load(self.cfg_file, {})
        # A truncated or hand-edited config may parse to a non-dict; never let
        # that crash the app or overwrite the file with a broken shape.
        if not isinstance(self.cfg, dict):
            self.cfg = {}

    @staticmethod
    def _load(path: Path, default):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return default

    @staticmethod
    def _dump(path: Path, data):
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(path)

    def save(self):
        self._dump(self.state_file, self.state)

    def save_cfg(self):
        self._dump(self.cfg_file, self.cfg)

    def add_history(self, action, target, old, new, ok, detail=""):
        rec = dict(time=time.strftime("%Y-%m-%d %H:%M:%S"), action=action, target=target,
                   old=str(old), new=str(new), ok=bool(ok), detail=detail)
        with self.hist_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")

    def read_history(self, limit=300):
        try:
            lines = self.hist_file.read_text(encoding="utf-8").splitlines()[-limit:]
            return [json.loads(l) for l in reversed(lines)]
        except Exception:
            return []

    # ---------- diagnostic history
    def diag_file(self) -> Path:
        return self.dir / "diagnostic_history.json"

    def save_diagnostic_run(self, run: "DiagnosticRun") -> None:
        """Persist a completed diagnostic run to history (JSONL format)."""
        from core.diagnostics import DiagnosticRun
        lines = []
        # Read existing lines
        try:
            lines = self.diag_file().read_text(encoding="utf-8").splitlines()
        except Exception:
            pass
        # Insert new run at the beginning
        lines.insert(0, json.dumps(run.to_dict()))
        # Keep only the last 50 runs
        lines = lines[:50]
        self.diag_file().write_text("\n".join(lines) + "\n", encoding="utf-8")

    def load_diagnostic_runs(self) -> list:
        """Load persisted diagnostic runs as DiagnosticRun objects."""
        from core.diagnostics import DiagnosticRun
        runs = []
        try:
            for line in self.diag_file().read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    d = json.loads(line)
                    runs.append(DiagnosticRun.from_dict(d))
                except Exception:
                    continue
        except Exception:
            pass
        return runs

    def clear_diagnostic_history(self) -> None:
        """Remove all persisted diagnostic runs. Safe to call when file missing."""
        try:
            self.diag_file().unlink(missing_ok=True)
        except Exception:
            pass

    def tail_log(self, n=200):
        try:
            return "\n".join(self.log_file.read_text(encoding="utf-8", errors="replace").splitlines()[-n:])
        except Exception:
            return ""


def setup_logging(log_file: Path):
    h = RotatingFileHandler(log_file, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger("rac")
    root.setLevel(logging.DEBUG)
    root.addHandler(h)
