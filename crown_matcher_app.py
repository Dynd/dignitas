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

VERSION = "3.1.1"  # the interface checks it carries the same number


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

import os as _os
_os.environ.setdefault("OPENCV_VIDEOIO_MSMF_ENABLE_HW_TRANSFORMS", "0")  # MSMF cameras otherwise take very long to open
import contextlib
import csv
import io
import json
import os
import re
import secrets
import shutil
import socket
import string
import subprocess
import tempfile
import threading
import urllib.request
import base64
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
import live as lv  # noqa: E402

DATA_DIR = Path(os.environ.get("APPDATA") or Path.home()) / ("CrownMatcher" if os.name == "nt" else ".crown_matcher")
CACHE_DIR = DATA_DIR / "silhouette_cache"
SETTINGS_FILE = DATA_DIR / "settings.json"
SHADE_FILE = DATA_DIR / "shade_refs.json"
REPORT_CACHE = DATA_DIR / "report_cache.json"
RUNNING_FILE = DATA_DIR / "running.json"
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp"}
TOKEN = secrets.token_urlsafe(24)  # every API call must carry this; blocks other web pages
STOP_KEY = secrets.token_urlsafe(16)  # lets a newer copy of the program close this one
DISPLAY_MAX = 2200                 # longest side of the image sent to the viewer

DEFAULT_STL_DIR = "Z:\\Core Files Alpha\\Milled Cases"
SETTINGS_VERSION = 7

