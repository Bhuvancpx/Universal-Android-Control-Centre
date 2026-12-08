"""Apply / verify / roll back logic. Every write: back up original -> write -> read back ->
roll back automatically if the read-back does not match -> record history."""
from __future__ import annotations
import html, json, logging, re, threading, time
from pathlib import Path
from .tweaks import TWEAKS, TWEAK_BY_ID, Tweak, Action
from . import parsers as P

log = logging.getLogger("rac.engine")
VALID = re.compile(r"^[A-Za-z0-9._\-]+$")
PKG = re.compile(r"^[A-Za-z0-9_.]+$")
HOST = re.compile(r"^[A-Za-z0-9.\-:]+$")


class Engine:
    def __init__(self, adb, store):
        self.adb, self.store, self.lock = adb, store, threading.RLock()

    # ---------- settings primitives
    def read_pairs(self, pairs) -> dict:
        script = "\n".join(f'echo "@@{ns}/{k}"; settings get {ns} {k}' for ns, k in pairs)
        r = self.adb.sh(script, check=False)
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
        return self.adb.sh("\n".join(lines))

    @staticmethod
    def _key(ns, k):
        return f"{ns}/{k}"

    def _restore_vals(self, vals: dict):
        return self.write_items([(*key.split("/", 1), v) for key, v in vals.items()])

    # ---------- tweaks
    def read_all(self) -> dict:
        pairs = sorted({(ns, k) for t in TWEAKS for ns, k, _, _ in t.settings})
        return self.read_pairs(pairs)

    def apply(self, t: Tweak):
        with self.lock:
            keys = [self._key(ns, k) for ns, k, _, _ in t.settings]
            cur = self.read_pairs([(ns, k) for ns, k, _, _ in t.settings])
            if all(cur.get(self._key(ns, k)) == rec for ns, k, rec, _ in t.settings):
                return True, "already at the recommended value (no change made)"
            orig = self.store.state["originals"]
            orig.setdefault(t.id, {k: cur.get(k) for k in keys})
            self.store.save()
            r = self.write_items([(ns, k, rec) for ns, k, rec, _ in t.settings])
            new = self.read_pairs([(ns, k) for ns, k, _, _ in t.settings])
            ok = r.ok and all(new.get(self._key(ns, k)) == rec for ns, k, rec, _ in t.settings)
            if not ok:
                self._restore_vals(orig.pop(t.id))
                self.store.save()
            self.store.add_history("apply", t.id, json.dumps(cur), json.dumps(new), ok, "" if ok else r.out[:300])
            return ok, "applied and verified" if ok else f"failed, original restored ({r.out[:120]})"

    def revert(self, t: Tweak):
        with self.lock:
            orig = self.store.state["originals"].get(t.id)
            if orig is None:
                return True, "nothing to revert (no backup for this tweak)"
            before = self.read_pairs([(ns, k) for ns, k, _, _ in t.settings])
            r = self._restore_vals(orig)
            now = self.read_pairs([(ns, k) for ns, k, _, _ in t.settings])
            ok = r.ok and all(now.get(k) == v for k, v in orig.items())
            if ok:
                self.store.state["originals"].pop(t.id, None)
                self.store.save()
            self.store.add_history("revert", t.id, json.dumps(before), json.dumps(now), ok, "" if ok else r.out[:300])
            return ok, "restored original value" if ok else f"restore failed: {r.out[:120]}"

    def reset_default(self, t: Tweak):
        with self.lock:
            before = self.read_pairs([(ns, k) for ns, k, _, _ in t.settings])
            r = self.write_items([(ns, k, d) for ns, k, _, d in t.settings])
            now = self.read_pairs([(ns, k) for ns, k, _, _ in t.settings])
            ok = r.ok and all(now.get(self._key(ns, k)) == d for ns, k, _, d in t.settings)
            if ok:
                self.store.state["originals"].pop(t.id, None)
                self.store.save()
            self.store.add_history("reset-default", t.id, json.dumps(before), json.dumps(now), ok, "" if ok else r.out[:300])
            return ok, "set to Android default" if ok else f"failed: {r.out[:120]}"

    # ---------- snapshots
    def snapshot(self, label="manual") -> str:
        vals = self.read_all()
        path = self.store.dir / "snapshots" / f"{time.strftime('%Y%m%d_%H%M%S')}_{label}.json"
        path.write_text(json.dumps(dict(time=time.time(), values=vals, apps=self.store.state["apps"]), indent=2), encoding="utf-8")
        self.store.add_history("backup", str(path.name), "", "", True)
        return str(path)

    def latest_snapshot(self):
        snaps = sorted((self.store.dir / "snapshots").glob("*.json"))
        return snaps[-1] if snaps else None

    def restore_snapshot(self, path):
        with self.lock:
            snap = json.loads(Path(path).read_text(encoding="utf-8"))
            r = self._restore_vals(snap["values"])
            self.store.state["originals"].clear()
            self.store.save()
            self.store.add_history("restore-backup", str(path), "", "", r.ok, "" if r.ok else r.out[:300])
            return r.ok, "settings restored from backup" if r.ok else r.out[:200]

    def restore_all(self):
        res = []
        for tid in list(self.store.state["originals"]):
            res.append((tid,) + self.revert(TWEAK_BY_ID[tid]))
        for pkg in list(self.store.state["apps"]):
            res.append((pkg,) + self.restore_app(pkg))
        return res or [("everything", True, "nothing was changed by this app")]

    def reset_all_defaults(self):
        res = [(t.title,) + self.reset_default(t) for t in TWEAKS]
        for pkg in list(self.store.state["apps"]):
            res.append((pkg,) + self.restore_app(pkg, to_default=True))
        return res

    # ---------- actions
    def run_action(self, a: Action):
        r = self.adb.sh(a.script, timeout=60)
        self.store.add_history("action", a.id, "", "", r.ok, r.out[:300])
        return r.ok, (r.out[:200] or "done")

    # ---------- per-app background restriction (appops, user apps only)
    def list_user_apps(self):
        r = self.adb.sh(P.PKG_BG, timeout=60, check=False)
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
        with self.lock:
            cur = self.adb.sh(f"cmd appops get {pkg} RUN_ANY_IN_BACKGROUND", check=False).out
            m = re.search(r"RUN_ANY_IN_BACKGROUND:\s*(\w+)", cur)
            orig = m.group(1) if m else "default"
            self.store.state["apps"].setdefault(pkg, orig)
            self.store.save()
            self.adb.sh(f"cmd appops set {pkg} RUN_ANY_IN_BACKGROUND ignore")
            ok = "ignore" in self.adb.sh(f"cmd appops get {pkg} RUN_ANY_IN_BACKGROUND", check=False).out
            if not ok:
                self.store.state["apps"].pop(pkg, None); self.store.save()
            self.store.add_history("restrict-bg", pkg, orig, "ignore", ok)
            return ok, "background restricted" if ok else "could not verify change"

    def restore_app(self, pkg, to_default=False):
        if not PKG.match(pkg):
            return False, "invalid package name"
        with self.lock:
            mode = "default" if to_default else self.store.state["apps"].get(pkg, "default")
            self.adb.sh(f"cmd appops set {pkg} RUN_ANY_IN_BACKGROUND {mode}")
            self.store.state["apps"].pop(pkg, None); self.store.save()
            self.store.add_history("restore-bg", pkg, "ignore", mode, True)
            return True, f"restored to '{mode}'"

    # ---------- reports
    def report_html(self, info, last, compare_rows):
        props = info.get("props", {})
        esc = lambda x: html.escape(str(x))
        rows = lambda it: "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in r) + "</tr>" for r in it)
        cur = self.read_all()
        tw = [(t.title, " / ".join(str(cur.get(self._key(ns, k))) for ns, k, _, _ in t.settings),
               " / ".join(str(rec) for _, _, rec, _ in t.settings), t.level) for t in TWEAKS]
        hist = [(h["time"], h["action"], h["target"], h["ok"], h["detail"]) for h in self.store.read_history(100)]
        css = "body{font-family:Segoe UI,sans-serif;background:#12141a;color:#e6e8ee;padding:24px}td,th{border:1px solid #2b3040;padding:6px 10px}table{border-collapse:collapse;margin:12px 0}h2{color:#6ea8ff}"
        doc = (f"<html><head><meta charset='utf-8'><style>{css}</style></head><body><h1>Universal Android Control Centre report</h1>"
               f"<p>{time.strftime('%Y-%m-%d %H:%M:%S')} | {esc(props.get('ro.product.model'))} ({esc(props.get('ro.product.device'))}) | Android {esc(props.get('ro.build.version.release'))} | {esc(props.get('ro.build.display.id'))}</p>"
               f"<h2>Tweaks</h2><table><tr><th>Tweak</th><th>Current</th><th>Recommended</th><th>Level</th></tr>{rows(tw)}</table>"
               f"<h2>Before / after</h2><table><tr><th>Metric</th><th>Before</th><th>After</th><th>Delta</th></tr>{rows(compare_rows)}</table>"
               f"<h2>Change history</h2><table><tr><th>Time</th><th>Action</th><th>Target</th><th>OK</th><th>Detail</th></tr>{rows(hist)}</table>"
               "<p>Diagnostics are read-only; changes are reversible. No FPS claims are made without a benchmark.</p></body></html>")
        path = self.store.dir / "reports" / f"report_{time.strftime('%Y%m%d_%H%M%S')}.html"
        path.write_text(doc, encoding="utf-8")
        return str(path)
