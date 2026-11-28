"""Per-device diagnostic session history: save, compare, trends and recurring problems.

Sessions are plain JSON files under ``<data dir>/diagnostics/<serial>/`` so the data stays
local, survives app restarts and can never mix two phones: the serial is part of the path and
is checked again when a session is read.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

from . import APP_VERSION
from .diagnostics import HealthAssessment

log = logging.getLogger("rac.history")

SCHEMA = 1
MAX_SESSIONS = 60          # per device; older files are pruned when a new one is saved
DEFAULT_SESSION_LIMIT = 50
RECURRENCE_WINDOW = 10
RECURRENCE_MIN_RUNS = 3
ACTIONABLE = ("CRITICAL", "HIGH", "MEDIUM", "LOW")
TREND_KEYS = {
    "batt_temp": ("Battery temperature", "°C"),
    "ram_used_pct": ("RAM in use", "%"),
    "storage_free_gb": ("Free storage", "GB"),
    "cpu_pct": ("CPU load", "%"),
    "batt_level": ("Battery level", "%"),
}


def serial_slug(serial: str | None) -> str:
    """Filesystem-safe device folder name. Two different serials can never collide."""
    raw = (serial or "unknown").strip()
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", raw)[:64].strip("._") or "unknown"
    return slug


def _folder(base: Path, serial: str | None, create: bool = True) -> Path:
    """Per-device session folder. Only writers create it: a read must never leave a directory
    behind (a background read that finishes after the data folder is removed used to recreate
    it and break temp-dir cleanup)."""
    folder = Path(base) / "diagnostics" / serial_slug(serial)
    if create:
        folder.mkdir(parents=True, exist_ok=True)
    return folder


def _now() -> datetime:
    return datetime.now(timezone.utc).astimezone()


LEGACY_ID_PREFIX = "legacy-"
_IDENTITY_IGNORED = ("_path", "id")   # runtime-only field and the identity being derived
_WRITE_ATTEMPTS = 8                    # distinct file names tried before a save gives up


# ``session_<YYYYmmdd>_<HHMMSS>[_<microseconds>].json`` is the only shape that may be
# read as a timestamp. Any other name is never interpreted as a date.
_NAME_STAMP = re.compile(r"^session_(\d{8})_(\d{6})(?:_(\d{1,6}))?\.json$", re.IGNORECASE)
_UNORDERABLE = datetime.min.replace(tzinfo=timezone.utc)


def _as_utc(value) -> datetime | None:
    """Normalize one stored timestamp to an aware UTC datetime, or ``None``.

    ISO-8601 (``2026-01-01T00:00:00+00:00``, ``...Z``) and the legacy space-separated
    ``2026-01-01 00:00:00`` form are accepted. A value without an offset is read as
    local time, the same basis ``saved_at`` and the change log are written in, so naive
    and aware records end up on one timeline instead of being compared as text.
    """
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip())
        except (TypeError, ValueError):
            return None
    else:
        return None
    try:
        if parsed.tzinfo is None:
            parsed = parsed.astimezone()       # naive: interpret in local time
        return parsed.astimezone(timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def _name_stamp(path) -> datetime | None:
    """Timestamp encoded in a file name written by ``save_session``, else ``None``."""
    match = _NAME_STAMP.match(Path(path).name)
    if not match:
        return None
    day, clock, fraction = match.group(1), match.group(2), match.group(3) or "0"
    try:
        naive = datetime.strptime(day + clock + f"{int(fraction):06d}", "%Y%m%d%H%M%S%f")
    except ValueError:
        return None
    return _as_utc(naive)


def _session_time(session, path=None) -> datetime | None:
    """Best available timestamp for a stored session, as aware UTC, or ``None``.

    Fallback order: ``saved_at`` (when the file was written), ``saved_at_utc`` (the same
    instant, kept second so Stage 1 ordering of existing records is untouched),
    ``result.timestamp`` (when the run happened), then the timestamp encoded in the file
    name. ``None`` means the record is not orderable by time at all.
    """
    if isinstance(session, dict):
        result = session.get("result")
        for candidate in (session.get("saved_at"),
                          session.get("saved_at_utc"),
                          (result or {}).get("timestamp") if isinstance(result, dict) else None):
            stamp = _as_utc(candidate)
            if stamp is not None:
                return stamp
        if path is None and session.get("_path"):
            path = Path(str(session["_path"]))
    return _name_stamp(path) if path is not None else None


def _order_key(session, path=None) -> tuple:
    """Chronological sort key with a deterministic tie-break.

    A record with no usable timestamp is treated as the oldest; equal timestamps fall
    back to the file name, so newest-first ordering is stable and repeatable.
    """
    name = Path(path).name if path is not None else ""
    if not name and isinstance(session, dict):
        name = Path(str(session.get("_path") or "")).name
    return (_session_time(session, path) or _UNORDERABLE, name)


def _stored_id(session) -> str:
    """The identifier a session carries, or ``""`` when it has none."""
    if not isinstance(session, dict):
        return ""
    value = session.get("id")
    return value.strip() if isinstance(value, str) else ""


def _identity_bytes(session) -> bytes:
    """Canonical, file-name-free description of what a legacy session contains.

    Everything except the runtime ``_path`` and the ``id`` being derived, with keys sorted
    and separators fixed. Copying, moving or renaming a file cannot change it; any real
    difference in recorded content (serial, timestamps, findings, metrics, health) does.
    """
    payload = {}
    if isinstance(session, dict):
        payload = {key: value for key, value in session.items() if key not in _IDENTITY_IGNORED}
    body = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      default=str)
    return (str(payload.get("serial") or "") + "\x1f" + body).encode("utf-8")


def session_id(session) -> str:
    """Stable identity for one stored session.

    A new session carries ``id`` (``uuid4().hex``) and it is returned exactly as stored. A
    legacy session without one gets ``"legacy-" + sha256(canonical payload)[:32]``: the same
    record copied or renamed keeps its identity, while two records whose content differs
    never share one. Two files with an identical canonical payload describe the same run and
    are therefore the same session. Pure: nothing is written, remembered or mutated.
    """
    stored = _stored_id(session)
    if stored:
        return stored
    return LEGACY_ID_PREFIX + hashlib.sha256(_identity_bytes(session)).hexdigest()[:32]


def session_run_at(session) -> datetime | None:
    """When the diagnostic run happened (``result.timestamp``), as aware UTC, or ``None``."""
    result = session.get("result") if isinstance(session, dict) else None
    if not isinstance(result, dict):
        return None
    return _as_utc(result.get("timestamp"))


def session_saved_at(session, path=None) -> datetime | None:
    """When the session was persisted, as aware UTC, or ``None``.

    Fallback order: ``saved_at_utc`` (sessions saved since M5 Stage 2), ``saved_at`` (every
    existing session), ``result.timestamp``, then the timestamp encoded in a valid session
    file name. The file name comes from the stored ``_path`` unless *path* is given.
    """
    if not isinstance(session, dict):
        return None
    for key in ("saved_at_utc", "saved_at"):
        stamp = _as_utc(session.get(key))
        if stamp is not None:
            return stamp
    return _session_time(session, path)


def save_session(base: Path, result, health: HealthAssessment | None,
                 serial: str | None = None, correlations: dict | None = None) -> Path:
    """Persist one diagnostic run for exactly one device and return the file path.

    ``correlations`` is the serialized correlation report for the same run. It is optional so
    older callers keep working; when present, history can compare relationships, not just
    findings.
    """
    serial = serial if serial is not None else getattr(result, "device_serial", "")
    now = _now()          # one clock reading, so local and UTC stamps name the same instant
    payload = {
        "schema": SCHEMA,
        "id": uuid.uuid4().hex,
        "serial": serial or "",
        "saved_at": now.isoformat(),
        "saved_at_utc": now.astimezone(timezone.utc).isoformat(),
        "app_version": APP_VERSION,
        "health": (health.to_dict() if health else
                   HealthAssessment.assess_from_findings(result).to_dict()),
        "metrics": dict(getattr(result, "metrics", {}) or {}),
        "result": result.to_dict(),
    }
    if correlations:
        payload["correlations"] = dict(correlations)
    folder = _folder(base, serial)
    temp = _write_temp(folder, payload)
    try:
        path = _publish_unique(folder, temp, now)
    finally:
        _discard(temp)     # already gone after a hard-link publish; no orphan otherwise
    _prune(folder, serial)  # only after the session itself is durable and in place
    return path


def _write_temp(folder: Path, payload: dict) -> Path:
    """Serialize the whole payload into a temporary file beside the final one.

    The temporary name never matches ``session_*.json``, so a half-written payload can
    never be listed or read as a session, and a failed save leaves the folder as it was.
    """
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handle, name = tempfile.mkstemp(prefix=".session-", suffix=".json.tmp", dir=str(folder))
    temp = Path(name)
    stream = None
    try:
        stream = os.fdopen(handle, "wb")
        with stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        if stream is None:
            try:
                os.close(handle)
            except OSError:
                pass
        _discard(temp)
        raise
    return temp


def _discard(path) -> None:
    """Remove a temporary file, ignoring the case where it is already gone."""
    try:
        Path(path).unlink()
    except FileNotFoundError:
        return
    except OSError:
        log.warning("could not remove temporary session file %s", path)


def _publish(temp: Path, dest: Path) -> bool:
    """Give a complete temporary file the final name, never overwriting an existing file.

    ``os.link`` publishes the already-written payload under the new name and fails with
    ``FileExistsError`` when that name is taken, so a repeated or concurrent save can never
    lose a session. Volumes without hard-link support fall back to ``_publish_with_lock``.
    ``False`` means the name was already taken (retry with the next instant); a real write
    failure is raised, so a failed save is reported instead of silently losing the session.
    """
    try:
        os.link(str(temp), str(dest))
    except FileExistsError:
        return False
    except OSError:
        return _publish_with_lock(temp, dest)
    _discard(temp)                  # the link holds the data; the temporary name is done
    return True


def _publish_with_lock(temp: Path, dest: Path) -> bool:
    """Publish without hard links: claim the name with a lock directory, then rename onto it.

    The lock is ``<session name>.lock``, which is deliberately not a session name, so no
    half-published payload is ever visible as a session: a process killed between claiming
    the name and renaming leaves at most an empty lock directory, never a zero-byte
    ``session_*.json``. Nothing this call did not create is removed, so a writer that ignores
    the lock cannot lose its file to this one.
    """
    lock = dest.with_name(dest.name + ".lock")
    try:
        os.mkdir(str(lock))
    except FileExistsError:
        return False                # another writer claimed this exact instant first
    except OSError:
        log.warning("could not take the publish lock %s", lock, exc_info=True)
        raise
    try:
        if dest.exists():           # a writer that ignores the lock got there first
            return False
        try:
            os.replace(str(temp), str(dest))
        except OSError:
            log.warning("could not publish the session file %s", dest, exc_info=True)
            raise
    finally:
        try:
            os.rmdir(str(lock))
        except OSError:
            log.warning("could not release the publish lock %s", lock)
    return True


def _publish_unique(folder: Path, temp: Path, now: datetime) -> Path:
    """Publish as ``session_<stamp>.json``, retrying with the next instant on collision."""
    for attempt in range(_WRITE_ATTEMPTS):
        stamp = (now + timedelta(microseconds=attempt)).strftime("%Y%m%d_%H%M%S_%f")
        path = folder / f"session_{stamp}.json"
        if _publish(temp, path):
            return path
    raise FileExistsError(
        f"could not create a unique session file in {folder} after {_WRITE_ATTEMPTS} attempts")


def _prune(folder: Path, serial: str | None = None) -> None:
    """Keep the ``MAX_SESSIONS`` newest sessions of this device.

    The retained set is decided with the same chronological key the History page orders by,
    so retention can never delete a session that is shown as newer than one it keeps (a
    copied file can carry a name that contradicts its content). Only readable sessions of
    this device are candidates: an unreadable file, or one that declares another device, is
    left untouched rather than guessed at, and nothing is read while the folder is within the
    limit.
    """
    files = sorted(folder.glob("session_*.json"))
    if len(files) <= MAX_SESSIONS:
        return
    candidates: list[tuple[tuple, Path]] = []
    for path in files:
        data = _read_quietly(path)
        if data is None:
            continue                    # unreadable: never deleted, never counted
        if _foreign(data, serial, folder):
            log.warning("not pruning a session for another device: %s", path)
            continue
        candidates.append((_order_key(data, path), path))
    candidates.sort(key=lambda row: row[0], reverse=True)      # newest first
    for _key, old in candidates[MAX_SESSIONS:]:
        try:
            old.unlink()
        except OSError:
            log.warning("could not prune %s", old)


def load_session(path: Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"not a diagnostic session: {path}")
    return data


def _read_quietly(path: Path) -> dict | None:
    """Payload for ordering, or ``None`` when the file cannot be read at all."""
    try:
        return load_session(path)
    except Exception:
        log.warning("could not read session %s", path, exc_info=True)
        return None


def _foreign(data: dict, serial: str | None, folder: Path) -> bool:
    """Whether a stored record belongs to a different device than this folder.

    The declared serial is normally compared with the caller's serial. When the caller has
    none (a device that reported no serial), the folder itself still names the device, so a
    record that declares a different serial is not treated as that unknown device's history:
    two phones must never be compared just because one of them had no serial to offer.
    """
    declared = data.get("serial") or ""
    if not declared or declared == serial:
        return False
    return serial_slug(declared) != folder.name


def _scan(folder: Path) -> list[tuple[tuple, Path, dict | None]]:
    """Every session file with its payload (``None`` when unreadable), newest first.

    Ordering is chronological from the stored data, never from the file name alone, so
    a legacy or copied name cannot claim to be the newest session.
    """
    rows = []
    for path in sorted(folder.glob("session_*.json")):
        data = _read_quietly(path)
        rows.append((_order_key(data, path), path, data))
    rows.sort(key=lambda row: row[0], reverse=True)
    return rows


def list_session_paths(base: Path, serial: str | None) -> list[Path]:
    """Existing session files, newest first by stored timestamp. Read-only: a missing
    folder yields no paths."""
    return [path for _key, path, _data in _scan(_folder(base, serial, create=False))]


def list_sessions(base: Path, serial: str | None, limit: int = DEFAULT_SESSION_LIMIT,
                  stats: dict | None = None) -> list[dict]:
    """Newest first, skipping unreadable or foreign-device files.

    When *stats* is a dict it is filled with how many stored files were readable, unreadable
    or for another device. A caller can then tell the user that records are being skipped,
    instead of silently showing a shorter history as if it were the whole history. The counts
    cover every stored file, not just the first ``limit`` of them.
    """
    folder = _folder(base, serial, create=False)
    counts = {"total": 0, "readable": 0, "unreadable": 0, "foreign": 0}
    out: list[dict] = []
    for _key, path, data in _scan(folder):
        counts["total"] += 1
        if data is None:
            counts["unreadable"] += 1
            continue                    # already logged by _read_quietly
        if _foreign(data, serial, folder):
            counts["foreign"] += 1
            log.warning("ignoring session for another device in %s", path)
            continue
        counts["readable"] += 1
        if len(out) >= max(1, limit):
            continue                    # counted, but this page does not show it
        data["_path"] = str(path)
        out.append(data)
    if stats is not None:
        stats.update(counts)
    return out


def _finding_map(session: dict) -> dict[str, dict]:
    findings = (session.get("result") or {}).get("findings") or {}
    out: dict[str, dict] = {}
    for rows in findings.values():
        for row in rows:
            row = dict(row)
            # Sessions store DiagnosticFinding.to_dict(); reports use "finding" instead.
            row["finding"] = row.get("finding") or row.get("detected_condition") or ""
            key = f"{row.get('category', '')}|{row['finding']}"
            out[key] = row
    return out


def _timestamp(session: dict) -> str:
    return (session.get("result") or {}).get("timestamp") or session.get("saved_at") or ""


def compare(previous: dict, current: dict) -> dict:
    """Explain what changed between two sessions of the same device."""
    old, new = _finding_map(previous), _finding_map(current)
    added = [new[k] for k in new if k not in old]
    resolved = [old[k] for k in old if k not in new]
    changed = []
    for key in new:
        if key in old and (old[key].get("severity") != new[key].get("severity")
                           or old[key].get("status") != new[key].get("status")):
            changed.append({"before": old[key], "after": new[key]})

    metrics = {}
    old_m, new_m = previous.get("metrics") or {}, current.get("metrics") or {}
    for key, (label, unit) in TREND_KEYS.items():
        a, b = old_m.get(key), new_m.get(key)
        if a is None or b is None:
            continue
        try:
            delta = float(b) - float(a)
        except (TypeError, ValueError):
            continue
        metrics[key] = {"label": label, "unit": unit, "previous": a, "current": b,
                        "delta": round(delta, 2)}

    old_h, new_h = previous.get("health") or {}, current.get("health") or {}
    summary = {}
    for key in ("score", "coverage", "confidence"):
        a, b = old_h.get(key), new_h.get(key)
        if a is None or b is None:
            continue
        summary[key] = {"previous": a, "current": b, "delta": b - a}
    return {
        "previous_at": _timestamp(previous),
        "current_at": _timestamp(current),
        "new": added,
        "resolved": resolved,
        "changed": changed,
        "metric_deltas": metrics,
        "summary_deltas": summary,
    }


def trends(sessions: Sequence[dict]) -> dict[str, dict]:
    """Ascending series per metric for charts. Sessions without a value are skipped."""
    ordered = sorted(sessions, key=_order_key)
    out: dict[str, dict] = {}
    for key, (label, unit) in TREND_KEYS.items():
        points = []
        for session in ordered:
            value = (session.get("metrics") or {}).get(key)
            if value is None:
                continue
            points.append({"at": _timestamp(session), "value": value})
        if points:
            out[key] = {"label": label, "unit": unit, "points": points}
    scores = [{"at": _timestamp(s), "value": (s.get("health") or {}).get("score")}
              for s in ordered if (s.get("health") or {}).get("score") is not None]
    if scores:
        out["score"] = {"label": "Health score", "unit": "", "points": scores}
    return out


def recurring(sessions: Sequence[dict], min_runs: int = RECURRENCE_MIN_RUNS,
              window: int = RECURRENCE_WINDOW) -> list[dict]:
    """Problems seen in at least `min_runs` of the last `window` sessions (newest first)."""
    recent = sorted(sessions, key=_order_key, reverse=True)[:max(1, window)]
    seen: dict[str, dict] = {}
    for session in recent:
        for key, row in _finding_map(session).items():
            if row.get("severity") not in ACTIONABLE:
                continue
            item = seen.setdefault(key, {"key": key, "condition": row.get("finding", ""),
                                         "category": row.get("category", ""), "runs": 0,
                                         "last_severity": row.get("severity"),
                                         "last_at": _timestamp(session)})
            item["runs"] += 1
    return [item for item in seen.values() if item["runs"] >= min_runs]


def latest_and_previous(base: Path, serial: str | None) -> tuple[dict | None, dict | None]:
    sessions = list_sessions(base, serial, limit=2)
    if not sessions:
        return None, None
    if len(sessions) == 1:
        return sessions[0], None
    return sessions[0], sessions[1]


def format_delta(value: float, unit: str = "") -> str:
    sign = "+" if value > 0 else ""
    return f"{sign}{value:g}{unit}"


__all__ = [
    "save_session", "list_sessions", "load_session", "list_session_paths", "compare",
    "trends", "recurring", "latest_and_previous", "serial_slug", "format_delta",
    "session_id", "session_run_at", "session_saved_at",
]