DEFAULTS = {
    "photo": "", "stl_dirs": [], "reports_dir": "",  # no STL folder until one is chosen (then remembered)
    "out_dir": str(Path.home() / "Documents" / "Crown Matcher"),
    "use_shade": False, "use_reports": False, "sensitivity": 50,   # both experimental, off by default
    "units": "mm", "board_auto": True, "auto_zoom": False, "spotlight": True, "theme": "dark", "mode": "static", "horn": True,
    "live_source": "camera:0", "live_res": "3840x2160", "live_px_per_mm": 0.0, "live_lock": True, "live_focus": 21.0, "live_c0": 1.0, "live_c0_setup": {}, "live_eliminate": True, "anatomy": True,
    "train_both_sides": True, "train_side_shots": True, "tours_done": {}, "marker_checked": False,
    "skip_holidays": True, "age_counts": {}, "files_per_day": 0.0, "guide_lines": False,
    "train_dir": str(Path.home() / "Documents" / "Crown Matcher training"),
    "background": "auto", "scale_mode": "mat", "px_per_mm": 8.0,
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


def _norm_path(p):
    return str(p or "").replace("\\\\", "\\").rstrip("\\/ ").lower()


OLD_STL_DEFAULTS = {_norm_path(r"Z:\Core Files Alpha\Nest"), _norm_path(r"Z:\Core Files Alpha\Milled Cases"), ""}


def load_settings():
    saved = load_json(SETTINGS_FILE, {})
    if saved.get("v") != SETTINGS_VERSION:
        # earlier versions: an old default STL folder (including the doubled-backslash one) and
        # the experimental options are reset, so this version's defaults apply once
        if _norm_path(saved.get("stl_dir")) in OLD_STL_DEFAULTS:
            saved.pop("stl_dir", None)
        if (saved.get("v") or 0) < 7:
            saved.pop("marker_checked", None)  # ask for the marker size once more (it could be skipped before)
        if (saved.get("v") or 0) < 6:
            saved.pop("guide_lines", None)  # now off by default
        if (saved.get("v") or 0) < 5:
            saved.pop("live_eliminate", None)  # now on by default (files leave only after two new crowns)
        if (saved.get("v") or 0) < 4:
            saved.pop("auto_zoom", None)  # "Zoom to the selection" is off unless chosen again
    if "stl_dirs" not in saved and saved.get("stl_dir"):  # one folder (before 1.6) -> a list
        saved["stl_dirs"] = [saved["stl_dir"]]
        for k in ("use_shade", "use_reports", "background", "board_auto"):
            saved.pop(k, None)
    out = dict(DEFAULTS, **{k: v for k, v in saved.items() if k in DEFAULTS})
    out["stl_dirs"] = [str(d).replace("\\\\", "\\") for d in (out.get("stl_dirs") or []) if str(d).strip()]
    cm.SKIP_HOLIDAYS = bool(out.get("skip_holidays", True))
    lv.LOCK_FOCUS = bool(out.get("live_lock", True))  # Calibrate focuses on the marker and keeps focus and exposure
    cm.SMART_AGES = learned_ages(out.get("age_counts") or {})
    return out


SERVER_KEYS = {"age_counts", "files_per_day", "live_c0", "live_c0_setup"}  # kept by the program itself, never overwritten by the screen
_SETTINGS_LOCK = threading.Lock()


def save_settings(updates, from_screen=False):
    """Merge changes into the settings file (the screen can't overwrite what the program learned)."""
    with _SETTINGS_LOCK:
        cur = load_json(SETTINGS_FILE, {})
        for k, v in updates.items():
            if k in DEFAULTS and not (from_screen and k in SERVER_KEYS):
                cur[k] = v
        cur["v"] = SETTINGS_VERSION
        save_json(SETTINGS_FILE, cur)


def date_range(cfg_or_body):
    """(from, to) dates from a request; the usual yesterday + workday before by default."""
    d0, d1 = cm.default_range()
    try:
        a = date.fromisoformat(str(cfg_or_body.get("day_from") or d0))
        b = date.fromisoformat(str(cfg_or_body.get("day_to") or d1))
    except ValueError:
        raise RuntimeError("Choose the dates for the STL files.") from None
    return min(a, b), max(a, b)


def case_files(lib):
    """Files per case: a case with several crowns has one STL per crown (e.g. A1 1 ... / A1 2 ...)."""
    out = {}
    for c in lib:
        out.setdefault(c.case, []).append(c.file)
    return {k: sorted(v) for k, v in out.items()}


def range_key(a, b):
    return f"{a}..{b}"


def range_note(a, b):
    """For crowns without a file: say whether the dates are the usual ones."""
    d0, d1 = cm.default_range()
    if (a, b) == (d0, d1):
        return f"If a crown's file was saved before {a:%a %b %d}, widen the dates to include it."
    chosen = f"{a:%b %d}" if a == b else f"{a:%b %d} - {b:%b %d}"
    return (f"The dates are set to {chosen} instead of the usual {d0:%b %d} - {d1:%b %d} "
            "(yesterday and the workday before), so the missing files may be outside the chosen dates.")


def stl_folders(cfg):
    dirs = [str(d).strip().strip('"') for d in (cfg.get("stl_dirs") or []) if str(d).strip()]
    if not dirs:
        raise RuntimeError("Add at least one STL folder.")
    missing = [d for d in dirs if not Path(d).is_dir()]
    if missing:
        raise RuntimeError(f"STL folder not found: {missing[0]}")
    return dirs


def thresholds(sensitivity):
    """Slider 0 (strict) .. 100 (lenient) -> auto-accept limits: the largest outline difference
    (mm) and the smallest lead (mm) over the next-best case."""
    s = min(max(float(sensitivity), 0.0), 100.0)
    lerp = lambda a, b, c: (a + (b - a) * s / 50) if s <= 50 else (b + (c - b) * (s - 50) / 50)
    return round(lerp(0.14, 0.18, 0.25), 3), round(lerp(0.06, 0.02, 0.006), 3)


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


class Dialogs:
    """The Windows open-file and choose-folder dialogs, shown from inside the program by one
    thread that keeps a hidden Tk window ready - opening one is instant (the old way started a
    second copy of the program every time, which made Browse slow)."""

    def __init__(self):
        import queue
        self.q, self.thread, self.ok = queue.Queue(), None, None

    def warm_up(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self._loop, daemon=True)
            self.thread.start()

    def _loop(self):
        try:
            import tkinter as tk
            from tkinter import filedialog
            root = tk.Tk()
            root.withdraw()
            self.ok = True
        except Exception:
            self.ok = False
            return
        while True:
            kind, initial, box, ev = self.q.get()
            try:
                root.attributes("-topmost", True)
                root.lift()
                root.update()
                if kind == "folder":
                    path = filedialog.askdirectory(parent=root, initialdir=initial or None, mustexist=True,
                                                   title="Choose a folder")
                else:
                    path = filedialog.askopenfilename(parent=root, initialdir=initial or None, title="Choose the photo",
                                                      filetypes=[("Photos", "*.jpg *.jpeg *.png *.tif *.tiff *.bmp *.heic"),
                                                                 ("All files", "*.*")])
                box["path"] = str(Path(path)) if path else ""
            except Exception as e:
                box["error"] = str(e)
            finally:
                ev.set()

    def pick(self, kind, initial):
        """A path, '' if cancelled, or None if no dialog can be shown here."""
        self.warm_up()
        for _ in range(50):
            if self.ok is not None:
                break
            time.sleep(0.05)
        if not self.ok:
            return native_pick(kind, initial)
        box, ev = {}, threading.Event()
        self.q.put((kind, initial, box, ev))
        ev.wait(1800)
        if "error" in box:
            return native_pick(kind, initial)
        return box.get("path", "")


DIALOGS = Dialogs()


def quick_places(extra=()):
    """Starting points for the built-in folder browser: drives and the usual folders."""
    places = []
    if os.name == "nt":
        places += [{"name": f"{d}:", "path": f"{d}:\\"} for d in string.ascii_uppercase if os.path.exists(f"{d}:\\")]
    home = Path.home()
    for name in ("Desktop", "Documents", "Pictures", "Downloads"):
        if (home / name).is_dir():
            places.append({"name": name, "path": str(home / name)})
    for pth in extra:
        if pth and Path(pth).is_dir() and all(x["path"] != str(Path(pth)) for x in places):
            places.append({"name": Path(pth).name or str(pth), "path": str(Path(pth))})
    return places


def list_dir(path, want_files, limit=600):
    """Folder listing for the built-in browser. One directory read (os.scandir), no per-file
    look-ups, so even a network folder with thousands of STL files opens quickly. Photos are
    listed newest first."""
    if not path:
        path = "/" if os.name != "nt" else ""
    if not path:  # Windows "This PC": the drives
        return {"path": "", "parent": None, "dirs": [x["path"] for x in quick_places() if len(x["path"]) <= 3],
                "files": [], "more": 0}
    p = Path(path)
    if not p.is_dir():
        raise RuntimeError(f"{p} is not a folder.")
    dirs, files, skipped = [], [], 0
    try:
        with os.scandir(p) as it:
            for e in it:
                if e.name.startswith((".", "$", "~")):
                    continue
                try:
                    if e.is_dir():
                        dirs.append(e.name)
                    elif want_files and os.path.splitext(e.name)[1].lower() in IMAGE_EXT:
                        files.append((e.stat().st_mtime, e.name))
                except OSError:
                    continue
    except PermissionError:
        raise RuntimeError(f"No permission to open {p}.") from None
    dirs.sort(key=str.lower)
    files.sort(reverse=True)
    more = max(0, len(dirs) - limit) + max(0, len(files) - limit)
    parent = str(p.parent) if p.parent != p else ("" if os.name == "nt" else None)
    return {"path": str(p), "parent": parent, "dirs": dirs[:limit], "files": [f for _, f in files[:limit]], "more": more}


# ---------------------------------------------------------------- matching job
class Audit:
    """The audit trail: every line shown under Activity (plus each decision) is also written,
    with date and time, to "Crown Matcher audit trail YYYY-MM-DD.txt" in the Audit Trail Output
    Folder. That is all the program writes there."""

    def __init__(self):
        self.lock = threading.Lock()

    def write(self, text):
        try:
            folder = Path(str(load_settings().get("out_dir") or DEFAULTS["out_dir"]).strip().strip('"'))
            folder.mkdir(parents=True, exist_ok=True)
            now = datetime.now()
            with self.lock, open(folder / f"Crown Matcher audit trail {now:%Y-%m-%d}.txt", "a", encoding="utf-8") as fh:
                fh.write(f"{now:%Y-%m-%d %H:%M:%S}  {text}\n")
        except OSError:
            pass  # a missing network drive must never stop the program


AUDIT = Audit()
SESSION_CONFIRMED = set()  # files confirmed in earlier photos this session ("Remove confirmed files from the list")


class Job:
    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        self.state, self.stage, self.progress, self.error = "idle", "", 0.0, None
        self.started = time.time()
        self.clock = None
        self.log, self.notes, self.result, self.version = [], [], None, 0
        self.ctx = {}

    def say(self, stage=None, progress=None, line=None, frac=None):
        with self.lock:
            if stage is not None:
                self.stage = stage
                if self.clock is not None:
                    self.clock.stage(stage, frac)
            if progress is not None:
                self.progress = float(progress)
            if line:
                self.log.append(f"{datetime.now():%H:%M:%S}  {line}")
        if line:
            AUDIT.write(line)


JOB = Job()

# ---------------------------------------------------------------- time-left estimate
TIMINGS_FILE = DATA_DIR / "timings.json"
STAGES = [("photo", "Reading the photo", 0.6), ("markers", "Finding the corner markers", 1.2),
          ("detect", "Finding the crowns", 2.6), ("outlines", "Preparing the STL outlines", 0.6),
          ("scale", "Checking the photo's scale", 0.6), ("compare", "Comparing crown", 0.6),
          ("assign", "Working out the best match", 0.3), ("save", "Saving results", 1.2)]


class Clock:
    """Time left from how long each stage took on this PC before (learned from past runs, so
    a slower PC gets slower estimates), refined live while a stage runs."""

    def __init__(self):
        learned = load_json(TIMINGS_FILE, {})
        self.expect = {k: float(learned.get(k, d)) for k, _, d in STAGES}
        self.done = {}
        self.cur, self.cur_t, self.cur_frac = None, time.time(), 0.0
        self.prep = None  # (fraction, started) while STL files are being prepared

    def stage(self, text, frac=None):
        if text.startswith(("Preparing STL files", "Looking for STL files")):
            if self.prep is None:
                self.prep = [0.0, time.time()]
            if frac is not None:
                self.prep[0] = frac
            return
        key = next((k for k, prefix, _ in STAGES if text.startswith(prefix)), None)
        if key is None:
            return
        if key != self.cur:
            if self.cur is not None:
                self.done[self.cur] = time.time() - self.cur_t
            self.cur, self.cur_t = key, time.time()
        m = re.match(r"Comparing crown (\d+) of (\d+)", text)
        self.cur_frac = int(m.group(1)) / max(1, int(m.group(2))) if m else 0.0

    def left(self):
        keys = [k for k, _, _ in STAGES]
        if self.cur is None:
            rest = sum(self.expect.values())
            if self.prep is not None:
                f, t0 = self.prep
                el = time.time() - t0
                rest += el * (1 - f) / f if f > 0.05 else 10.0
            return rest
        i = keys.index(self.cur)
        in_cur = time.time() - self.cur_t
        exp_cur = self.expect[self.cur]
        cur_left = max(0.3, exp_cur * (1 - self.cur_frac) if self.cur_frac else exp_cur - in_cur)
        return cur_left + sum(self.expect[k] for k in keys[i + 1:])

    def finish(self):
        if self.cur is not None:
            self.done[self.cur] = time.time() - self.cur_t
        learned = load_json(TIMINGS_FILE, {})
        for k, v in self.done.items():
            learned[k] = round(0.5 * float(learned.get(k, self.expect[k])) + 0.5 * v, 2)
        save_json(TIMINGS_FILE, learned)


class Prep:
    """Gets the chosen day's STL files ready in the background (listing the folder and
    preparing each file's outlines), so pressing Match doesn't wait for it."""

    def __init__(self):
        self.lock = threading.Lock()
        self.key, self.thread = None, None
        self.state, self.text, self.files, self.lib, self.error = "idle", "", [], None, None
        self.frac, self.warning = 0.0, ""
        self.listings = {}  # folder -> (folder date, listing) so an unchanged folder isn't read again
        self.mtimes = {}    # file name -> saved date (for learning how old the crowns' files usually are)
        self.extra = False  # True for the second-look days (EXTRA)

    def status(self):
        with self.lock:
            return {"state": self.state, "text": self.text, "count": len(self.files), "error": self.error,
                    "frac": round(self.frac, 3), "warning": self.warning}

    def start(self, stl_dirs, days):
        key = (tuple(str(d) for d in stl_dirs), str(days))
        with self.lock:
            if self.key == key and self.state in ("running", "ready"):
                return
            self.key, self.state, self.text, self.files, self.lib, self.error = key, "running", "Looking for STL files", [], None, None
            self.frac, self.warning = 0.0, ""
        t = threading.Thread(target=self._work, args=(key,), daemon=True)
        self.thread = t
        t.start()

    def _say(self, key, **kw):
        with self.lock:
            if self.key == key:
                for k, v in kw.items():
                    setattr(self, k, v)

    def _work(self, key):
        """List only the files in the chosen dates and prepare those. If the dates or folders
        change meanwhile, this work stops at once (it used to carry on alongside the new one,
        which is what made the STL check seem stuck)."""
        stl_dirs, days = key
        gone = lambda: self.key != key
        try:
            d, d_to = (date.fromisoformat(x) for x in days.split(".."))
            files = []
            for folder in stl_dirs:
                if not Path(folder).is_dir():
                    raise RuntimeError(f"STL folder not found: {folder}")
                found = cm.list_stl_files(folder, d, day_to=d_to, cancelled=gone, progress=lambda seen, n: self._say(
                    key, text=f"Looking for STL files: {seen:,} names checked, {len(files) + n} in these dates"))
                files += found
            files = sorted(set(files))
            mt = {}
            for f in files:
                with contextlib.suppress(OSError):
                    mt[Path(f).name] = datetime.fromtimestamp(Path(f).stat().st_mtime).date()
            self.mtimes.update(mt)
            if not self.extra and workdays_between(d, d_to) and files:
                cfg = load_settings()  # files per workday, for the instant estimate when dates are chosen
                fpd = len(files) / workdays_between(d, d_to)
                old = float(cfg.get("files_per_day") or 0)
                save_settings({"files_per_day": round(fpd if not old else 0.7 * old + 0.3 * fpd, 1)})
            if len(files) > 450 and not self.extra:
                self._say(key, warning=f"{len(files)} STL files fall in these dates - more than usual (up to ~200 a day), "
                                       "so getting them ready will take a while. Narrow the dates if you can.")
            self._say(key, files=files, text=f"Preparing {len(files)} STL files", frac=0.0)
            lib = cm.build_library(stl_dirs[0], cache_dir=CACHE_DIR, files=files, cancelled=gone, progress=lambda k, n: self._say(
                key, text=f"Preparing STL files {k} of {n}", frac=k / max(n, 1)))
            self._say(key, lib=lib, state="ready", text=f"{len(files)} STL files ready", frac=1.0)
            if not self.extra:  # then quietly get the few workdays before ready for the second look
                e0, e1 = cm.extra_range(d)
                EXTRA.start(stl_dirs, range_key(e0, e1))
        except cm.Cancelled:
            return  # replaced by newer dates or folders
        except Exception as e:
            self._say(key, state="error", error=str(e), text=str(e))

    def get(self, stl_dirs, days, wait_say):
        """Library for this folder/day: reuse the background work, waiting for it if needed.
        wait_say(text, fraction_done) is called while waiting."""
        self.start(stl_dirs, days)
        while True:
            with self.lock:
                st, text, lib, files, err, frac = self.state, self.text, self.lib, list(self.files), self.error, self.frac
            if st == "ready":
                return files, lib
            if st == "error":
                raise RuntimeError(err)
            wait_say(text, frac)
            time.sleep(0.3)


PREP = Prep()
EXTRA = Prep()  # the few workdays before the chosen dates (second look), prepared after PREP
EXTRA.extra = True


def photo_date(text):
    """The day a photo was taken: from its EXIF date (phones write it), else the file's date."""
    try:
        path = resolve_photo(text)
    except RuntimeError:
        return None
    try:
        with open(path, "rb") as fh:
            head = fh.read(256 * 1024)
        m = re.search(rb"(20\d\d):([01]\d):([0-3]\d) [0-2]\d:[0-5]\d:[0-5]\d", head)
        if m:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        return datetime.fromtimestamp(Path(path).stat().st_mtime).date()
    except (OSError, ValueError):
        return None


def photo_focal(path, img):
    """A photo taken with the camera above the mat (Take photo) has that camera's much shorter
    focal length - so crowns standing higher look larger than on a phone photo from further away.
    Phone photos keep the phone value."""
    try:
        if Path(path).resolve().parent == (DATA_DIR / "Camera photos").resolve():
            return lv.FOCAL_PX * img.shape[1] / 3840.0
    except (OSError, ValueError):
        pass
    return None


def dates_estimate(d_from, d_to):
    """For dates chosen by hand: how many STL files that probably means and how that affects
    the chance of the right case coming first - from what the program already knows (files per
    workday, the training data); no files are read."""
    try:
        a, b = sorted((date.fromisoformat(d_from), date.fromisoformat(d_to)))
    except ValueError:
        return {}
    s0, s1 = cm.default_range()
    fpd = float(load_settings().get("files_per_day") or 55.0)
    n, n_smart = workdays_between(a, b) * fpd, max(1.0, workdays_between(s0, s1) * fpd)
    wider = (a, b) != (s0, s1) and workdays_between(a, b) > workdays_between(s0, s1)
    rate = USUAL_RATE * min(1.0, (n_smart / max(n, 1.0)) ** WIDE_EXP)
    return {"wider": wider, "workdays": workdays_between(a, b), "files": round(n), "files_smart": round(n_smart),
            "pct": round(100 * rate), "pct_smart": round(100 * USUAL_RATE)}


def stl_folders_list(cfg):
    return [str(d).strip().strip('"') for d in (cfg.get("stl_dirs") or []) if str(d).strip()]


stl_dirs_of = stl_folders_list


def extra_lib(dirs, d_from):
    """The second-look files (the workdays before the dates) if they're ready - never waited for."""
    e0, e1 = cm.extra_range(d_from)
    if EXTRA.key == (tuple(str(x) for x in dirs), range_key(e0, e1)) and EXTRA.state == "ready" and EXTRA.lib:
        return [cm.Candidate(c.file, c.shade, c.case, c.unit, c.nest_id, c.part_id, list(c.poses), list(c.masks), list(c.heights)) for c in EXTRA.lib]
    return None


def workdays_between(a, b):
    """Workdays from a to b, both included (weekends and, if on, lab holidays left out)."""
    n, d = 0, a
    while d <= b:
        n += cm.is_workday(d)
        d += timedelta(days=1)
    return n


def file_age(name):
    """How many workdays before today a file was saved (1 = yesterday's workday), or None."""
    d = PREP.mtimes.get(name) or EXTRA.mtimes.get(name)
    if d is None:
        return None
    age, day = 0, date.today()
    while day > d and age < 15:
        day = cm.previous_workday(day)
        age += 1
    return age


def learn_age(name):
    """A crown was surely matched: remember how old its file was. Over time Smart picks the
    workdays most crowns' files come from. Only counting - nothing is searched or read."""
    age = file_age(name)
    if age is None or age < 1:
        return
    cfg = load_settings()
    counts = {k: v * 0.995 for k, v in (cfg.get("age_counts") or {}).items()}  # older crowns count a little less
    counts[str(age)] = counts.get(str(age), 0.0) + 1.0
    save_settings({"age_counts": {k: round(v, 3) for k, v in counts.items()}})


def learned_ages(counts, need=4, share=0.92):
    """The workdays back (from-to) that hold ~92 % of the surely matched crowns' files; the
    default (1, 2) until 4 very sure matches have been seen. Never fewer than 2 or more than 6
    workdays. (4 rather than 2: two crowns from an unusual day mustn't steer it.)"""
    total = sum(counts.values()) if counts else 0
    if total < need:
        return (1, 2)
    ages = sorted((int(k), v) for k, v in counts.items() if 1 <= int(k) <= 8)
    best = None
    for lo in range(1, 8):
        for hi in range(lo + 1, min(lo + 5, 8) + 1):
            got = sum(v for a, v in ages if lo <= a <= hi)
            if got >= share * total and (best is None or hi - lo < best[1] - best[0]):
                best = (lo, hi)
    return best or (1, 2)


class Reports:
    """Experimental: nesting reports (PDF only, every subfolder) read in the background for the
    chosen dates. Works with any nesting software whose reports list the STL file names; for
    Oqcam reports the puck number, shade and part numbers are read too."""

    def __init__(self):
        self.lock = threading.Lock()
        self.key, self.state, self.text, self.nests = None, "idle", "", []

    def start(self, rdir, d_from, d_to):
        key = (str(rdir), str(d_from), str(d_to))
        with self.lock:
            if key == self.key and self.state in ("running", "ready"):
                return
            self.key, self.state, self.text, self.nests = key, "running", "Reading nesting reports", []
        threading.Thread(target=self._work, args=(key,), daemon=True).start()

    def _work(self, key):
        rdir, d0, d1 = key
        try:
            if not rdir or not Path(rdir).is_dir():
                raise RuntimeError(f"Nesting reports folder not found: {rdir or '(not set)'}")
            nests = nr.scan_reports(rdir, date.fromisoformat(d0), REPORT_CACHE, day_to=date.fromisoformat(d1),
                                    log=lambda m: JOB.say(line=m),
                                    progress=lambda k, n: setattr(self, "text", f"Reading nesting reports {k + 1} of {n}"))
            merged = {}
            for n in nests:  # one puck can appear on several pages or in re-exported copies
                m = merged.setdefault(n.get("nest_id") or "", dict(n, parts=[]))
                have = {q["filename"].lower() for q in m["parts"]}
                m["parts"] += [q for q in n["parts"] if q["filename"].lower() not in have]
            with self.lock:
                if self.key == key:
                    self.nests, self.state = list(merged.values()), "ready"
                    self.text = f"{len(merged)} nesting reports read"
        except Exception as e:
            with self.lock:
                if self.key == key:
                    self.state, self.text = "error", str(e)

    def status(self):
        with self.lock:
            return {"state": self.state, "text": self.text,
                    "pucks": [{"id": n.get("nest_id", ""), "shade": n.get("shade", ""), "parts": len(n["parts"]),
                               "milled": n.get("nc_time", "")} for n in sorted(self.nests, key=lambda n: n.get("nest_id", ""))]}

    def wait(self, rdir, d_from, d_to, say=lambda t: None, timeout=900):
        self.start(rdir, d_from, d_to)
        t0 = time.time()
        while time.time() - t0 < timeout:
            with self.lock:
                st, text, nests = self.state, self.text, list(self.nests)
            if st == "ready":
                return nests
            if st == "error":
                raise RuntimeError(text)
            say(text)
            time.sleep(0.3)
        raise RuntimeError("Reading the nesting reports took too long.")


REPORTS = Reports()


def report_pucks(cfg, files, d_from, d_to, say=lambda t: None, log=lambda m: None):
    """Experimental: which STL files were milled together, from the nesting reports of these dates
    ({file name: report id}). Only used to give the files milled together with surely matched
    crowns a small advantage (cm.puck_prior); nothing is filtered out and nothing is asked."""
    rdir = str(cfg.get("reports_dir") or "").strip().strip('"')
    try:
        nests = REPORTS.wait(rdir, d_from, d_to, say)
    except RuntimeError as e:
        log(f"Nesting reports not used: {e}")
        return {}
    entries, _ = nr.build_entries(nests, files, log=log) if nests else ([], [])
    return {Path(e["stl"]).name.lower(): e.get("nest_id") or Path(e.get("report") or "").stem for e in entries}


class LiveControl:
    """The one live session: camera, its candidate files (from the background preparation)
    and the user's settings."""

    def __init__(self):
        self.sess = None
        self.lock = threading.Lock()

    def start(self, body):
        cfg = dict(load_settings(), **(body.get("settings") or {}))
        CAM.close()  # one program at a time can use the camera
        out_dir = Path(str(cfg["out_dir"]).strip().strip('"'))
        with self.lock:
            if self.sess is not None:
                self.sess.stop()
            sess = lv.LiveSession(out_dir, marker_mm=float(cfg["marker"]), background=cfg.get("background", "auto"),
                                  log=lambda m: JOB.say(line=m))
            if cfg.get("live_px_per_mm"):
                sess.px_per_mm = float(cfg["live_px_per_mm"])
            if cfg.get("live_c0") and cfg.get("live_c0_setup"):
                sess.scale_corr = float(cfg["live_c0"])  # what this station learned last time...
                sess.c0_setup = dict(cfg["live_c0_setup"])  # ...with this camera height and marker (else it starts afresh)
            sess.eliminate = bool(cfg.get("live_eliminate", True)) and not TRAIN.get("active")  # training: every file stays
            sess.use_shade = bool(cfg.get("use_shade", False))  # experimental: live shade baseline
            sess.set_limits(*thresholds(cfg["sensitivity"]))
            self.sess = sess
        dirs = stl_folders(cfg)
        a, b = date_range(body)
        day = range_key(a, b)
        sess.range_note = range_note(a, b)
        sess.status, sess.hint = "Getting the STL files ready", ""
        info = sess.start(cfg.get("live_source", "camera:0"), cfg.get("live_res", "3840x2160"),
                          bool(cfg.get("live_lock", True)), cfg.get("live_test_dir", ""),
                          focus=float(cfg.get("live_focus", 21.0)) if cfg.get("live_lock", True) else None)
        self.load_pool(dirs, day)
        return info

    def load_pool(self, dirs, day):
        sess = self.sess

        def work():
            try:
                files, lib = PREP.get(dirs, day, lambda t, f: setattr(sess, "hint", t))
                self.paths = {Path(p).name: Path(p) for p in files}
                cfg = load_settings()
                sess.puck_of = {}
                if cfg.get("use_reports"):
                    d0, d1 = (date.fromisoformat(x) for x in day.split(".."))
                    sess.puck_of = report_pucks(cfg, files, d0, d1, say=lambda t: setattr(sess, "hint", t),
                                                log=lambda m: JOB.say(line=m))
                sess.set_pool(lib)
                sess.on_sure = learn_age  # surely matched crowns teach Smart how old files usually are
                sess.file_dates = dict(PREP.mtimes)
                d0, _ = (date.fromisoformat(x) for x in day.split(".."))
                e0, e1 = cm.extra_range(d0)
                want = (tuple(str(x) for x in dirs), range_key(e0, e1))
                for _ in range(1200):  # wait (in this background thread) for the second-look days
                    if EXTRA.key == want and EXTRA.state == "ready" and EXTRA.lib is not None:
                        self.paths.update({Path(p).name: Path(p) for p in (EXTRA.files or [])})  # their files can be copied for training too
                        sess.extra_pool = [cm.Candidate(c.file, c.shade, c.case, c.unit, c.nest_id, c.part_id, list(c.poses), list(c.masks), list(c.heights))
                                           for c in EXTRA.lib]
                        JOB.say(line=f"Second look ready: {len(sess.extra_pool)} files from the {cm.EXTRA_WORKDAYS} workdays before the dates")
                        sess.file_dates = dict(PREP.mtimes, **EXTRA.mtimes)
                        break
                    if self.sess is not sess or EXTRA.key != want or EXTRA.state == "error":
                        break
                    time.sleep(0.5)
                sess.hint = f"{len(lib)} STL files ready. Place a crown under the camera."
            except Exception as e:
                sess.status, sess.hint = "STL files not ready", str(e)
        threading.Thread(target=work, daemon=True).start()

    def stop(self):
        with self.lock:
            if self.sess is not None:
                self.sess.stop()
                if self.sess.px_per_mm:  # the size correction this station learned, and the set-up it belongs to
                    save_settings({"live_c0": round(self.sess.scale_corr, 4),
                                   "live_c0_setup": {"ppm": round(self.sess.px_per_mm, 3), "marker": round(self.sess.marker_mm, 2)}})


LIVE = LiveControl()


# How sure the program is per kind of crown: its success rate on the training pictures seen so
# far (second training set, one picture per crown). Updated with each version; during a training
# session today's answers are blended in.
POSITION_FOCUS = [  # success per position on the 142 known crowns of the training batches so far
    ("right side up", "Right side up (biting surface up)", 0.85),
    ("upside down", "Upside down (cavity up)", 0.85),
    ("on its side", "Lying on its side", 0.75),  # very few examples yet
]
USUAL_RATE, WIDE_EXP = 0.84, 0.19  # right first with the usual dates; how fast that drops with more files (fitted on the 23 Dec batch)
_POS_CACHE = {}


def crown_position(e, files):
    """How the crown lay, judged from its right file's best-fitting resting position."""
    d = e.get("_det")
    if d is None or not files:
        return ""
    best = None
    for f in files:
        try:
            if f.name not in _POS_CACHE:
                tris = cm.load_stl(f)
                lib = cm.build_library(f.parent, cache_dir=CACHE_DIR, files=[f])
                _POS_CACHE[f.name] = (cm.pose_positions(tris), lib[0] if lib else None)
            labels, cand = _POS_CACHE[f.name]
            if cand is None:
                continue
            for k, (_, sh) in enumerate(cand.poses):
                v = float(cm.sig_rms(d.shape.sig, np.array([sh.sig]))[0].min())
                if best is None or v < best[0]:
                    best = (v, labels[k] if k < len(labels) else "")
        except Exception:
            continue
    return best[1] if best else ""


def date_kind():
    """The chosen dates compared with the usual ones: "usual", "wider" or "other"."""
    key = PREP.key
    if not key:
        return "usual"
    d0, d1 = (date.fromisoformat(x) for x in key[1].split(".."))
    u0, u1 = cm.default_range()
    if (d0, d1) == (u0, u1):
        return "usual"
    return "wider" if d0 <= u0 and d1 >= u1 else "other"


def usual_file_count():
    """How many of the current files fall in the usual dates (for the wide-dates estimate)."""
    u0, u1 = cm.default_range()
    start, end = cm.day_window(u0, u1)
    n = 0
    for f in PREP.files:
        try:
            m = datetime.fromtimestamp(Path(f).stat().st_mtime)
        except OSError:
            continue
        n += start <= m < end
    return n


TRAIN_FOCUS = [  # second training set + the training-mode batches of 21 and 23 Dec (incl. the large no-file batch)
    ("nofile", "Crowns without an STL file", 0.19),
    ("lookalike", "Look-alike crowns", 0.35),
    ("small", "Front teeth and small crowns", 0.75),
    ("multi", "Cases with several crowns", 0.69),
    ("other", "Everyday crowns", 0.89),
    ("bridge", "Bridges", 0.95),
]
PRIOR_WEIGHT = 10  # the built-in rate counts like ten answers


def crown_category(e, truth, per_case):
    if truth == "nofile":
        return "nofile"
    if e.get("length", 0) > 15:
        return "bridge"
    if len(per_case.get(truth, [])) > 1:
        return "multi"
    if e.get("small"):
        return "small"
    if e.get("margin") is not None and float(e.get("margin") or 0) < 0.03:
        return "lookalike"
    return "other"


TRAIN = {"folder": None}  # this training session's folder, made at its first answer


def train_root():
    cfg = load_settings()
    return Path(str(cfg.get("train_dir") or DEFAULTS["train_dir"]).strip().strip('"'))


def train_start():
    """Training mode was opened: a new session, so the next answer starts a new folder. While
    training, every file stays in the list (the answers must not depend on earlier crowns)."""
    TRAIN["folder"], TRAIN["active"], TRAIN["count"] = None, True, 0
    if LIVE.sess is not None:
        LIVE.sess.eliminate = False


def train_stop():
    TRAIN["active"] = False
    if LIVE.sess is not None:
        LIVE.sess.eliminate = bool(load_settings().get("live_eliminate", True))


def train_folder(create=False):
    """One folder per training session, e.g. "Crown Matcher training 2026-12-23 1432" (date and the
    time of the session's first answer). Nothing is made until an answer is actually saved."""
    if TRAIN["folder"] is None and create:
        base = train_root() / f"Crown Matcher training {date.today()} {datetime.now():%H%M}"
        folder, k = base, 2
        while folder.exists():
            folder = base.with_name(f"{base.name} ({k})")
            k += 1
        TRAIN["folder"] = folder
    return TRAIN["folder"]


UPLOAD_LIMIT_MB = 500  # what one upload of a training folder can be


def train_size():
    """Size of this session's training folder (the folder that gets zipped and sent), in MB."""
    root = train_folder()
    total = 0
    if root is not None and root.exists():
        for f in root.rglob("*"):
            with contextlib.suppress(OSError):
                if f.is_file():
                    total += f.stat().st_size
    mb = total / 1e6
    return {"size_mb": round(mb, 1), "limit_mb": UPLOAD_LIMIT_MB, "near_limit": mb >= 0.9 * UPLOAD_LIMIT_MB}


def train_focus():
    """How sure the program is per kind of crown (%), least sure first: the built-in rate from
    the training pictures, blended with today's training answers."""
    stats = {k: [0, 0] for k, *_ in TRAIN_FOCUS}
    for f in train_root().glob(f"Crown Matcher training {date.today()}*/samples*.csv"):  # every session today
        with contextlib.suppress(OSError), open(f, newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                k = row.get("kind") or "other"
                if k in stats:
                    stats[k][0] += 1
                    stats[k][1] += row.get("program right") == "yes"
    items = []
    for k, name, base in TRAIN_FOCUS:
        n, right = stats[k]
        rate = (base * PRIOR_WEIGHT + right) / (PRIOR_WEIGHT + n)
        items.append({"key": k, "name": name, "pct": round(100 * rate)})
    # how sure, by how the crown lay (from today's answers' "position", blended with the built-in rate)
    pos = {k: [0, 0] for k, *_ in POSITION_FOCUS}
    wide = [0, 0]
    for f in train_root().glob(f"Crown Matcher training {date.today()}*/samples*.csv"):
        with contextlib.suppress(OSError), open(f, newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                if row.get("position") in pos:
                    pos[row["position"]][0] += 1
                    pos[row["position"]][1] += row.get("program right") == "yes"
                if row.get("dates") == "wider" and row.get("right case") != "nofile":
                    wide[0] += 1
                    wide[1] += row.get("program right") == "yes"
    for k, name, base in POSITION_FOCUS:
        n, right = pos[k]
        items.append({"key": k, "name": name, "pct": round(100 * (base * PRIOR_WEIGHT + right) / (PRIOR_WEIGHT + n))})
    # only with wider than usual dates: more files means more look-alikes
    if date_kind() == "wider" and LIVE.sess is not None and LIVE.sess.pool_all:
        n_now, n_usual = len(LIVE.sess.pool_all), max(1, usual_file_count())
        base = USUAL_RATE * min(1.0, (n_usual / max(n_now, 1)) ** WIDE_EXP)
        rate = (base * PRIOR_WEIGHT + wide[1]) / (PRIOR_WEIGHT + wide[0])
        items.append({"key": "wide", "name": f"Wider date range ({n_now} files instead of about {n_usual})", "pct": round(100 * rate), "wide": True})
    items.sort(key=lambda x: x["pct"])
    return dict({"items": items}, **train_size())


def find_case_files(folders, case, limit=12):
    """STL files of one case, by name, in the STL folders - also outside the chosen dates. On
    Windows the folder is asked for "*<case>*.stl" directly, so only matching names come back
    (the folder's other files aren't listed)."""
    found = []
    for folder in folders:
        try:
            if os.name == "nt":
                import ctypes
                from ctypes import wintypes

                class WFD(ctypes.Structure):
                    _fields_ = [("attr", wintypes.DWORD), ("c", wintypes.FILETIME), ("a", wintypes.FILETIME), ("w", wintypes.FILETIME),
                                ("sh", wintypes.DWORD), ("sl", wintypes.DWORD), ("r0", wintypes.DWORD), ("r1", wintypes.DWORD),
                                ("name", ctypes.c_wchar * 260), ("alt", ctypes.c_wchar * 14)]
                k32 = ctypes.windll.kernel32
                k32.FindFirstFileW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(WFD)]
                k32.FindFirstFileW.restype = wintypes.HANDLE
                k32.FindNextFileW.argtypes = [wintypes.HANDLE, ctypes.POINTER(WFD)]
                k32.FindNextFileW.restype = wintypes.BOOL
                k32.FindClose.argtypes = [wintypes.HANDLE]
                k32.FindClose.restype = wintypes.BOOL
                wfd = WFD()
                h = k32.FindFirstFileW(str(Path(folder) / f"*{case}*.stl"), ctypes.byref(wfd))
                if h is None or h == ctypes.c_void_p(-1).value:  # nothing found
                    continue
                try:
                    while True:
                        found.append(Path(folder) / wfd.name)
                        if len(found) >= limit or not k32.FindNextFileW(h, ctypes.byref(wfd)):
                            break
                finally:
                    k32.FindClose(h)
            else:
                found += sorted(Path(folder).glob(f"*{case}*.stl"))[:limit]
        except Exception:  # never let a lookup stop training: fall back to a plain search
            try:
                found += sorted(Path(folder).glob(f"*{case}*.stl"))[:limit]
            except OSError:
                continue
    return [f for f in found if (m := cm.parse_filename(f.name)) and m[1] == case]


TRAIN_LOCK = threading.Lock()
SAMPLE_HEADER = ["time", "picture", "program said", "right case", "program right", "program's file",
                 "outline difference", "lead", "crown length mm", "pixels per mm", "size base", "kind",
                 "right case in the dates", "rank of right case", "closest 5", "files in the dates", "position", "dates",
                 "view", "crop x", "crop y", "crop w", "crop h", "frame w", "frame h", "empty surface", "closest 10",
                 "confidence", "dates chosen", "smart dates", "right file date", "right file age (workdays)"]


def write_sample(root, row):
    csv_path = root / "samples.csv"
    if csv_path.exists():
        try:
            open(csv_path, "a").close()
        except PermissionError:  # open in Excel: keep going in a second file
            csv_path = root / "samples (while samples.csv was open).csv"
    new = not csv_path.exists() or csv_path.stat().st_size == 0
    with open(csv_path, "a", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(SAMPLE_HEADER)
        w.writerow(row)


def save_crown_crop(root, name, frame, e, sess, margin_mm=12.0):
    """Save the crown at the camera's full resolution, cropped to the crown plus 12 mm around it
    (about a tenth of a whole picture, no extra compression), and - once per learned empty surface -
    the whole empty surface, so the crop can be put back in its place. Returns (crop box, empty
    surface file)."""
    H, W = frame.shape[:2]
    cnt = e.get("contour")
    if cnt is not None and len(cnt):
        x, y, w, h = cv2.boundingRect(np.asarray(cnt, dtype=np.int32))
    else:
        x, y, w, h = W // 3, H // 3, W // 3, H // 3
    m = int(margin_mm * max(sess.px_per_mm, 1.0))
    x0, y0, x1, y1 = max(0, x - m), max(0, y - m), min(W, x + w + m), min(H, y + h + m)
    cm.imwrite(root / "pictures" / name, frame[y0:y1, x0:x1], 92)
    # the empty surface: saved again only after a while or after a new Calibrate (it's relearned
    # often while nothing lies on the mat, and one whole picture per crown would fill the folder)
    last = TRAIN.get("empty")
    if last and last["folder"] == str(root) and time.time() - last["t"] < 600 and abs(last["ppm"] - sess.px_per_mm) < 0.005 * sess.px_per_mm:
        return (x0, y0, x1 - x0, y1 - y0, W, H), last["name"]
    empty = f"empty surface {getattr(sess, 'bg_version', 1)}.jpg"
    if sess.bg_lab is not None and not (root / "pictures" / empty).exists():
        cm.imwrite(root / "pictures" / empty, cv2.cvtColor(sess.bg_lab, cv2.COLOR_LAB2BGR), 92)
    TRAIN["empty"] = {"folder": str(root), "t": time.time(), "ppm": sess.px_per_mm, "name": empty}
    return (x0, y0, x1 - x0, y1 - y0, W, H), empty


def date_facts(e, truth, pool):
    """For improving Smart: how sure the program was, the dates chosen, the dates Smart would
    pick, and the date and age (in workdays) of the right case's file."""
    conf = cm.confidence(e.get("diff"), e.get("margin") or 0, (e.get("length") or 0) > 15) if e.get("case") else 0
    chosen = PREP.key[1].replace("..", " to ") if PREP.key else ""
    s0, s1 = cm.default_range()
    files = [c.file for c in pool if c.case == truth]
    d = next((PREP.mtimes.get(f) or EXTRA.mtimes.get(f) for f in files if (PREP.mtimes.get(f) or EXTRA.mtimes.get(f))), None)
    age = next((file_age(f) for f in files if file_age(f) is not None), "")
    return [conf, chosen, f"{s0} to {s1}", str(d) if d else "", age]


def top10(e):
    """The program's ten closest files for this look, with their outline differences."""
    return "; ".join(f"{c.case} {v:.3f}" for c, v in (e.get("_ranked") or [])[:10])


def train_answer(body):
    """Training mode: the person says whether the program's case is right (or types the right
    one). The camera picture, the right case's STL files and a line in samples.csv go to the
    training folder - material to improve the program with, not a database inside it."""
    sess = LIVE.sess
    if sess is None or not sess.running:
        raise RuntimeError("Start the camera first.")
    with sess.lock:
        e = next((x for x in sess.entries if x["id"] == body.get("entry")), None) if body.get("entry") else sess.current
        if e is None:
            raise RuntimeError("There's no crown under the camera.")
        frame = e.get("_frame") if e.get("_frame") is not None else sess.frame
        said, said_file = e.get("case") or "", e.get("file") or ""
    correct = bool(body.get("correct"))
    truth = said if correct else str(body.get("case") or "").strip()
    if correct and not said:  # the program said "No file" and that was right
        truth, body["nofile"] = "", True
    if re.fullmatch(r"no\s*-?\s*files?", truth, re.I):  # typed "No file"
        truth, body["nofile"] = "", True
    if not correct and not re.fullmatch(r"\d{7}", truth or "") and not body.get("nofile"):
        raise RuntimeError('Type the 7-digit case number, or "No file" if this crown has no STL file.')
    if body.get("nofile"):
        truth = "nofile"
    root = train_folder(create=True)  # the session's folder is made at its first answer
    (root / "pictures").mkdir(parents=True, exist_ok=True)
    (root / "stl").mkdir(parents=True, exist_ok=True)
    n = 1 + sum(1 for p in (root / "pictures").glob(f"{truth} (*).jpg"))
    name = f"{truth} ({n}).jpg"
    crop, empty = save_crown_crop(root, name, frame, e, sess)
    copied, outside = [], []
    paths = getattr(LIVE, "paths", {})
    in_dates = truth == "nofile" or any(c.case == truth for c in sess.pool_all)
    earlier = not in_dates and any(c.case == truth for c in (sess.extra_pool or []))  # found by the second look
    in_dates = in_dates or earlier
    if truth != "nofile" and not in_dates:
        # the right case's files aren't in the chosen dates: look for them by name, use them from
        # now on (so this crown can be recognised next time) and keep a copy for training
        dirs = stl_folders(load_settings())
        outside = find_case_files(dirs, truth)
        if outside:
            lib = cm.build_library(outside[0].parent, cache_dir=CACHE_DIR, files=outside)
            with sess.lock:
                sess.pool_all += [cm.Candidate(c.file, c.shade, c.case, c.unit, c.nest_id, c.part_id, list(c.poses), list(c.masks), list(c.heights))
                                  for c in lib if all(x.file != c.file for x in sess.pool_all)]
                sess.textured = None if sess.textured is None else sess.textured
            for f in outside:
                paths[f.name] = f
            if sess.textured is not None:
                cm.open_masks([c for c in sess.pool_all if c.case == truth], 1.5 if sess.textured else 0.0)
    wanted = {truth} | ({said} if said and not correct else set())  # the right case, and what it was mistaken for
    snap = dict(e)  # what the program said for this look, frozen now
    pool_now = list(sess.pool_all) + list(sess.extra_pool or [])
    per_case = {}
    for c in sess.pool_all:
        per_case.setdefault(c.case, []).append(c.file)
    in_dates_label = ("no - in the earlier days (second look)" if earlier else
                      ("yes" if in_dates else ("no - found outside the dates" if outside else "no - no STL file found")))
    row_head = [datetime.now().strftime("%H:%M:%S"), name, said or "no file", truth, "yes" if correct else "no", said_file,
                e.get("diff", ""), e.get("margin", ""), e.get("length", ""), round(sess.px_per_mm, 2), round(sess.scale_corr, 3),
                crown_category(e, truth if in_dates else "nofile", per_case), in_dates_label]
    top = "; ".join(f"{a['case']} {a['diff']}" for a in (e.get("alts") or [])[:5])
    rank = next((k + 1 for k, a in enumerate(e.get("alts") or []) if a["case"] == truth), "")
    n_files, dk = len(sess.pool_all), date_kind()

    def slow_part():
        """Copying the STL files (often from a network drive), working out how the crown lay and
        writing samples.csv take a moment - done in the background so the next step shows at once."""
        copied = []
        for c in pool_now:
            if c.case in wanted and c.file in paths and not (root / "stl" / c.file).exists():
                with contextlib.suppress(OSError):
                    shutil.copy2(paths[c.file], root / "stl" / c.file)
                    copied.append(c.file)
        position = crown_position(snap, [paths[c.file] for c in pool_now if c.case == truth and c.file in paths]) if truth != "nofile" else ""
        with TRAIN_LOCK:
            write_sample(root, row_head + [rank, top, n_files, position, dk, "first side", *crop, empty, top10(snap)] + date_facts(snap, truth, pool_now))
        if copied:
            JOB.say(line=f"Training: copied {', '.join(copied)}")
    threading.Thread(target=slow_part, daemon=True).start()
    if correct and said_file:
        learn_age(said_file)
    try:
        if correct and said_file:
            sess.confirm(e["id"], file=said_file)
        elif correct and truth == "nofile":
            with sess.lock:
                e["decision"] = "nofile"
        elif truth != "nofile" and any(c.case == truth for c in sess.pool_all):
            sess.confirm(e["id"], case=truth)
            with sess.lock:
                e["decision"] = "confirmed"
        else:
            with sess.lock:  # shown as the right case anyway, so the screen never keeps the wrong one
                e.update(case="" if truth == "nofile" else truth, file="", status="none", decision="corrected")
    except RuntimeError:
        with sess.lock:
            e.update(case=truth if truth != "nofile" else "", file="", status="none", decision="corrected")
    note = "" if in_dates else (f" Its STL file{'s were' if len(outside) > 1 else ' was'} outside the chosen dates; now included."
                                if outside else " No STL file for this case was found in the STL folders.")
    JOB.say(line=f"Training: {name} saved - program said {said or 'no file'}, " + ("right" if correct else f"right case {truth}") + note)
    TRAIN["count"] = TRAIN.get("count", 0) + 1
    total = TRAIN["count"]
    TRAIN["last"] = {"entry": e["id"], "truth": truth, "name": name}  # for the other side / side shot of this crown
    return dict({"saved": name, "folder": str(root), "count": total, "copied": [], "case": truth, "note": note.strip(),
                 "looks": e.get("looks", 0)}, **train_size())


def train_extra(body):
    """Training mode, optional: the crown just answered, turned over ("other side") or laid on its
    side ("on its side"), saved with the same answer. The crown is looked at afresh in the current
    picture (it may have been picked up and put down elsewhere), and the program's own first answer
    for this view is recorded - that's what shows how well it does on each side."""
    sess, last = LIVE.sess, TRAIN.get("last")
    if sess is None or not sess.running or not last:
        raise RuntimeError("Answer for the crown first.")
    view = "on its side" if body.get("view") == "side" else "other side"
    with sess.lock:
        frame = sess.frame
        tracks = list(sess.tracks)
    if frame is None or not tracks:
        raise RuntimeError("Put the crown back under the camera.")
    objs = sess._objects(frame)
    if not objs:
        raise RuntimeError("The crown wasn't found - hold still a moment.")
    d, cnt, _ = max(objs, key=lambda o: o[0].shape.area)  # training: one crown at a time
    ranked = sess._score(d, sess._pool())
    if sess.extra_pool:  # the second look's files count here too, as for the first side
        xpool = cm.scaled_pool(sess.extra_pool, sess._size(), cache=sess._xpool_cache)
        X, _ = cm.score_crowns([d], xpool)
        ranked = sorted(ranked + [(xpool[k], float(X[0, k])) for k in np.argsort(X[0])[:10] if np.isfinite(X[0, k])], key=lambda t: t[1])
    e = {"contour": cnt, "_ranked": ranked, "length": round(d.shape.length, 1)}
    truth, root = last["truth"], train_folder(create=True)
    stem = last["name"][:-4]
    name = f"{stem} {'side' if view == 'on its side' else 'other side'}.jpg"
    crop, empty = save_crown_crop(root, name, frame, e, sess)
    said = ranked[0][0].case if ranked else ""
    rank = next((k + 1 for k, (c, _) in enumerate(ranked) if c.case == truth), "")
    lead = (min([v for c, v in ranked if c.case != said] or [ranked[0][1]]) - ranked[0][1]) if ranked else ""
    with TRAIN_LOCK:
        write_sample(root, [datetime.now().strftime("%H:%M:%S"), name, said or "no file", truth,
                                 "yes" if said == truth else "no", ranked[0][0].file if ranked else "",
                                 round(ranked[0][1], 3) if ranked else "", round(lead, 3) if ranked else "", e["length"],
                                 round(sess.px_per_mm, 2), round(sess.scale_corr, 3), "", "", rank,
                                 "; ".join(f"{c.case} {v:.3f}" for c, v in ranked[:5]), len(sess.pool_all), "", date_kind(),
                                 view, *crop, empty, top10(e),
                                 cm.confidence(ranked[0][1], lead, e["length"] > 15) if ranked else 0])
    JOB.say(line=f"Training: {name} saved ({view}; program's first answer for this view: {said or 'no file'})")
    return dict({"saved": name, "said": said}, **train_size())


class CameraForPhoto:
    """Photo mode's own camera: a live preview and a full-resolution picture on request. Uses
    the live-mode camera instead if that is already running."""

    def __init__(self):
        self.cap, self.lock = None, threading.Lock()

    def _frame_source(self):
        if LIVE.sess is not None and LIVE.sess.running and LIVE.sess.frame is not None:
            return LIVE.sess
        return self.cap

    def open(self, body):
        """Start the camera in the background (returns at once; see status())."""
        cfg = dict(load_settings(), **(body.get("settings") or {}))
        if LIVE.sess is not None and LIVE.sess.running and LIVE.sess.frame is not None:
            return {"shared": True}
        source = str(body.get("source") or cfg.get("live_source", "camera:0"))
        with self.lock:
            if self.cap is not None and getattr(self.cap, "source", None) != source:
                self.cap.close()
                self.cap = None
            if self.cap is None:
                self.cap = lv.CaptureSession(int(source.split(":")[-1]), cfg.get("live_res", "3840x2160"))
                self.cap.source = source
        return {"shared": False}

    def status(self):
        if LIVE.sess is not None and LIVE.sess.running and LIVE.sess.frame is not None:
            return {"state": "ready", "text": "Camera ready", "error": None}
        return self.cap.status() if self.cap is not None else {"state": "off", "text": "", "error": None}

    def jpeg(self):
        src = self._frame_source()
        return getattr(src, "view_jpg", None) if src is not None else None

    def snap(self, body):
        src = self._frame_source()
        f = getattr(src, "frame", None) if src is not None else None
        if f is None:
            raise RuntimeError("No camera picture yet - give it a moment.")
        cfg = dict(load_settings(), **(body.get("settings") or {}))
        folder = DATA_DIR / "Camera photos"  # kept with the program's own data, not in the audit folder
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{datetime.now():%Y-%m-%d %H%M%S}.jpg"
        cm.imwrite(path, f, 95)
        return {"path": str(path)}

    def calibrate(self, body):
        """Photo mode's Calibrate (same idea as live mode): the camera focuses by itself, then
        locks focus and exposure; then the board's markers are checked in the picture."""
        cap = self.cap
        if cap is None or cap.src is None or cap.frame is None:
            raise RuntimeError("Open the camera first and wait for its picture.")
        cap.src.focus_then_lock(2.5)
        time.sleep(3.2)
        f = cap.frame
        obs = cm.detect_markers(f)
        found = sorted(obs)
        msg = f"Focus and exposure locked. Markers found: {len(found)} of 4"
        if len(found) == 4:
            try:
                marker = float(load_settings()["marker"])
                _, _, _, info = cm.rectify(f, None, None, marker, 12)
                w, h = info.get("board_mm", [0, 0])
                msg += f" - board {w:.0f} x {h:.0f} mm."
            except Exception:
                msg += "."
        else:
            missing = [n for k, n in enumerate(["top left", "top right", "bottom right", "bottom left"]) if k not in found]
            msg += f" (not seen: {', '.join(missing)}). Move the camera or the board so all four are in view."
        JOB.say(line=f"Photo mode: camera calibrated. {msg}")
        return {"message": msg, "markers": len(found)}

    def close(self):
        with self.lock:
            if self.cap is not None:
                self.cap.close()
            self.cap = None


CAM = CameraForPhoto()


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
    job.clock = Clock()
    if not isinstance(sys.stdout, _ThreadRouter):
        sys.stdout = _ThreadRouter(sys.stdout)
    sys.stdout.routes[threading.get_ident()] = _LogWriter(job)
    try:
        _run(job, cfg)
        job.clock.finish()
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
    out_root = Path(str(cfg["out_dir"]).strip().strip('"'))
    stl_dirs = stl_folders(cfg)
    d_from, d_to = date_range(cfg)
    day = range_key(d_from, d_to)
    span = f"{d_from:%a %b %d}" if d_from == d_to else f"{d_from:%a %b %d} - {d_to:%a %b %d}"
    run_dir = DATA_DIR / "work" / datetime.now().strftime("%Y-%m-%d %H%M%S")  # scratch space only
    run_dir.mkdir(parents=True, exist_ok=True)
    job.say(line=f"Photo mode: matching {Path(photo).name} against STL files from {span}")

    # 1. candidate files (usually already prepared in the background)
    prep_ready = PREP.status()["state"] == "ready" and PREP.key == (tuple(stl_dirs), str(day))
    span_prep = 0.0 if prep_ready else 0.5  # share of the bar for preparing files, if still needed
    files, lib = PREP.get(stl_dirs, str(day), lambda t, f: job.say(stage=t, frac=f))
    where = stl_dirs[0] if len(stl_dirs) == 1 else f"{len(stl_dirs)} folders"
    job.say(line=f"{len(files)} STL files from {span} in {where}")
    if not files:
        raise RuntimeError(f"No STL files from {span} were found in {where}. Check the dates and the folders.")
    puck_of = {}
    if use_reports:  # experimental: the nesting reports help matching (same as live mode)
        job.say(stage="Reading nesting reports", progress=0.3)
        puck_of = report_pucks(cfg, files, d_from, d_to, say=lambda t: job.say(stage=t), log=lambda m: job.say(line=m))
    if not lib:
        raise RuntimeError("None of those STL files has a 7-digit case number in its name.")
    if cfg.get("live_eliminate") and SESSION_CONFIRMED:
        before = len(lib)
        lib = [c for c in lib if c.file not in SESSION_CONFIRMED]
        job.say(line=f"{before - len(lib)} files already confirmed earlier this session left out")
    lib = [cm.Candidate(c.file, c.shade, c.case, c.unit, c.nest_id, c.part_id, list(c.poses), list(c.masks), list(c.heights))
           for c in lib]  # private copy: outlines get prepared for this photo
    cases = len({c.case for c in lib})
    job.say(line=f"{len(lib)} candidate files, {cases} cases")

    # 2. photo -> crowns -> matches
    a0 = 0.02 + span_prep  # the analysis fills the rest of the bar
    stage_say = lambda text, f: job.say(stage=text)
    stage_say("Reading the photo", 0.0)
    job.say(line=f"Photo: {photo}")
    img = cm.imread(photo)
    if img is None:
        raise RuntimeError(f"Could not open the photo {photo}.")
    ok_diff, ok_margin = thresholds(cfg["sensitivity"])
    refs = load_json(SHADE_FILE, {}) if use_shade else None
    try:
        res = cm.analyse(img, lib,
                         board_mm=None if cfg.get("board_auto", True) or cfg["scale_mode"] != "mat"
                         else (float(cfg["mat_w"]), float(cfg["mat_h"])),
                         marker=float(cfg["marker"]), margin=float(cfg["margin"]),
                         px_per_mm=float(cfg["px_per_mm"]) if cfg["scale_mode"] == "fixed" else None,
                         background="auto", use_color=use_shade, refs=refs or None,  # the background is recognised by itself
                         ok_diff=ok_diff, ok_margin=ok_margin, log=lambda m: job.say(line=m),
                         progress=stage_say, puck_of=puck_of, extra=extra_lib(stl_dirs_of(cfg), d_from),
                         focal_px=photo_focal(photo, img))
    except RuntimeError as e:
        raise RuntimeError(f"{e}. Make sure all four corner markers are in the photo.") from None
    rect, dets, rows, info = res["rect"], res["dets"], res["rows"], res["info"]
    if not dets:
        raise RuntimeError("No crowns were found in the photo. Check the lighting and the Background setting.")
    looks = {}
    if use_shade:
        if res["learned"]:
            saved = load_json(SHADE_FILE, {})
            saved.update(res["learned"])
            save_json(SHADE_FILE, saved)
        refs = load_json(SHADE_FILE, {})
        for d in dets:
            if d.lab is not None and refs:
                looks[d.idx] = min(refs, key=lambda sh: float(np.linalg.norm(d.lab - np.asarray(refs[sh]))))
    no_file = sum(1 for r in rows if r["status"] == "UNMATCHED")
    if no_file:
        job.say(line=f"{no_file} crowns have no matching STL file")
    if info["files_without_crown"]:
        job.say(line=f"{len(info['files_without_crown'])} files were not matched to any crown")

    # 3. save + prepare the viewer
    job.say(stage="Saving results", progress=0.95)
    scale = min(1.0, DISPLAY_MAX / max(rect.shape[:2]))
    disp = cv2.resize(rect, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else rect
    jpg = cv2.imencode(".jpg", disp, [cv2.IMWRITE_JPEG_QUALITY, 86])[1].tobytes()
    fdate = lambda f: (lambda d: d.strftime("%b %d") if d else "")(PREP.mtimes.get(f) or EXTRA.mtimes.get(f))
    for r in rows:  # the date each file was saved (shown instead of the shade)
        r["file_date"] = fdate(r.get("file") or "")
        for a in r.get("alts") or []:
            a["file_date"] = fdate(a.get("file") or "")
    if info.get("dates_suspect"):
        ds = info["dates_suspect"]
        job.say(line=f"These crowns don't fit the chosen dates well ({ds['nofile']}% without a file, size off by {ds['size']}%): nothing was accepted automatically")
    crowns = []
    for d, r in zip(dets, rows):
        poly = cv2.approxPolyDP(d.contour, 1.5, True).reshape(-1, 2) * scale
        x, y, w, h = cv2.boundingRect(d.contour)
        crowns.append(dict(r, poly=np.round(poly, 1).tolist(), bbox=[x * scale, y * scale, w * scale, h * scale],
                           area_mm2=round(d.shape.area, 1), looks_like=looks.get(d.idx, ""), decision=None))
    with job.lock:
        dim = cv2.GaussianBlur(disp, (0, 0), max(1.2, disp.shape[1] / 1400)) * 0.68  # gentler spotlight
        jpg_dim = cv2.imencode(".jpg", dim.astype(np.uint8), [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes()
        job.ctx = dict(rect=rect, dets=dets, rows=rows, lib=lib, run_dir=run_dir, jpg=jpg, jpg_dim=jpg_dim, limits=(ok_diff, ok_margin))
        job.result = dict(mode="shape", crowns=crowns, image={"w": disp.shape[1], "h": disp.shape[0]},
                          run_dir=str(run_dir), photo=str(photo), candidates=len(lib), cases=cases, span=span,
                          files_without_crown=info["files_without_crown"], scale=info["scale"],
                          case_files={c: fs for c, fs in case_files(lib).items() if len(fs) > 1},
                          dates_suspect=info.get("dates_suspect"),
                          busy_background=info.get("busy_background"),
                          range_note=range_note(d_from, d_to),
                          textured=info.get("textured"), thresholds={"diff": ok_diff, "margin": ok_margin},
                          display_ppm=round(cm.PPM * scale, 3))
        job.version += 1
    SESSION_CONFIRMED.update(r["file"] for r in rows if r["status"] == "OK" and r.get("file"))
    for r in rows:
        if r["status"] == "OK" and r.get("file") and (r.get("conf") or 0) >= 90:  # very sure matches only
            learn_age(r["file"])
        if r.get("earlier"):
            job.say(line=f"  crown #{r['det']}: {r['case']} ({r['file']}) found in a file from before the chosen dates")
    tally = {k: sum(1 for r in rows if r["status"] == k) for k in ("OK", "REVIEW", "UNMATCHED")}
    job.say(line=f"Photo mode: {len(dets)} crowns - {tally['OK']} matched, {tally['REVIEW']} to review, "
                 f"{tally['UNMATCHED']} without a matching file")
    for r in rows:
        if r["status"] == "OK":
            job.say(line=f"  crown #{r['det']}: {r['case']} ({r['file']}) matched automatically")


def apply_decision(det, cand):
    """Reviewer picks a case (cand index) or marks the crown as no match (cand None)."""
    ctx, res = JOB.ctx, JOB.result
    if not ctx:
        raise RuntimeError("There are no results to review yet.")
    for row, crown in zip(ctx["rows"], res["crowns"]):
        if row["det"] != det:
            continue
        if cand is None:
            upd = dict(status="NO MATCH", case="", shade="", file="", nest_id="", part_id="", cand=None, diff=None)
        else:
            k = ctx["lib"][int(cand)]
            diff = next((a["diff"] for a in row.get("alts", []) if a["cand"] == int(cand)), None)
            upd = dict(status="CONFIRMED", case=k.case, shade=k.shade, file=k.file, nest_id=k.nest_id,
                       part_id=k.part_id, cand=int(cand), diff=diff)
        row.update(upd)
        crown.update(upd)
        crown["decision"] = "none" if cand is None else "confirmed"
        JOB.say(line=f"Photo mode: crown #{det} " + ("marked as no match" if cand is None else f"confirmed as {upd['case']} ({upd['file']})"))
        if cand is not None and upd.get("file"):
            SESSION_CONFIRMED.add(upd["file"])
        return crown
    raise RuntimeError(f"Crown {det} is not in the results.")


def export(ok_diff, ok_margin):
    ctx = JOB.ctx
    if not ctx:
        raise RuntimeError("There are no results to export yet.")
    rows = []
    for row in ctx["rows"]:
        r = dict(row)
        if r["status"] in ("OK", "REVIEW"):  # slider may have moved since the run
            lim_d, lim_m = cm.accept_limits(ok_diff, ok_margin, r.get("long"), r.get("small"))
            r["status"] = "OK" if r.get("diff") is not None and r["diff"] <= lim_d and r["margin"] >= lim_m else "REVIEW"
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
        w.writerow(["case", "crowns on the board"])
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
        if u.path == "/stop":  # a newer version is starting: hand over (key from running.json)
            if q.get("key") == STOP_KEY:
                self._send(200, {"stopping": True})
                threading.Timer(0.3, lambda: os._exit(0)).start()
                return
            return self._send(403, {"error": "forbidden"})
        if not self._ok_origin(q):
            return self._send(403, {"error": "forbidden"})
        try:
            if u.path == "/api/settings":
                # default day: the previous workday - crowns out of the oven today were designed
                # and milled the workday before (and the one before that)
                d0, d1 = cm.default_range()
                saved = load_settings()
                ages = cm.SMART_AGES
                return self._send(200, dict(saved, mode="static", theme=saved.get("theme") if saved.get("theme") in ("dark", "light") else "dark",
                                            day_from=str(d0), day_to=str(d1), smart_ages=list(ages),
                                            smart_learned=sum((saved.get("age_counts") or {}).values()) >= 4,
                                            today=str(date.today()), version=VERSION))
            if u.path == "/api/job":
                since = int(q.get("since", 0))
                with JOB.lock:
                    el = time.time() - JOB.started
                    eta, p = None, JOB.progress
                    if JOB.state == "running" and JOB.clock is not None:
                        eta = round(JOB.clock.left(), 1)
                        p = max(JOB.progress, min(0.98, el / max(el + eta, 1e-6)))
                        JOB.progress = p
                    return self._send(200, {"state": JOB.state, "stage": JOB.stage, "progress": p,
                                            "elapsed": round(el, 1), "eta": eta,
                                            "error": JOB.error, "log": JOB.log[since:], "log_len": len(JOB.log),
                                            "notes": JOB.notes, "version": JOB.version})
            if u.path == "/api/update":  # only says whether a newer version is out (no address shown)
                return self._send(200, {"available": UPDATE.get("state") == "available", "version": UPDATE.get("version", "")})
            if u.path == "/api/prep":
                return self._send(200, PREP.status())
            if u.path == "/api/result":
                return self._send(200, JOB.result or {})
            if u.path == "/api/live/state":
                if LIVE.sess is None:
                    return self._send(200, {"running": False, "status": "Camera off", "hint": "", "entries": []})
                return self._send(200, LIVE.sess.state())
            if u.path == "/api/camera/status":
                return self._send(200, CAM.status())
            if u.path == "/api/photo/info":  # Smart in photo mode goes by the day the photo was taken
                d = photo_date(q.get("path", ""))
                if d is None:
                    return self._send(200, {})
                a, b = cm.default_range(d)
                return self._send(200, {"date": str(d), "smart_from": str(a), "smart_to": str(b)})
            if u.path == "/api/dates/estimate":
                return self._send(200, dates_estimate(q.get("from", ""), q.get("to", "")))
            if u.path == "/api/pucks":
                return self._send(200, REPORTS.status())
            if u.path == "/api/train/focus":
                return self._send(200, train_focus())
            if u.path == "/api/live/cameras":
                return self._send(200, {"cameras": lv.list_cameras()})
            if u.path == "/api/camera/stream":  # photo mode's camera preview
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                last, t_end = None, time.time() + 600
                try:
                    while time.time() < t_end and (CAM.cap is not None or (LIVE.sess is not None and LIVE.sess.running)):
                        jpg = CAM.jpeg()
                        if jpg is not None and jpg is not last:
                            self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " +
                                             str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n")
                            last = jpg
                        time.sleep(0.08)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                return
            if u.path == "/api/live/stream":  # live picture as a motion-JPEG stream
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                last = None
                try:
                    while LIVE.sess is not None and LIVE.sess.running:
                        jpg = LIVE.sess.view_jpg
                        if jpg is not None and jpg is not last:
                            self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " +
                                             str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n")
                            last = jpg
                        time.sleep(0.08)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                return
            if u.path == "/api/photo":  # a preview of the chosen photo
                path = resolve_photo(q.get("path", ""))
                img = cm.imread(path)
                sc = min(1.0, DISPLAY_MAX / max(img.shape[:2]))
                if sc < 1:
                    img = cv2.resize(img, None, fx=sc, fy=sc, interpolation=cv2.INTER_AREA)
                return self._send(200, cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes(), "image/jpeg")
            if u.path == "/api/image":
                key = "jpg_dim" if q.get("dim") == "1" else "jpg"
                return self._send(200, JOB.ctx.get(key, b""), "image/jpeg") if JOB.ctx else self._send(404, {})
            if u.path == "/api/listdir":
                return self._send(200, list_dir(q.get("path", ""), q.get("files") == "1"))
            if u.path == "/api/places":
                st = load_settings()
                return self._send(200, {"places": quick_places([*(st.get("stl_dirs") or []), st.get("out_dir"),
                                                                 str(Path(st.get("photo") or "").parent) if st.get("photo") else ""])})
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
                save_settings(body, from_screen=True)
                return self._send(200, {"saved": True})
            if u.path == "/api/browse":
                init = str(body.get("initial", "") or "")
                if init and Path(init).is_file():
                    init = str(Path(init).parent)
                p = DIALOGS.pick(body.get("kind", "folder"), init if init and Path(init).exists() else "")
                return self._send(200, {"available": p is not None, "path": p or ""})
            if u.path == "/api/live/start":
                return self._send(200, LIVE.start(body))
            if u.path == "/api/live/stop":
                LIVE.stop()
                return self._send(200, {"stopped": True})
            if u.path == "/api/live/pool":
                if LIVE.sess is not None:
                    a, b = date_range(body)
                    LIVE.sess.range_note = range_note(a, b)
                    LIVE.load_pool([str(d) for d in body.get("stl_dirs") or []], range_key(a, b))
                return self._send(200, {"ok": True})
            if u.path == "/api/live/limits":
                if LIVE.sess is not None:
                    LIVE.sess.set_limits(*thresholds(body.get("sensitivity", 50)))
                return self._send(200, {"ok": True})
            if u.path == "/api/live/clear":
                if LIVE.sess is not None:
                    LIVE.sess.clear()
                return self._send(200, {"ok": True})
            if u.path == "/api/live/options":
                if LIVE.sess is not None and "eliminate" in body:
                    LIVE.sess.eliminate = bool(body["eliminate"])
                return self._send(200, {"ok": True})
            if u.path == "/api/camera/open":  # photo mode: take a picture with the camera
                return self._send(200, CAM.open(body))
            if u.path == "/api/camera/snap":
                return self._send(200, CAM.snap(body))
            if u.path == "/api/camera/calibrate":
                return self._send(200, CAM.calibrate(body))
            if u.path == "/api/camera/close":
                CAM.close()
                return self._send(200, {"ok": True})
            if u.path == "/api/live/calibrate":
                if LIVE.sess is None:
                    raise RuntimeError("Start the camera first.")
                LIVE.sess.marker_mm = float(load_settings()["marker"])
                ppm = LIVE.sess.calibrate_all()
                st = load_settings()
                st["live_px_per_mm"] = ppm
                st["v"] = SETTINGS_VERSION
                save_json(SETTINGS_FILE, {k: st[k] for k in list(DEFAULTS) + ["v"] if k in st})
                return self._send(200, {"px_per_mm": round(ppm, 2)})
            if u.path == "/api/live/focus":
                if LIVE.sess is None:
                    raise RuntimeError("Start the camera first.")
                LIVE.sess.set_focus(float(body["focus"]))
                return self._send(200, {"focus": LIVE.sess.get_focus()})
            if u.path == "/api/live/autofocus":
                if LIVE.sess is None:
                    raise RuntimeError("Start the camera first.")
                return self._send(200, {"focus": LIVE.sess.autofocus_once()})
            if u.path == "/api/live/relearn":
                if LIVE.sess is None:
                    raise RuntimeError("Start the camera first.")
                LIVE.sess.reset_background()
                return self._send(200, {"ok": True})
            if u.path == "/api/live/camera_settings":
                if LIVE.sess is not None:
                    LIVE.sess.camera_settings()
                return self._send(200, {"ok": True})
            if u.path == "/api/live/confirm":
                if LIVE.sess is None:
                    raise RuntimeError("Live mode isn't running.")
                return self._send(200, LIVE.sess.confirm(body.get("entry"), body.get("file"), body.get("case"), bool(body.get("skip"))))
            if u.path == "/api/update/install":
                return self._send(200, install_update())
            if u.path == "/api/train/start":
                train_start()
                return self._send(200, {"ok": True})
            if u.path == "/api/train/stop":
                train_stop()
                return self._send(200, {"ok": True})
            if u.path == "/api/train/extra":
                return self._send(200, train_extra(body))
            if u.path == "/api/train/answer":
                return self._send(200, train_answer(body))
            if u.path == "/api/live/undo":
                if LIVE.sess is None:
                    raise RuntimeError("Live mode isn't running.")
                return self._send(200, LIVE.sess.undo())
            if u.path == "/api/prepare":
                dirs = [str(d).strip().strip('"') for d in (body.get("stl_dirs") or []) if str(d).strip()]
                if dirs:
                    a, b = date_range(body)
                    PREP.start(dirs, range_key(a, b))
                    cfg = load_settings()
                    if cfg.get("use_reports"):
                        REPORTS.start(str(cfg.get("reports_dir") or "").strip().strip('"'), a, b)
                return self._send(200, PREP.status())
            if u.path == "/api/run":
                if JOB.state == "running":
                    return self._send(409, {"error": "A match is already running."})
                cfg = dict(DEFAULTS, **body.get("settings", {}))
                JOB.reset()
                JOB.state = "running"
                threading.Thread(target=run_job, args=(cfg,), daemon=True).start()
                return self._send(200, {"started": True})
            if u.path == "/api/review":
                out = apply_decision(int(body["det"]), body.get("cand"))
                if body.get("ok_diff") is not None:
                    JOB.ctx["limits"] = (float(body["ok_diff"]), float(body["ok_margin"]))

                return self._send(200, out)
            if u.path == "/api/export":
                return self._send(200, export(float(body["ok_diff"]), float(body["ok_margin"])))
            if u.path == "/api/markers":  # Letter sheet of the four markers, opened ready to print
                dest = Path(str(body.get("out_dir") or DEFAULTS["out_dir"]).strip().strip('"'))
                dest.mkdir(parents=True, exist_ok=True)
                pdf = dest / "Crown Matcher markers.pdf"
                cm.marker_sheet_pdf(pdf, 30.0)  # always printed at the true size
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
    """If Crown Matcher is already open, return (address, its version)."""
    info = load_json(RUNNING_FILE, {})
    port = info.get("port")
    if not port:
        return None
    try:
        import urllib.request
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/ping", timeout=1.5) as r:
            j = json.loads(r.read())
            if j.get("app") == "crown-matcher":
                return f"http://127.0.0.1:{port}/", j.get("version"), info
    except (OSError, ValueError):
        pass
    return None


def stop_old(info):
    """Close an older copy that is still running, so its stale program code isn't used."""
    import urllib.request
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{info['port']}/stop?key={info.get('stop', '')}", timeout=2).read()
    except (OSError, ValueError):
        pass
    for _ in range(20):
        time.sleep(0.25)
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{info['port']}/ping", timeout=0.5).read()
        except OSError:
            return True
    return False


# ---------------------------------------------------------------- updates
# Where new versions are published (kept out of sight: never shown on screen or in messages).
_UPDATE_SRC = "aHR0cHM6Ly9hcGkuZ2l0aHViLmNvbS9yZXBvcy9EeW5kL2RpZ25pdGFzL3JlbGVhc2VzL2xhdGVzdA=="
UPDATE = {"state": "idle"}


def _version_tuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v))[:3]) or (0,)


def check_for_update():
    """At start-up only: is a newer version published? Looks at the newest few releases (also
    ones marked as pre-release) and takes the highest version that has the program zip attached.
    Quietly does nothing when run from the Python files instead of the installed program. The
    outcome is written to the Audit (without any address)."""
    if not (getattr(sys, "frozen", False) or os.environ.get("CM_UPDATE_URL")):
        return
    say = lambda m: JOB.say(line=f"Update check: {m}")
    try:
        url = os.environ.get("CM_UPDATE_URL") or base64.b64decode(_UPDATE_SRC).decode()
        url = re.sub(r"/latest/?$", "", url) + "?per_page=10"  # the list: a release marked as pre-release counts too
        req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "CrownMatcher"})
        with urllib.request.urlopen(req, timeout=10) as r:
            rels = json.loads(r.read().decode("utf-8"))
        if isinstance(rels, dict):
            rels = [rels]
        best = None
        for rel in rels:
            if rel.get("draft"):
                continue
            ver = str(rel.get("tag_name") or rel.get("name") or "").strip().lstrip("vV ")
            asset = next((a for a in rel.get("assets") or [] if str(a.get("name", "")).lower().endswith(".zip")), None)
            if asset and (best is None or _version_tuple(ver) > _version_tuple(best[0])):
                best = (ver, asset)
        if best is None:
            say("no published version with the program zip attached was found")
        elif _version_tuple(best[0]) > _version_tuple(VERSION):
            UPDATE.update(state="available", version=best[0], url=best[1].get("browser_download_url"), size=int(best[1].get("size") or 0))
            say(f"version {best[0]} is available")
        else:
            say(f"up to date (newest published version: {best[0]})")
    except Exception as e:
        UPDATE["state"] = "idle"
        say(f"the update page couldn't be reached ({type(e).__name__})")


def install_update():
    """Download the new version, unpack it next to the settings and swap it in after the program
    closes. Settings, learned values and the outline cache live in the user's own folder and are
    never touched; only the program folder is replaced."""
    if UPDATE.get("state") != "available":
        raise RuntimeError("No update to install.")
    work = DATA_DIR / "update"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    zpath = work / "new.zip"
    UPDATE["state"] = "downloading"
    req = urllib.request.Request(UPDATE["url"], headers={"User-Agent": "CrownMatcher", "Accept": "application/octet-stream"})
    with urllib.request.urlopen(req, timeout=60) as r, open(zpath, "wb") as fh:
        shutil.copyfileobj(r, fh, 1 << 20)
    if UPDATE.get("size") and zpath.stat().st_size != UPDATE["size"]:
        UPDATE["state"] = "available"
        raise RuntimeError("The download was incomplete. Try again later.")
    import zipfile
    with zipfile.ZipFile(zpath) as z:
        z.extractall(work / "new")
    exe = next((q for q in (work / "new").rglob("Crown Matcher.exe")), None)
    if exe is None:
        UPDATE["state"] = "available"
        raise RuntimeError("The new version could not be unpacked.")
    new_dir = exe.parent
    install_dir = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(os.environ.get("CM_UPDATE_INSTALL_DIR", work / "installed"))
    bat = work / "finish update.bat"
    bat.write_text("\r\n".join([
        "@echo off",
        "title Crown Matcher update",
        f'echo Updating Crown Matcher to {UPDATE["version"]} - one moment...',
        ":wait",
        f'tasklist /fi "PID eq {os.getpid()}" | find "{os.getpid()}" >nul && (timeout /t 1 /nobreak >nul & goto wait)',
        f'robocopy "{new_dir}" "{install_dir}" /E /R:5 /W:1 /NFL /NDL /NJH /NJS /NP >nul',
        f'start "" "{install_dir / "Crown Matcher.exe"}"',
        ""]), encoding="utf-8")
    UPDATE["state"] = "restarting"
    if os.name == "nt" and not os.environ.get("CM_UPDATE_DRYRUN"):
        subprocess.Popen(["cmd", "/c", str(bat)], creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0), close_fds=True)
        threading.Timer(1.0, lambda: os._exit(0)).start()  # close so the files can be replaced
    return {"restarting": True, "script": str(bat), "new": str(new_dir)}


