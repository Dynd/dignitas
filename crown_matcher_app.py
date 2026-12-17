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
import nest_reports as nr  # noqa: E402

DATA_DIR = Path(os.environ.get("APPDATA") or Path.home()) / ("CrownMatcher" if os.name == "nt" else ".crown_matcher")
CACHE_DIR = DATA_DIR / "silhouette_cache"
SETTINGS_FILE = DATA_DIR / "settings.json"
SHADE_FILE = DATA_DIR / "shade_refs.json"
REPORT_CACHE = DATA_DIR / "report_cache.json"
RUNNING_FILE = DATA_DIR / "running.json"
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp"}
TOKEN = secrets.token_urlsafe(24)  # every API call must carry this; blocks other web pages
DISPLAY_MAX = 2200                 # longest side of the image sent to the viewer

DEFAULT_STL_DIR = r"Z:\Core Files Alpha\Milled Cases"
SETTINGS_VERSION = 2

DEFAULTS = {
    "photo": "", "stl_dir": DEFAULT_STL_DIR, "reports_dir": "",
    "out_dir": str(Path.home() / "Documents" / "Crown Matcher"),
    "use_shade": False, "use_reports": False, "sensitivity": 50,   # both experimental, off by default
    "background": "plain", "scale_mode": "mat", "px_per_mm": 8.0,
    "mat_w": cm.MAT_W, "mat_h": cm.MAT_H, "marker": 30.0, "margin": 12.0,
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


def load_settings():
    saved = load_json(SETTINGS_FILE, {})
    if saved.get("v") != SETTINGS_VERSION:  # earlier versions: drop values whose meaning changed
        if saved.get("stl_dir") in (r"Z:\Core Files Alpha\Nest", ""):
            saved.pop("stl_dir", None)
        for k in ("use_shade", "use_reports", "reports_dir"):
            saved.pop(k, None)
    return dict(DEFAULTS, **{k: v for k, v in saved.items() if k in DEFAULTS})


def thresholds(sensitivity):
    """Slider 0 (strict) .. 100 (lenient) -> auto-accept limits. 50 = the tested defaults."""
    s = min(max(float(sensitivity), 0.0), 100.0)
    lerp = lambda a, b, c: (a + (b - a) * s / 50) if s <= 50 else (b + (c - b) * (s - 50) / 50)
    return round(lerp(0.90, 0.80, 0.70), 3), round(lerp(0.10, 0.04, 0.01), 3)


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
    """Collects print() output from the matcher and the report reader into the activity log."""

    def __init__(self, job):
        self.job, self.buf = job, ""

    def write(self, s):
        self.buf += s
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            if line.strip():
                self.job.say(line=line.strip())
        return len(s)


def run_job(cfg):
    job = JOB
    if not isinstance(sys.stdout, _ThreadRouter):
        sys.stdout = _ThreadRouter(sys.stdout)
    sys.stdout.routes[threading.get_ident()] = _LogWriter(job)
    try:
        _run(job, cfg)
        job.state = "done"
        job.say(stage="Done", progress=1.0)
    except Exception as e:  # report every failure in the interface, in plain words
        job.error = str(e) if isinstance(e, RuntimeError) else f"{type(e).__name__}: {e}"
        job.say(line="ERROR " + job.error)
        if not isinstance(e, RuntimeError):
            job.say(line=traceback.format_exc().strip().splitlines()[-1])
        job.state = "error"
    finally:
        sys.stdout.routes.pop(threading.get_ident(), None)


def _run(job, cfg):
    use_shade, use_reports = bool(cfg.get("use_shade")), bool(cfg.get("use_reports"))
    photo = resolve_photo(cfg["photo"])
    out_root = Path(cfg["out_dir"].strip().strip('"'))
    run_dir = out_root / datetime.now().strftime("%Y-%m-%d %H%M%S")
    run_dir.mkdir(parents=True, exist_ok=True)
    stl_dir = str(cfg.get("stl_dir") or "").strip().strip('"')
    if not stl_dir or not Path(stl_dir).is_dir():
        raise RuntimeError(f"STL folder not found: {stl_dir or '(not set)'}")
    try:
        day = date.fromisoformat(str(cfg.get("day")))
    except ValueError:
        raise RuntimeError("Choose a day.") from None
    span = f"{(day - timedelta(days=1)):%b %d} and {day:%b %d}"

    # 1. candidate list: only STL files saved on the chosen day and the day before
    job.say(stage=f"Looking for STL files from {span}", progress=0.03)
    files = cm.list_stl_files(stl_dir, day)
    job.say(line=f"{len(files)} STL files from {span} in {stl_dir}")
    if not files:
        raise RuntimeError(f"No STL files from {span} were found in {stl_dir}. Check the day and the folder.")
    progress_lib = lambda k, n: job.say(stage=f"Preparing STL outlines {k + 1} of {n}", progress=0.2 + 0.4 * k / max(n, 1))
    if use_reports:  # experimental: keep only parts listed in the nesting reports
        rdir = str(cfg.get("reports_dir") or "").strip().strip('"')
        if not rdir or not Path(rdir).is_dir():
            raise RuntimeError(f"Nesting reports folder not found: {rdir or '(not set)'}. "
                               "Set it under Advanced, or turn off Nesting reports.")
        job.say(stage="Reading nesting reports", progress=0.06)
        nests = nr.scan_reports(rdir, day, REPORT_CACHE, log=lambda m: job.say(line=m),
                                progress=lambda k, n: job.say(stage=f"Reading nesting reports {k + 1} of {n}",
                                                              progress=0.06 + 0.1 * k / max(n, 1)))
        if not nests:
            raise RuntimeError(f"No nesting reports from {span} were found in {rdir}.")
        job.say(stage="Matching report parts to STL files", progress=0.17)
        entries, report_rows = nr.build_entries(nests, files, log=lambda m: job.say(line=m))
        batch_dir = run_dir / "batch"
        batch_dir.mkdir(exist_ok=True)
        (batch_dir / "batch.json").write_text(json.dumps(entries, indent=1))
        with open(batch_dir / "report_parts.csv", "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(report_rows[0].keys()) if report_rows else ["part_id"])
            w.writeheader()
            w.writerows(report_rows)
        job.notes = [f"{r['nest_id']}  {r['filename']}: {r['notes']}" for r in report_rows if r["notes"]]
        if not entries:
            raise RuntimeError(f"None of the parts in the reports match an STL file from {span}.")
        lib = cm.build_library(batch_dir, cache_dir=CACHE_DIR, progress=progress_lib)
    else:
        lib = cm.build_library(stl_dir, cache_dir=CACHE_DIR, files=files, progress=progress_lib)
    if not lib:
        raise RuntimeError("None of those STL files has a 7-digit case number in its name.")
    cases = len({c.case for c in lib})
    job.say(line=f"{len(lib)} candidate parts, {cases} cases")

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

    # 3. matching (outline always; shade only when the experimental option is on)
    ok_iou, ok_margin = thresholds(cfg["sensitivity"])
    job.say(stage="Matching crowns to cases", progress=0.75)
    rows, _, learned = cm.run_matching(dets, lib, use_color=use_shade, ok_iou=ok_iou, ok_margin=ok_margin)
    looks = {}
    if use_shade:
        if learned:
            saved = load_json(SHADE_FILE, {})
            saved.update(learned)
            save_json(SHADE_FILE, saved)
        refs = load_json(SHADE_FILE, {})
        for d in dets:
            if d.lab is not None and refs:
                looks[d.idx] = min(refs, key=lambda sh: float(np.linalg.norm(d.lab - np.asarray(refs[sh]))))
    mode = "shape"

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
                          run_dir=str(run_dir), photo=str(photo), candidates=len(lib), cases=cases, span=span,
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
        if u.path.startswith("/branding/"):  # parent-company logo
            f = RES_DIR / "branding" / Path(u.path).name
            if f.suffix in (".png", ".svg") and f.is_file():
                return self._send(200, f.read_bytes(), "image/png" if f.suffix == ".png" else "image/svg+xml")
            return self._send(404, {"error": "not found"})
        if u.path.startswith("/fonts/"):  # bundled interface font (no token needed, nothing private)
            f = RES_DIR / "fonts" / Path(u.path).name
            if f.suffix in (".ttf", ".woff2") and f.is_file():
                return self._send(200, f.read_bytes(), "font/ttf" if f.suffix == ".ttf" else "font/woff2")
            return self._send(404, {"error": "not found"})
        if u.path == "/ping":  # lets a second launch find this window instead of starting another
            return self._send(200, {"app": "crown-matcher", "version": VERSION})
        if not self._ok_origin(q):
            return self._send(403, {"error": "forbidden"})
        try:
            if u.path == "/api/settings":
                return self._send(200, dict(load_settings(), day=str(date.today())))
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
                keep["v"] = SETTINGS_VERSION
                save_json(SETTINGS_FILE, keep)
                return self._send(200, {"saved": True})
            if u.path == "/api/browse":
                p = native_pick(body.get("kind", "folder"), body.get("initial", ""))
                return self._send(200, {"available": p is not None, "path": p or ""})
            if u.path == "/api/run":
                if JOB.state == "running":
                    return self._send(409, {"error": "A match is already running."})
                cfg = dict(DEFAULTS, **body.get("settings", {}))
                JOB.reset()
                JOB.state = "running"
                threading.Thread(target=run_job, args=(cfg,), daemon=True).start()
                return self._send(200, {"started": True})
            if u.path == "/api/review":
                return self._send(200, apply_decision(int(body["det"]), body.get("cand")))
            if u.path == "/api/export":
                return self._send(200, export(float(body["ok_iou"]), float(body["ok_margin"])))
            if u.path == "/api/markers":  # Letter sheet of the four markers, opened ready to print
                dest = Path(str(body.get("out_dir") or DEFAULTS["out_dir"]).strip().strip('"'))
                dest.mkdir(parents=True, exist_ok=True)
                pdf = dest / "Crown Matcher markers.pdf"
                cm.marker_sheet_pdf(pdf, float(body.get("marker") or 30), board_inset=float(body.get("margin") or 12))
                opened = True
                try:
                    open_in_explorer(pdf)
                except OSError:
                    opened = False
                return self._send(200, {"path": str(pdf), "opened": opened})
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
