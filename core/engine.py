"""Apply / verify / roll back logic, bound to ONE device per operation.

Every write: back up that device's original -> write -> read back -> roll back automatically if the
read-back does not match -> record history. All commands of one operation go through a Session
pinned to a single serial, and backups are stored per serial, so switching phones in the UI can
never redirect a running operation or restore one phone's values onto another."""
from __future__ import annotations
import html, json, logging, re, threading, time
from contextlib import contextmanager
from pathlib import Path
from .tweaks import TWEAKS, TWEAK_BY_ID, Tweak, Action
from .adb import AdbError, Result
from . import parsers as P
from .report_storage import resolve_for_write, unique_path

log = logging.getLogger("rac.engine")
VALID = re.compile(r"^[A-Za-z0-9._\-]+$")
PKG = re.compile(r"^[A-Za-z0-9_.]+$")
HOST = re.compile(r"^[A-Za-z0-9.\-:]+$")


class _FallbackSession:
    """Session for ADB test doubles that predate begin_operation()."""

    def __init__(self, adb):
        if not adb.serial:
            raise AdbError("No target Android device selected")
        self.adb, self.serial = adb, adb.serial

    def sh(self, script, **kw):
        return self.adb.sh(script, **kw)


class Engine:
    def __init__(self, adb, store):
        self.adb, self.store, self.lock = adb, store, threading.RLock()
        self._tl = threading.local()

    # ---------- device binding
    @contextmanager
    def operation(self):
        """Pin everything inside the block to the device selected right now (re-entrant)."""
        cur = getattr(self._tl, "sess", None)
        if cur is not None:
            yield cur
            return
        begin = getattr(self.adb, "begin_operation", None)
        sess = begin() if begin else _FallbackSession(self.adb)
        self._tl.sess = sess
        try:
            yield sess
        finally:
            self._tl.sess = None
            end = getattr(self.adb, "end_operation", None)
            if end:
                end(sess)

    def _verify_target_selected(self):
        """Guard against ambiguous target execution."""
        if not self.adb.serial:
            raise AdbError("No target Android device selected")

    def _ds(self, sess):
        """This device's rollback state. (Test doubles without device_state() use the flat layout.)"""
        f = getattr(self.store, "device_state", None)
        return f(sess.serial) if f else self.store.state

    def _hist(self, sess, action, target, old, new, ok, detail=""):
        self.store.add_history(action, target, old, new, ok, detail, serial=sess.serial)

    # ---------- settings primitives
    def read_pairs(self, pairs) -> dict:
        with self.operation() as s:
            script = "\n".join(f'echo "@@{ns}/{k}"; settings get {ns} {k}' for ns, k in pairs)
            r = s.sh(script, check=False)
        out, cur, got = {}, None, False
        for line in r.out.split("\n"):
            if line.startswith("@@"):
                cur, got = line[2:], False
                out[cur] = None
            elif cur and not got:
                v = line.strip()
                out[cur] = None if v in ("null", "") else v
                got = True
        return out

    def write_items(self, items):
        lines = []
        for ns, k, v in items:
            if v is None:
                lines.append(f"settings delete {ns} {k}")
            elif VALID.match(str(v)):
                lines.append(f"settings put {ns} {k} {v}")
            else:
                raise ValueError(f"unsafe value {v!r}")
        with self.operation() as s:
            return s.sh("\n".join(lines))

    @staticmethod
    def _key(ns, k):
        return f"{ns}/{k}"

    def _restore_vals(self, vals: dict):
        return self.write_items([(*key.split("/", 1), v) for key, v in vals.items()])

    # ---------- tweaks
    def read_all(self) -> dict:
        pairs = sorted({(ns, k) for t in TWEAKS for ns, k, _, _ in t.settings})
        return self.read_pairs(pairs)

    def apply(self, t: Tweak, sdk_version: int | None = None):
        with self.lock, self.operation() as s:
            ds = self._ds(s)
            # Check SDK compatibility
            if sdk_version is not None and t.min_sdk > sdk_version:
                return False, f"tweak requires Android SDK {t.min_sdk}+, device has SDK {sdk_version}"
            keys = [self._key(ns, k) for ns, k, _, _ in t.settings]
            pairs = [(ns, k) for ns, k, _, _ in t.settings]
            cur = self.read_pairs(pairs)
            if all(cur.get(self._key(ns, k)) == rec for ns, k, rec, _ in t.settings):
                return True, "already at the recommended value (no change made)"
            orig = ds["originals"]
            orig.setdefault(t.id, {k: cur.get(k) for k in keys})
            self.store.save()
            try:
                r = self.write_items([(ns, k, rec) for ns, k, rec, _ in t.settings])
                new = self.read_pairs(pairs)
                ok = r.ok and all(new.get(self._key(ns, k)) == rec for ns, k, rec, _ in t.settings)
            except Exception as ex:          # device vanished / timeout mid-write
                log.exception("apply failed mid-write")
                r, new, ok = Result(False, str(ex), -1), dict(cur), False
            if not ok:
                try:
                    self._restore_vals(orig[t.id])
                    back = self.read_pairs(pairs)
                except Exception:
                    log.exception("rollback could not reach the device")
                    back = None
                if back is not None and all(back.get(k) == orig[t.id].get(k) for k in keys):
                    orig.pop(t.id, None)     # confirmed restored: the backup is no longer needed
                    msg = f"failed, original restored ({r.out[:120]})"
                elif back is not None:
                    # Read-back succeeded but values don't match original.
                    # Rollback is unconfirmed - values changed differently than expected.
                    # Keep the backup so Revert can fix it later.
                    msg = f"failed AND rollback unconfirmed: backup kept, use Revert ({r.out[:120]})"
                else:
                    # Read-back failed entirely - device state is unknown.
                    # The _restore_vals write may have succeeded or failed;
                    # we cannot verify. Keep the backup for safety and
                    # require manual verification.
                    msg = f"failed, rollback read-back error: backup kept, manual verification required ({r.out[:120]})"
                self.store.save()
            else:
                msg = "applied and verified"
            self._hist(s, "apply", t.id, json.dumps(cur), json.dumps(new), ok, "" if ok else r.out[:300])
            return ok, msg

    def revert(self, t: Tweak):
        with self.lock, self.operation() as s:
            ds = self._ds(s)
            orig = ds["originals"].get(t.id)
            if orig is None:
                return True, "nothing to revert (no backup for this tweak on this device)"
            pairs = [(ns, k) for ns, k, _, _ in t.settings]
            before = self.read_pairs(pairs)
            r = self._restore_vals(orig)
            now = self.read_pairs(pairs)
            ok = r.ok and all(now.get(k) == v for k, v in orig.items())
            if ok:
                ds["originals"].pop(t.id, None)
                self.store.save()
            self._hist(s, "revert", t.id, json.dumps(before), json.dumps(now), ok, "" if ok else r.out[:300])
            return ok, "restored original value" if ok else f"restore failed: {r.out[:120]}"

    def reset_default(self, t: Tweak):
        with self.lock, self.operation() as s:
            ds = self._ds(s)
            pairs = [(ns, k) for ns, k, _, _ in t.settings]
            before = self.read_pairs(pairs)
            r = self.write_items([(ns, k, d) for ns, k, _, d in t.settings])
            now = self.read_pairs(pairs)
            ok = r.ok and all(now.get(self._key(ns, k)) == d for ns, k, _, d in t.settings)
            if ok:
                ds["originals"].pop(t.id, None)
                self.store.save()
            self._hist(s, "reset-default", t.id, json.dumps(before), json.dumps(now), ok, "" if ok else r.out[:300])
            return ok, "set to Android default" if ok else f"failed: {r.out[:120]}"

    # ---------- snapshots (always tied to the device they were taken on)
    @staticmethod
    def _safe_serial(serial):
        return re.sub(r"[^A-Za-z0-9_.-]+", "_", serial)

    def snapshot(self, label="manual") -> str:
        with self.operation() as s:
            ds = self._ds(s)
            vals = self.read_all()
            path = self.store.dir / "snapshots" / f"{time.strftime('%Y%m%d_%H%M%S')}_{self._safe_serial(s.serial)}_{label}.json"
            path.write_text(json.dumps(dict(time=time.time(), serial=s.serial, values=vals, apps=ds["apps"]), indent=2), encoding="utf-8")
            self._hist(s, "backup", path.name, "", "", True)
            return str(path)

    def latest_snapshot(self, serial=None):
        """Newest snapshot taken on THIS device (snapshots from other/unknown devices are skipped)."""
        serial = serial or self.adb.serial
        for p in sorted((self.store.dir / "snapshots").glob("*.json"), reverse=True):
            try:
                if json.loads(p.read_text(encoding="utf-8")).get("serial") == serial:
                    return p
            except Exception:
                continue
        return None

    def restore_snapshot(self, path, allow_unscoped=False):
        with self.lock, self.operation() as s:
            ds = self._ds(s)
            snap = json.loads(Path(path).read_text(encoding="utf-8"))
            snap_serial = snap.get("serial")
            if snap_serial is None and not allow_unscoped:
                return False, "refused: this snapshot has no device serial (made by an older version); it will not be applied automatically"
            if snap_serial is not None and snap_serial != s.serial:
                return False, f"refused: snapshot belongs to {snap_serial}, the selected device is {s.serial}"
            r = self._restore_vals(snap["values"])
            ds["originals"].clear()
            self.store.save()
            self._hist(s, "restore-backup", str(path), "", "", r.ok, "" if r.ok else r.out[:300])
            return r.ok, "settings restored from backup" if r.ok else r.out[:200]

    def restore_all(self):
        with self.lock, self.operation() as s:
            ds, res = self._ds(s), []
            for tid in list(ds["originals"]):
                res.append((tid,) + self.revert(TWEAK_BY_ID[tid]))
            for pkg in list(ds["apps"]):
                res.append((pkg,) + self.restore_app(pkg))
            return res or [("everything", True, "nothing was changed by this app on this device")]

    def reset_all_defaults(self):
        with self.lock, self.operation() as s:
            ds = self._ds(s)
            res = [(t.title,) + self.reset_default(t) for t in TWEAKS]
            for pkg in list(ds["apps"]):
                res.append((pkg,) + self.restore_app(pkg, to_default=True))
            return res

    # ---------- actions
    def run_action(self, a: Action):
        with self.operation() as s:
            r = s.sh(a.script, timeout=60)
            self._hist(s, "action", a.id, "", "", r.ok, r.out[:300])
            return r.ok, (r.out[:200] or "done")

    # ---------- per-app background restriction (appops, user apps only)
    def list_user_apps(self):
        with self.operation() as s:
            r = s.sh(P.PKG_BG, timeout=60, check=False)
        rows = []
        for l in r.out.split("\n"):
            if "|" in l:
                pkg, op = l.split("|", 1)
                m = re.search(r":\s*(\w+)", op)
                rows.append((pkg, m.group(1) if m else "default"))
        return rows

    def restrict_app(self, pkg):
        if not PKG.match(pkg):
            return False, "invalid package name"
        with self.lock, self.operation() as s:
            ds = self._ds(s)
            cur = s.sh(f"cmd appops get {pkg} RUN_ANY_IN_BACKGROUND", check=False).out
            m = re.search(r"RUN_ANY_IN_BACKGROUND:\s*(\w+)", cur)
            orig = m.group(1) if m else "default"
            ds["apps"].setdefault(pkg, orig)
            self.store.save()
            s.sh(f"cmd appops set {pkg} RUN_ANY_IN_BACKGROUND ignore")
            ok = "ignore" in s.sh(f"cmd appops get {pkg} RUN_ANY_IN_BACKGROUND", check=False).out
            if not ok:
                ds["apps"].pop(pkg, None)
                self.store.save()
            self._hist(s, "restrict-bg", pkg, orig, "ignore", ok)
            return ok, "background restricted" if ok else "could not verify change"

    def restore_app(self, pkg, to_default=False):
        if not PKG.match(pkg):
            return False, "invalid package name"
        with self.lock, self.operation() as s:
            ds = self._ds(s)
            mode = "default" if to_default else ds["apps"].get(pkg, "default")
            s.sh(f"cmd appops set {pkg} RUN_ANY_IN_BACKGROUND {mode}")
            ds["apps"].pop(pkg, None)
            self.store.save()
            self._hist(s, "restore-bg", pkg, "ignore", mode, True)
            return True, f"restored to '{mode}'"

    def report_html(self, info, last, compare_rows):
        props = info.get("props", {})
        esc = lambda x: html.escape(str(x))
        rows = lambda it: "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in r) + "</tr>" for r in it)
        cur = self.read_all()
        tw = [(t.title, " / ".join(str(cur.get(self._key(ns, k))) for ns, k, _, _ in t.settings),
               " / ".join(str(rec) for _, _, rec, _ in t.settings), t.level) for t in TWEAKS]
        hist = [(h["time"], h["action"], h["target"], h["ok"], h["detail"]) for h in self.store.read_history(100)]
        css = "body{font-family:Segoe UI,sans-serif;background:#0f1115;color:#e6e8ee;padding:24px}td,th{border:1px solid #232733;padding:6px 10px}table{border-collapse:collapse;margin:12px 0}h2{color:#3d7bff}"
        doc = (f"<html><head><meta charset='utf-8'><style>{css}</style></head><body><h1>Universal Android Control Center report</h1>"
               f"<p>{time.strftime('%Y-%m-%d %H:%M:%S')} | {esc(props.get('ro.product.model'))} ({esc(props.get('ro.product.device'))}) | Android {esc(props.get('ro.build.version.release'))} | {esc(props.get('ro.build.display.id'))}</p>"
               f"<h2>Tweaks</h2><table><tr><th>Tweak</th><th>Current</th><th>Recommended</th><th>Level</th></tr>{rows(tw)}</table>"
               f"<h2>Before / after</h2><table><tr><th>Metric</th><th>Before</th><th>After</th><th>Delta</th></tr>{rows(compare_rows)}</table>"
               f"<h2>Change history</h2><table><tr><th>Time</th><th>Action</th><th>Target</th><th>OK</th><th>Detail</th></tr>{rows(hist)}</table>"
               "<p>Diagnostics are read-only; changes are reversible. No FPS claims are made without a benchmark.</p></body></html>")
        folder, _fallback, _note = resolve_for_write(self.store)
        path = unique_path(folder, f"report_{time.strftime('%Y%m%d_%H%M%S')}.html")
        path.write_text(doc, encoding="utf-8")
        return str(path)