def main():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    threading.Thread(target=check_for_update, daemon=True).start()  # an optional pop-up if a newer version is out
    if os.name == "nt":
        with contextlib.suppress(Exception):
            import ctypes
            ctypes.windll.kernel32.SetConsoleTitleW("Crown Matcher")
    existing = None if os.environ.get("CM_PORT") else already_running()
    if existing:
        url, ver, info = existing
        if ver == VERSION:
            print(f"Crown Matcher is already open at {url} - showing it in your browser.")
            if not os.environ.get("CM_NO_BROWSER"):
                webbrowser.open(url)
            return
        print(f"An older copy of Crown Matcher ({ver}) is still running - closing it.")
        if not stop_old(info):
            pid = info.get("pid")
            try:  # versions before 1.3 can't be asked to close: end that process directly
                import signal
                if pid:
                    os.kill(int(pid), signal.SIGTERM)
                    time.sleep(1.0)
            except (OSError, ValueError):
                pass
            if already_running():
                print("It didn't close. Close its window, then start Crown Matcher again.")
                time.sleep(8)
                return
    port = int(os.environ.get("CM_PORT") or free_port())
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    DIALOGS.warm_up()  # so the first Browse opens at once
    save_json(RUNNING_FILE, {"port": port, "pid": os.getpid(), "version": VERSION, "stop": STOP_KEY})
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
    import multiprocessing
    multiprocessing.freeze_support()  # the packaged program prepares STL files on several cores
    main()
