"""Where generated reports are stored: default folder, user choice, validation and persistence.

The preference lives in the existing ``config.json`` (``store.cfg``) under one key, so unrelated
settings are never touched. Every folder is validated before it is used and every report is
written to a name that does not exist yet, so a generated report is never lost or overwritten.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

DEFAULT_FOLDER = "reports"
CFG_KEY = "report_dir"

STATE_OK = "ok"
STATE_MISSING = "missing"
STATE_FILE = "file"
STATE_DRIVE = "drive"
STATE_DENIED = "denied"
STATE_INVALID = "invalid"

MESSAGES = {
    STATE_INVALID: "Enter a folder path, or use Browse to pick one.",
    STATE_MISSING: "does not exist yet.",
    STATE_FILE: "That path points to a file, not a folder. Choose a folder.",
    STATE_DRIVE: "That drive is not available. Connect it or choose another folder.",
    STATE_DENIED: "Windows denied write access to this folder. Choose another one.",
}


class ReportStorageError(OSError):
    """No usable folder for a generated report (drive removed, read-only, permission denied)."""


def default_dir(store) -> Path:
    """Sensible default: the app's own data folder, next to backups and logs."""
    base = getattr(store, "dir", None) or Path.cwd()
    return Path(base) / DEFAULT_FOLDER


def stored_value(store) -> str:
    cfg = getattr(store, "cfg", None) or {}
    return str(cfg.get(CFG_KEY) or "").strip()


def normalize(raw) -> Path | None:
    """Turn typed/pasted text into a path: quotes, %VARS% and ~ are resolved."""
    text = str(raw or "").strip().strip('"').strip("'").strip()
    if not text:
        return None
    try:
        text = os.path.expandvars(os.path.expanduser(text)).strip()
    except (OSError, ValueError):
        return None
    if not text:
        return None
    try:
        return Path(text)
    except (OSError, ValueError):
        return None


def configured_dir(store) -> Path:
    """The folder reports currently go to (never raises, even for a stale config value)."""
    path = normalize(stored_value(store))
    return path if path is not None else default_dir(store)


def remember(store, path) -> Path:
    """Persist the choice in config.json without disturbing any other setting."""
    folder = normalize(path)
    if folder is None:
        raise ValueError("empty report folder")
    cfg = getattr(store, "cfg", None)
    if cfg is None:
        raise ReportStorageError("this build has no configuration store")
    cfg[CFG_KEY] = str(folder)
    store.save_cfg()
    return folder


def forget(store) -> Path:
    """Reset to the default folder (removes only our own key)."""
    cfg = getattr(store, "cfg", None)
    if cfg is not None and CFG_KEY in cfg:
        cfg.pop(CFG_KEY, None)
        store.save_cfg()
    return default_dir(store)


def _drive_missing(path: Path) -> bool:
    """True for ``Z:\\...`` when that drive is not mounted (a common 'unavailable drive' case)."""
    if os.name != "nt":
        return False
    drive = path.drive
    if not drive:
        return False
    if len(drive) == 2 and drive[1] == ":":
        return not os.path.exists(drive + "\\")
    return False


def _writable(folder: Path) -> bool:
    """Probe with a real temporary file: os.access() is unreliable on Windows."""
    try:
        fd, name = tempfile.mkstemp(prefix=".uacc-write-test-", dir=str(folder))
    except OSError:
        return False
    try:
        os.close(fd)
    except OSError:
        pass
    try:
        os.unlink(name)
    except OSError:
        pass
    return True


def _make_folder(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def inspect(path) -> tuple[str, str]:
    """Read-only check of a folder path: (state, human readable message)."""
    folder = normalize(path)
    if folder is None:
        return STATE_INVALID, MESSAGES[STATE_INVALID]
    if _drive_missing(folder):
        return STATE_DRIVE, MESSAGES[STATE_DRIVE]
    try:
        exists = folder.exists()
    except OSError as ex:
        return STATE_INVALID, f"This path cannot be used: {ex}"
    if not exists:
        return STATE_MISSING, f"{folder} {MESSAGES[STATE_MISSING]}"
    try:
        if not folder.is_dir():
            return STATE_FILE, MESSAGES[STATE_FILE]
    except OSError as ex:
        return STATE_INVALID, f"This path cannot be used: {ex}"
    if not _writable(folder):
        return STATE_DENIED, MESSAGES[STATE_DENIED]
    return STATE_OK, f"Reports are saved in {folder}"


def prepare(path, create: bool = False) -> tuple[Path | None, str, str]:
    """Validate a folder, optionally creating it. Returns (path or None, state, message)."""
    folder = normalize(path)
    if folder is None:
        return None, STATE_INVALID, MESSAGES[STATE_INVALID]
    if _drive_missing(folder):
        return None, STATE_DRIVE, MESSAGES[STATE_DRIVE]
    try:
        if folder.exists():
            if not folder.is_dir():
                return None, STATE_FILE, MESSAGES[STATE_FILE]
            if not _writable(folder):
                return None, STATE_DENIED, MESSAGES[STATE_DENIED]
            return folder, STATE_OK, f"Reports are saved in {folder}"
        if not create:
            return None, STATE_MISSING, f"{folder} {MESSAGES[STATE_MISSING]}"
        try:
            _make_folder(folder)
        except PermissionError:
            return None, STATE_DENIED, f"Windows denied permission to create {folder}. Choose another folder."
        except OSError as ex:
            return None, STATE_INVALID, f"Could not create {folder}: {ex}"
        if not _writable(folder):
            return None, STATE_DENIED, MESSAGES[STATE_DENIED]
        return folder, STATE_OK, f"Folder created. Reports are saved in {folder}"
    except OSError as ex:
        return None, STATE_INVALID, f"This path cannot be used: {ex}"


def unique_path(folder, filename) -> Path:
    """Never overwrite: ``name.txt`` -> ``name_1.txt`` -> ``name_2.txt`` ..."""
    folder = Path(folder)
    name = Path(str(filename)).name
    stem, suffix = Path(name).stem, Path(name).suffix
    candidate = folder / name
    counter = 1
    while candidate.exists():
        candidate = folder / f"{stem}_{counter}{suffix}"
        counter += 1
        if counter > 9999:
            raise ReportStorageError(f"too many files named like {name} in {folder}")
    return candidate


def resolve_for_write(store) -> tuple[Path, bool, str]:
    """Folder for a new report: the configured one, or the default if it is unavailable.

    Never returns a folder that cannot be written. When the configured folder fails, the report
    goes to the default folder and a message explains that, so nothing is discarded silently.
    """
    primary = configured_dir(store)
    folder, state, message = prepare(primary, create=True)
    if folder is not None:
        return folder, False, ""
    fallback = default_dir(store)
    fallback_folder, _state, fallback_message = prepare(fallback, create=True)
    if fallback_folder is None:
        raise ReportStorageError(
            f"No usable report folder. {message} The default folder is also unavailable: "
            f"{fallback_message}")
    reason = message or MESSAGES.get(state, "the folder is unavailable")
    return fallback_folder, True, (f"{reason} The report was saved to the default folder "
                                   f"{fallback_folder} instead.")
