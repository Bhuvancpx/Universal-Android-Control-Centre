"""Persistent state: per-device rollback backups, change history, snapshots, logs, results, config.
Rebranded to UniversalAndroidControlCenter with automatic migration from legacy RedmiA5ControlCenter.

State schema 2: backups live under state["devices"][serial]. Backups written by older versions were
not tied to any device, so they are QUARANTINED in state["legacy_unscoped"] and never applied to a
phone unless the user explicitly adopts them for one specific device (adopt_legacy)."""
from __future__ import annotations
import json, logging, os, shutil, time
from logging.handlers import RotatingFileHandler
from pathlib import Path

SCHEMA = 2


class Store:
    def __init__(self, base: Path | None = None):
        if base is None:
            appdata = Path(os.environ.get("APPDATA") or Path.home())
            legacy_base = appdata / "RedmiA5ControlCenter"
            base = appdata / "UniversalAndroidControlCenter"
            if not base.exists() and legacy_base.exists():      # migrate legacy files once
                try:
                    shutil.copytree(legacy_base, base)
                except Exception:
                    pass
        base = Path(base)
        self.dir = base
        for sub in ("snapshots", "reports"):
            (base / sub).mkdir(parents=True, exist_ok=True)
        self.state_file, self.hist_file = base / "state.json", base / "history.jsonl"
        self.cfg_file, self.log_file = base / "config.json", base / "app.log"
        self.adb_log_file, self.results_file = base / "adb_commands.log", base / "results.json"
        self.state = self._load(self.state_file, {})
        self._migrate_state()
        self.cfg = self._load(self.cfg_file, {})
        # Initialise the global active theme from persisted config (midnight default).
        from ui.theme import set_theme as _set_theme
        _set_theme(self.cfg.get("theme", "midnight"))

    # ---------- schema / per-device state
    def _migrate_state(self):
        st, moved = self.state, False
        legacy = {}
        for k in ("originals", "apps"):
            v = st.pop(k, None)
            if v:
                legacy[k] = v
                moved = True
        st.pop("game", None)
        if legacy:
            q = st.setdefault("legacy_unscoped", {})
            for k, v in legacy.items():
                q.setdefault(k, {}).update(v)
        st.setdefault("devices", {})
        if st.get("schema") != SCHEMA or moved:
            st["schema"] = SCHEMA
            self.save()

    def device_state(self, serial: str) -> dict:
        """Mutable rollback state for exactly one device."""
        if not serial:
            raise ValueError("device serial required")
        d = self.state["devices"].setdefault(serial, {})
        d.setdefault("originals", {})
        d.setdefault("apps", {})
        return d

    def has_legacy(self) -> bool:
        q = self.state.get("legacy_unscoped") or {}
        return bool(q.get("originals") or q.get("apps"))

    def adopt_legacy(self, serial: str) -> dict:
        """Explicitly assign quarantined legacy backups to ONE device (user-confirmed in the UI)."""
        q, ds = self.state.get("legacy_unscoped") or {}, self.device_state(serial)
        n = {"originals": 0, "apps": 0}
        for k in ("originals", "apps"):
            for key, val in (q.get(k) or {}).items():
                if key not in ds[k]:
                    ds[k][key] = val
                    n[k] += 1
        self.state.pop("legacy_unscoped", None)
        self.save()
        return n

    @staticmethod
    def _load(path: Path, default):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return default

    @staticmethod
    def _dump(path: Path, data):
        """Write *data* to *path* atomically and durably.

        A temporary file is created in the same directory as *path* (so the final
        ``os.replace`` is a same-volume rename), the JSON payload is written to it,
        flushed and fsynced, and only then is it atomically moved over *path*.
        If anything fails before the replace, the temporary file is removed and *path*
        is left untouched.

        Durability note: the data is guaranteed to be on disk before the rename, but
        a system crash after the rename can still lose the write if the containing
        filesystem does not honour fsync (common on some cloud/object stores). This
        is the best guarantee available without a journaling/atomic-write framework.
        """
        tmp = path.with_suffix(path.suffix + ".tmp")
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o666)
        err = None
        try:
            payload = json.dumps(data, indent=2, default=str).encode("utf-8")
            os.write(fd, payload)
            os.fsync(fd)
        except Exception as exc:
            err = exc
        finally:
            try:
                os.close(fd)
            except OSError:
                pass
        if err is not None:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise err
        try:
            tmp.replace(path)
        except Exception as exc:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise exc

    def save(self):
        self._dump(self.state_file, self.state)

    def save_cfg(self):
        self._dump(self.cfg_file, self.cfg)

    # ---------- diagnostics / test results (used by reports)
    def set_result(self, key: str, data):
        res = self._load(self.results_file, {})
        res[key] = dict(time=time.strftime("%Y-%m-%d %H:%M:%S"), data=data)
        self._dump(self.results_file, res)

    def get_results(self) -> dict:
        return self._load(self.results_file, {})

    # ---------- history
    def add_history(self, action, target, old, new, ok, detail="", serial=None):
        rec = dict(time=time.strftime("%Y-%m-%d %H:%M:%S"), serial=serial, action=action, target=target,
                   old=str(old), new=str(new), ok=bool(ok), detail=detail)
        with self.hist_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")

    def read_history(self, limit=300, serial=None):
        try:
            lines = self.hist_file.read_text(encoding="utf-8").splitlines()
        except Exception:
            return []
        # Parse each line, skipping malformed entries
        recs = []
        for line in reversed(lines):
            try:
                rec = json.loads(line)
                recs.append(rec)
            except (json.JSONDecodeError, ValueError):
                # Skip malformed lines rather than losing all history
                continue
        if serial:
            recs = [r for r in recs if r.get("serial") in (serial, None)]
        return recs[:limit]

    def tail(self, path: Path, n=200) -> str:
        try:
            return "\n".join(Path(path).read_text(encoding="utf-8", errors="replace").splitlines()[-n:])
        except Exception:
            return ""

    def tail_log(self, n=200):
        return self.tail(self.log_file, n)


def setup_logging(log_file, adb_log_file=None):
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    for name, path in (("rac", log_file), ("rac.adbcmd", adb_log_file)):
        if not path:
            continue
        lg = logging.getLogger(name)
        lg.setLevel(logging.DEBUG)
        if not any(isinstance(h, RotatingFileHandler) and h.baseFilename == str(Path(path).resolve()) for h in lg.handlers):
            h = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
            h.setFormatter(fmt)
            lg.addHandler(h)
    if adb_log_file:
        logging.getLogger("rac.adbcmd").propagate = False
