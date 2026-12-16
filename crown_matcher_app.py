#!/usr/bin/env python3
"""
Crown Matcher - desktop app.

Runs a small server on this PC only (127.0.0.1) and opens the interface in your browser.
Nothing is reachable from other computers. Close the console window to quit.

    python crown_matcher_app.py        (or double-click "Start Crown Matcher.bat")
    Crown Matcher.exe                  (packaged build, no Python needed)
"""
from __future__ import annotations

import sys

VERSION = "1.0.0"


def _pick_and_exit():
    """Child-process mode for the native file dialog: Crown Matcher(.exe) --pick folder|file <initial> <outfile>.
    Runs before the heavy imports so the dialog opens quickly. The result goes to a file, because a
    packaged program may have no usable stdout."""
    kind, initial, outfile = sys.argv[2], sys.argv[3] or None, sys.argv[4]
    try:
        import tkinter as tk
        from tkinter import filedialog
    except ImportError:
        sys.exit(3)
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    if kind == "folder":
        path = filedialog.askdirectory(initialdir=initial, mustexist=True)
    else:
        path = filedialog.askopenfilename(initialdir=initial, filetypes=[
            ("Photos", "*.jpg *.jpeg *.png *.tif *.tiff *.bmp"), ("All files", "*.*")])
    with open(outfile, "w", encoding="utf-8") as f:
        f.write(path or "")
    sys.exit(0)


if __name__ == "__main__" and len(sys.argv) > 4 and sys.argv[1] == "--pick":
    _pick_and_exit()

import contextlib
import csv
import io
import json
import os
import secrets
import socket
import string
import subprocess
import tempfile
import threading
import time
import traceback
import urllib.parse
import webbrowser
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import cv2
import numpy as np

FROZEN = getattr(sys, "frozen", False)  # True inside the packaged Crown Matcher.exe
APP_DIR = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
RES_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))  # bundled files (the interface) live here when packaged
if not FROZEN:
    sys.path.insert(0, str(APP_DIR))
import crown_matcher as cm  # noqa: E402
import oqcam_batch as ob  # noqa: E402

DATA_DIR = Path(os.environ.get("APPDATA") or Path.home()) / ("CrownMatcher" if os.name == "nt" else ".crown_matcher")
CACHE_DIR = DATA_DIR / "silhouette_cache"
SETTINGS_FILE = DATA_DIR / "settings.json"
SHADE_FILE = DATA_DIR / "shade_refs.json"
CRED_FILE = DATA_DIR / "oqcam_config.json"
RUNNING_FILE = DATA_DIR / "running.json"
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp"}
TOKEN = secrets.token_urlsafe(24)  # every API call must carry this; blocks other web pages
DISPLAY_MAX = 2200                 # longest side of the image sent to the viewer

DEFAULTS = {
    "photo": "", "stl_dir": ob.DEFAULT_STL_ROOT, "stl_dir2": "",
    "out_dir": str(Path.home() / "Documents" / "Crown Matcher"),
    "use_shape": True, "use_shade": True, "use_oqcam": True, "sensitivity": 50,
    "background": "plain", "scale_mode": "mat", "px_per_mm": 8.0,
    "mat_w": 420.0, "mat_h": 594.0, "marker": 30.0, "margin": 12.0,
}


# ---------------------------------------------------------------- small helpers
def load_json(path, default):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def save_json(path, obj):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(obj, indent=1))


def thresholds(sensitivity):
    """Slider 0 (strict) .. 100 (lenient) -> auto-accept limits. 50 = the tested defaults."""
    s = min(max(float(sensitivity), 0.0), 100.0)
    lerp = lambda a, b, c: (a + (b - a) * s / 50) if s <= 50 else (b + (c - b) * (s - 50) / 50)
    return round(lerp(0.90, 0.80, 0.70), 3), round(lerp(0.10, 0.04, 0.01), 3)


def credentials():
    cfg = load_json(CRED_FILE, {}) or load_json(APP_DIR / "oqcam_config.json", {})
    return (os.environ.get("OQCAM_BASE_URL") or cfg.get("base_url") or ob.DEFAULT_BASE,
            os.environ.get("OQCAM_CLIENT_ID") or cfg.get("client_id") or "",
            os.environ.get("OQCAM_CLIENT_SECRET") or cfg.get("client_secret") or "")


def oqcam_client():
    base, cid, sec = credentials()
    if not (cid and sec):
        raise RuntimeError("Oqcam isn't set up. Add the API client ID and secret under Oqcam settings.")
    return ob.OqcamClient(base, cid, sec)


def resolve_photo(text):
    p = Path(text.strip().strip('"')) if text else None
    if not p or not p.exists():
        raise RuntimeError("Choose a photo, or a folder that contains the photo.")
    if p.is_dir():
        imgs = [f for f in p.iterdir() if f.suffix.lower() in IMAGE_EXT and f.is_file()]
        if not imgs:
            raise RuntimeError(f"There are no photos in {p}.")
        p = max(imgs, key=lambda f: f.stat().st_mtime)
    return p


def open_in_explorer(path):
    path = str(path)
    if os.name == "nt":
        os.startfile(path)  # noqa: S606 - local folder the user chose
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def native_pick(kind, initial):
    """Native Windows file dialog, shown by a short-lived copy of this program (Tk must own
    its main thread). Returns a path, '' if cancelled, or None if no dialog is available."""
    cmd = [sys.executable] if FROZEN else [sys.executable, str(Path(__file__).resolve())]
    fd, out = tempfile.mkstemp(suffix=".txt")
    os.close(fd)
    try:
        r = subprocess.run(cmd + ["--pick", kind, initial or "", out], timeout=900,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if r.returncode != 0:
            return None
        picked = Path(out).read_text(encoding="utf-8").strip()
        return str(Path(picked)) if picked else ""
    except (OSError, subprocess.TimeoutExpired):
        return None
    finally:
        with contextlib.suppress(OSError):
            os.remove(out)


def list_dir(path, want_files):
    if not path:
        if os.name == "nt":
            drives = [f"{d}:\\" for d in string.ascii_uppercase if os.path.exists(f"{d}:\\")]
            return {"path": "", "parent": None, "dirs": drives, "files": []}
        path = "/"
    p = Path(path)
    if not p.is_dir():
        raise RuntimeError(f"{p} is not a folder.")
    dirs, files = [], []
    with contextlib.suppress(PermissionError):
        for e in sorted(p.iterdir(), key=lambda x: x.name.lower()):
            if e.name.startswith((".", "$")):
                continue
            if e.is_dir():
                dirs.append(e.name)
            elif want_files and e.suffix.lower() in IMAGE_EXT:
                files.append(e.name)
    parent = str(p.parent) if p.parent != p else ("" if os.name == "nt" else None)
    return {"path": str(p), "parent": parent, "dirs": dirs, "files": files}


# ---------------------------------------------------------------- matching job
class Job:
    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        self.state, self.stage, self.progress, self.error = "idle", "", 0.0, None
        self.log, self.notes, self.result, self.version = [], [], None, 0
        self.ctx = {}

    def say(self, stage=None, progress=None, line=None):
        with self.lock:
            if stage is not None:
                self.stage = stage
            if progress is not None:
                self.progress = float(progress)
            if line:
                self.log.append(f"{datetime.now():%H:%M:%S}  {line}")


JOB = Job()


class _ThreadRouter(io.TextIOBase):
    """sys.stdout replacement: output printed by a matching job goes to that job's activity
    log; everything else still goes to the console window."""

    def __init__(self, orig):
        self.orig, self.routes = orig, {}

    def write(self, s):
        return (self.routes.get(threading.get_ident()) or self.orig).write(s)

    def flush(self):
        with contextlib.suppress(Exception):
            self.orig.flush()


class _LogWriter(io.TextIOBase):
    """Collects print() output from the matcher and the Oqcam module into the activity log."""

    def __init__(self, job):
        self.job, self.buf = job, ""

    def write(self, s):
        self.buf += s
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            if line.strip():
                self.job.say(line=line.strip())
        return len(s)


def run_job(cfg, selected, added):
    job = JOB
    if not isinstance(sys.stdout, _ThreadRouter):
        sys.stdout = _ThreadRouter(sys.stdout)
    sys.stdout.routes[threading.get_ident()] = _LogWriter(job)
    try:
        _run(job, cfg, selected, added)
        job.state = "done"
        job.say(stage="Done", progress=1.0)
    except Exception as e:  # report every failure in the interface, in plain words
        job.error = str(e) if isinstance(e, (RuntimeError, ob.OqcamError)) else f"{type(e).__name__}: {e}"
        job.say(line="ERROR " + job.error)
        if not isinstance(e, (RuntimeError, ob.OqcamError)):
            job.say(line=traceback.format_exc().strip().splitlines()[-1])
        job.state = "error"
    finally:
        sys.stdout.routes.pop(threading.get_ident(), None)


def _run(job, cfg, selected, added):
    use_shape, use_shade, use_oqcam = cfg["use_shape"], cfg["use_shade"], cfg["use_oqcam"]
    if not (use_shape or use_shade):
        raise RuntimeError("Turn on STL shape or Shade - at least one is needed to identify crowns.")
    photo = resolve_photo(cfg["photo"])
    out_root = Path(cfg["out_dir"].strip().strip('"'))
    run_dir = out_root / datetime.now().strftime("%Y-%m-%d %H%M%S")
    run_dir.mkdir(parents=True, exist_ok=True)
    roots = [r.strip().strip('"') for r in (cfg["stl_dir"], cfg.get("stl_dir2", "")) if r and r.strip()]
    if not roots:
        raise RuntimeError("Choose the STL folder.")
    for r in roots:
        if not Path(r).is_dir():
            raise RuntimeError(f"STL folder not found: {r}")

    # 1. candidate list
    progress_lib = lambda k, n: job.say(stage=f"Preparing STL outlines {k + 1} of {n}", progress=0.15 + 0.45 * k / max(n, 1))
    if use_oqcam:
        job.say(stage="Reading Oqcam", progress=0.03)
        client = oqcam_client()
        day = date.fromisoformat(cfg["mill_date"])
        found, _ = ob.nests_for_date(client, day)
        nests = {n["id"]: n for n in found}
        if selected is not None:
            nests = {k: v for k, v in nests.items() if k in set(selected)}
        if added:
            extra, missing = ob.resolve_nests(client, added)
            nests.update(extra)
            for m in missing:
                job.say(line=f"Puck {m} was not found in Oqcam")
        if not nests:
            raise RuntimeError(f"No pucks selected for {day}. Load pucks, or pick another milling day.")
        job.say(stage=f"Collecting STL files for {len(nests)} pucks", progress=0.08)
        batch = ob.build_batch(client, nests, roots, run_dir / "batch")
        job.notes = [f"{r['nest_id']}  {r['filename']}: {r['notes']}" for r in batch if r["notes"]]
        lib = cm.build_library(run_dir / "batch", cache_dir=CACHE_DIR, progress=progress_lib)
    else:
        lib = []
        for r in roots:
            job.say(stage=f"Reading STL files in {r}", progress=0.08)
            lib += cm.build_library(r, cache_dir=CACHE_DIR, recursive=True, progress=progress_lib)
    if not lib:
        raise RuntimeError("No usable STL files were found (names need a shade and a 7-digit case number).")
    job.say(line=f"{len(lib)} candidate parts")

    # 2. photo
    job.say(stage="Reading the photo", progress=0.62, line=f"Photo: {photo}")
    img = cm.imread(photo)
    if img is None:
        raise RuntimeError(f"Could not open the photo {photo}.")
    if cfg["scale_mode"] == "mat":
        try:
            rect, keepout = cm.rectify(img, float(cfg["mat_w"]), float(cfg["mat_h"]), float(cfg["marker"]),
                                       float(cfg["margin"]))
        except RuntimeError as e:
            raise RuntimeError(f"{e}. Make sure all four corner markers are in the photo, "
                               "or switch Scale to Fixed under Advanced.") from None
    else:
        s = cm.PPM / float(cfg["px_per_mm"])
        rect, keepout = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC), None
    job.say(stage="Finding crowns in the photo", progress=0.68)
    dets = cm.detect(rect, cm.PPM, keepout, texture_mm=1.5 if cfg["background"] == "carbon" else 0.3)
    if not dets:
        raise RuntimeError("No crowns were found in the photo. Check the lighting and the Background setting.")
    job.say(line=f"{len(dets)} crowns found in the photo")

    # 3. matching
    ok_iou, ok_margin = thresholds(cfg["sensitivity"])
    job.say(stage="Matching crowns to cases", progress=0.75)
    if use_shape:
        rows, _, learned = cm.run_matching(dets, lib, use_color=use_shade, ok_iou=ok_iou, ok_margin=ok_margin)
        if learned:
            saved = load_json(SHADE_FILE, {})
            saved.update(learned)
            save_json(SHADE_FILE, saved)
        mode = "shape"
    else:
        refs = load_json(SHADE_FILE, {})
        if not refs:
            raise RuntimeError("Shade-only needs shade colours from an earlier run with STL shape turned on, "
                               "taken under the same camera and lights.")
        rows = cm.shade_groups(dets, lib, refs)
        mode = "shade"

    # colour reading per crown, shown to the reviewer next to the puck shade
    refs = load_json(SHADE_FILE, {}) if use_shade else {}
    looks = {}
    if refs:
        for d in dets:
            if d.lab is not None:
                looks[d.idx] = min(refs, key=lambda sh: float(np.linalg.norm(d.lab - np.asarray(refs[sh]))))

    # 4. save + prepare the viewer
    job.say(stage="Saving results", progress=0.95)
    cm.write_csv(rows, run_dir / "matches.csv")
    cm.annotate(rect, dets, rows, run_dir / "annotated.jpg")
    scale = min(1.0, DISPLAY_MAX / max(rect.shape[:2]))
    disp = cv2.resize(rect, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else rect
    jpg = cv2.imencode(".jpg", disp, [cv2.IMWRITE_JPEG_QUALITY, 86])[1].tobytes()
    crowns = []
    for d, r in zip(dets, rows):
        poly = cv2.approxPolyDP(d.contour, 1.5, True).reshape(-1, 2) * scale
        x, y, w, h = cv2.boundingRect(d.contour)
        crowns.append(dict(r, poly=np.round(poly, 1).tolist(), bbox=[x * scale, y * scale, w * scale, h * scale],
                           area_mm2=round(d.shape.area, 1), looks_like=looks.get(d.idx, ""), decision=None))
    with job.lock:
        job.ctx = dict(rect=rect, dets=dets, rows=rows, lib=lib, run_dir=run_dir, jpg=jpg)
        job.result = dict(mode=mode, crowns=crowns, image={"w": disp.shape[1], "h": disp.shape[0]},
                          run_dir=str(run_dir), photo=str(photo), candidates=len(lib),
                          thresholds={"iou": ok_iou, "margin": ok_margin})
        job.version += 1
    job.say(line=f"Saved to {run_dir}")


def apply_decision(det, cand):
    """Reviewer picks a case (cand index) or marks the crown as no match (cand None)."""
    ctx, res = JOB.ctx, JOB.result
    if not ctx:
        raise RuntimeError("There are no results to review yet.")
    for row, crown in zip(ctx["rows"], res["crowns"]):
        if row["det"] != det:
            continue
        if cand is None:
            upd = dict(status="NO MATCH", case="", shade="", file="", nest_id="", part_id="", cand=None, iou=0)
        else:
            k = ctx["lib"][int(cand)]
            iou = next((a["iou"] for a in row.get("alts", []) if a["cand"] == int(cand)), 0)
            upd = dict(status="CONFIRMED", case=k.case, shade=k.shade, file=k.file, nest_id=k.nest_id,
                       part_id=k.part_id, cand=int(cand), iou=iou)
        row.update(upd)
        crown.update(upd)
        crown["decision"] = "none" if cand is None else "confirmed"
        return crown
    raise RuntimeError(f"Crown {det} is not in the results.")


def export(ok_iou, ok_margin):
    ctx = JOB.ctx
    if not ctx:
        raise RuntimeError("There are no results to export yet.")
    rows = []
    for row in ctx["rows"]:
        r = dict(row)
        if r["status"] in ("OK", "REVIEW"):  # slider may have moved since the run
            r["status"] = "OK" if r["iou"] >= ok_iou and r["margin"] >= ok_margin else "REVIEW"
        rows.append(r)
    run_dir = ctx["run_dir"]
    cm.write_csv(rows, run_dir / "matches.csv")
    cm.annotate(ctx["rect"], ctx["dets"], rows, run_dir / "annotated.jpg")
    by_case = {}
    for r in rows:
        if r["case"] and r["status"] in ("OK", "CONFIRMED"):
            by_case.setdefault(r["case"], []).append(str(r["det"]))
    with open(run_dir / "sort_list.csv", "w", newline="") as f:  # one line per case for the sorting bench
        w = csv.writer(f)
        w.writerow(["case", "crowns on mat"])
        for case in sorted(by_case):
            w.writerow([case, " ".join(by_case[case])])
    return {"run_dir": str(run_dir), "files": ["matches.csv", "annotated.jpg", "sort_list.csv"]}


# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "CrownMatcher"

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        data = json.dumps(body).encode() if ctype == "application/json" else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _ok_origin(self, query):
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):  # DNS-rebinding guard
            return False
        return self.headers.get("X-CM-Token") == TOKEN or query.get("t") == TOKEN

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        if u.path in ("/", "/index.html"):
            if (self.headers.get("Host") or "").split(":")[0] not in ("127.0.0.1", "localhost"):
                return self._send(403, {"error": "forbidden"})
            html = (RES_DIR / "crown_matcher_ui.html").read_text(encoding="utf-8").replace("__CM_TOKEN__", TOKEN)
            return self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
        if u.path == "/ping":  # lets a second launch find this window instead of starting another
            return self._send(200, {"app": "crown-matcher", "version": VERSION})
        if not self._ok_origin(q):
            return self._send(403, {"error": "forbidden"})
        try:
            if u.path == "/api/settings":
                s = dict(DEFAULTS, **load_json(SETTINGS_FILE, {}))
                s["mill_date"] = str(date.today() - timedelta(days=1))
                return self._send(200, s)
            if u.path == "/api/oqcam/status":
                base, cid, sec = credentials()
                return self._send(200, {"configured": bool(cid and sec), "base_url": base,
                                        "client_id": (cid[:4] + "…" + cid[-2:]) if len(cid) > 8 else cid})
            if u.path == "/api/job":
                since = int(q.get("since", 0))
                with JOB.lock:
                    return self._send(200, {"state": JOB.state, "stage": JOB.stage, "progress": JOB.progress,
                                            "error": JOB.error, "log": JOB.log[since:], "log_len": len(JOB.log),
                                            "notes": JOB.notes, "version": JOB.version})
            if u.path == "/api/result":
                return self._send(200, JOB.result or {})
            if u.path == "/api/image":
                return self._send(200, JOB.ctx.get("jpg", b""), "image/jpeg") if JOB.ctx else self._send(404, {})
            if u.path == "/api/listdir":
                return self._send(200, list_dir(q.get("path", ""), q.get("files") == "1"))
            return self._send(404, {"error": "not found"})
        except Exception as e:
            return self._send(400, {"error": str(e)})

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        if not self._ok_origin({}):
            return self._send(403, {"error": "forbidden"})
        try:
            if u.path == "/api/upload_photo":  # photo dropped onto the viewer
                name = Path(urllib.parse.unquote(self.headers.get("X-Filename", "photo.jpg"))).name
                dest = DATA_DIR / "dropped" / f"{datetime.now():%Y%m%d_%H%M%S}_{name}"
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(self._body())
                return self._send(200, {"path": str(dest)})
            body = json.loads(self._body() or b"{}")
            if u.path == "/api/settings":
                keep = {k: body[k] for k in DEFAULTS if k in body}
                save_json(SETTINGS_FILE, keep)
                return self._send(200, {"saved": True})
            if u.path == "/api/browse":
                p = native_pick(body.get("kind", "folder"), body.get("initial", ""))
                return self._send(200, {"available": p is not None, "path": p or ""})
            if u.path == "/api/oqcam/credentials":
                cur = load_json(CRED_FILE, {})
                cur["base_url"] = body.get("base_url") or cur.get("base_url") or ob.DEFAULT_BASE
                if body.get("client_id"):
                    cur["client_id"] = body["client_id"].strip()
                if body.get("client_secret"):
                    cur["client_secret"] = body["client_secret"]
                save_json(CRED_FILE, cur)
                return self._send(200, {"saved": True})
            if u.path == "/api/oqcam/test":
                c = oqcam_client()
                c.token()
                c.get("nests", limit=1, approval_status="approved")
                return self._send(200, {"ok": True})
            if u.path == "/api/pucks":
                day = date.fromisoformat(body["date"])
                found, newer = ob.nests_for_date(oqcam_client(), day)
                pucks = []
                for n in sorted(found, key=lambda n: n.get("updated", "")):
                    t = ob.parse_ts(n.get("updated"))
                    pucks.append({"id": n.get("id"), "time": f"{t.astimezone():%H:%M}" if t else "",
                                  "parts": len(n.get("parts") or []), "shades": n.get("preferred_stock_shades") or []})
                return self._send(200, {"pucks": pucks, "newer": newer})
            if u.path == "/api/run":
                if JOB.state == "running":
                    return self._send(409, {"error": "A match is already running."})
                cfg = dict(DEFAULTS, **body.get("settings", {}))
                JOB.reset()
                JOB.state = "running"
                threading.Thread(target=run_job, args=(cfg, body.get("selected"), body.get("added") or []),
                                 daemon=True).start()
                return self._send(200, {"started": True})
            if u.path == "/api/review":
                return self._send(200, apply_decision(int(body["det"]), body.get("cand")))
            if u.path == "/api/export":
                return self._send(200, export(float(body["ok_iou"]), float(body["ok_margin"])))
            if u.path == "/api/open":
                open_in_explorer(body["path"])
                return self._send(200, {"opened": True})
            return self._send(404, {"error": "not found"})
        except Exception as e:
            return self._send(400, {"error": str(e)})


def free_port(preferred=8765):
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", preferred))
            return preferred
        except OSError:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]


def already_running():
    """If Crown Matcher is already open, return its address."""
    info = load_json(RUNNING_FILE, {})
    port = info.get("port")
    if not port:
        return None
    try:
        import urllib.request
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/ping", timeout=1.5) as r:
            if json.loads(r.read()).get("app") == "crown-matcher":
                return f"http://127.0.0.1:{port}/"
    except (OSError, ValueError):
        pass
    return None


def main():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        with contextlib.suppress(Exception):
            import ctypes
            ctypes.windll.kernel32.SetConsoleTitleW("Crown Matcher")
    existing = None if os.environ.get("CM_PORT") else already_running()
    if existing:
        print(f"Crown Matcher is already open at {existing} - showing it in your browser.")
        if not os.environ.get("CM_NO_BROWSER"):
            webbrowser.open(existing)
        return
    port = int(os.environ.get("CM_PORT") or free_port())
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    save_json(RUNNING_FILE, {"port": port, "pid": os.getpid()})
    url = f"http://127.0.0.1:{port}/"
    print(f"Crown Matcher {VERSION} is running at {url}\n"
          "Keep this window open while you work. Close it to quit.")
    if not os.environ.get("CM_NO_BROWSER"):
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        with contextlib.suppress(OSError):
            if load_json(RUNNING_FILE, {}).get("pid") == os.getpid():
                RUNNING_FILE.unlink()


if __name__ == "__main__":
    main()
