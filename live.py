"""
live.py - Live mode: a fixed camera looks down at a work surface; crowns are placed under it
and the program says, for each one, which case it belongs to.

How it works
  1. Frames are read continuously; a small copy of each is compared with the previous one.
  2. The program keeps a picture of the empty surface (learned by itself whenever nothing is
     on it, or on request). A crown is whatever is new and brighter or differently coloured
     on the work surface - which works with any surface colour and lighting, and ignores
     shadows, hands and anything off the surface (a carbon-fibre desk edge, the camera stand).
  3. When the scene has been still for a moment, every crown is outlined and compared with the
     candidate files. Several crowns can be on the surface at once; each is tracked by position.
  4. A confident answer is confirmed automatically when its crown is taken away; its file then
     leaves the pool, so each match makes the remaining ones easier (process of elimination).
  5. If two cases are close, turning the crown upside down gives a second view, which is
     combined with the first; that separates look-alikes and mirror-image teeth.

Sources: a camera (OpenCV; DirectShow on Windows), or a folder of test pictures.
"""
from __future__ import annotations

import csv
import os
import threading
import time
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

import crown_matcher as cm

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp"}
FOCAL_PX = 1370.0  # the IPEVO's focal length in pixels at 4K, fitted on the second set of training pictures


# ---------------------------------------------------------------- frame sources
LOCK_FOCUS = True  # Advanced "Lock focus and exposure": Calibrate focuses on the marker and keeps that focus


class CameraSource:
    """One camera. Opening only asks for the format and size; exposure (and, if switched on,
    focus) are locked after the first picture has arrived, because every setting can make a
    driver pause."""

    def __init__(self, index=0, res="3840x2160", lock=True, focus=None, api=None):
        if api is None:
            api = cv2.CAP_DSHOW if os.name == "nt" else cv2.CAP_ANY
        self.api = api
        self.cap = cv2.VideoCapture(int(index), api)
        if not self.cap.isOpened():
            raise RuntimeError(f"Camera {int(index) + 1} could not be opened. Is it plugged in and not used by another program?")
        w, h = (int(x) for x in str(res).lower().split("x"))
        self.cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))  # 4K over USB needs MJPEG
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, w)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, h)
        self.size = (int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT)))
        self.focus_range = (0.0, float(os.environ.get("CM_FOCUS_MAX", 255)))  # UVC cameras: usually 0-255
        self.want_lock, self.want_focus, self.locked = lock, focus, False
        # Camera settings are changed only by the thread that reads the pictures, between two
        # pictures: DirectShow drivers can crash (the camera "disconnects") when a setting is
        # changed from another thread while a picture is being read.
        self._cmds, self._cmd_lock, self._lock_at = [], threading.Lock(), None

    def _later(self, fn):
        with self._cmd_lock:
            self._cmds.append(fn)

    def _run_cmds(self):
        with self._cmd_lock:
            cmds, self._cmds = self._cmds, []
        for fn in cmds:
            try:
                fn()
            except cv2.error:
                pass
        if self._lock_at is not None and time.time() >= self._lock_at:
            self._lock_at = None
            self._sharp_before = sharpness(self._last) if getattr(self, "_last", None) is not None else None
            self._lock_now(None)
            self._verify_at = time.time() + 1.0  # then check the picture is still as sharp

    def set_focus(self, percent):
        """Manual focus as a percentage of the camera's range (autofocus off)."""
        lo, hi = self.focus_range
        self._later(lambda: (self.cap.set(cv2.CAP_PROP_AUTOFOCUS, 0), self.cap.set(cv2.CAP_PROP_FOCUS, lo + (hi - lo) * float(percent) / 100.0)))

    def get_focus(self):
        return None  # reading settings from another thread isn't safe either; the camera keeps its own

    def autofocus(self, on):
        self._later(lambda: self.cap.set(cv2.CAP_PROP_AUTOFOCUS, 1 if on else 0))

    def focus_on(self, box, done):
        """Focus on the marker: step the focus through its range, measure how sharp the marker is
        at each step, then go back to the sharpest and keep it. The marker lies on the mat, so the
        focus lands on the mat - never on a carpet, a desk or a wall behind it, which autofocus
        sometimes picks. `done(ok)` is called at the end; ok is False when the camera doesn't let
        its focus be set (then autofocus stays on). Runs between pictures, on the reading thread."""
        self._sweep = {"box": [int(v) for v in box], "done": done, "plan": None, "i": 0, "scores": [], "t": time.time() + 0.6}
        self._later(lambda: self._sweep_start())

    def _sweep_start(self):
        sw = getattr(self, "_sweep", None)
        if not sw:
            return
        pos = None
        try:
            pos = self.cap.get(cv2.CAP_PROP_FOCUS)  # where autofocus is now (if the driver says)
            self.cap.set(cv2.CAP_PROP_AUTOFOCUS, 0)
        except cv2.error:
            pass
        lo, hi = self.focus_range
        if pos is not None and pos > lo:
            span = max(30.0, 0.25 * (hi - lo))
            sw["plan"] = list(np.linspace(max(lo, pos - span), min(hi, pos + span), 9))
        else:
            sw["plan"] = list(np.linspace(lo, hi, 13))
        sw["refined"] = False
        self._sweep_set(sw["plan"][0])

    def _sweep_set(self, v):
        try:
            self.cap.set(cv2.CAP_PROP_FOCUS, float(v))
        except cv2.error:
            pass
        self._sweep["t"] = time.time() + 0.35  # let the lens move before measuring

    def _sweep_step(self, frame):
        sw = self._sweep
        if sw["plan"] is None or time.time() < sw["t"]:
            return
        x0, y0, x1, y1 = sw["box"]
        crop = frame[max(0, y0):max(0, y1), max(0, x0):max(0, x1)]
        sh = float(cv2.Laplacian(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var()) if crop.size else 0.0
        sw["scores"].append((sh, sw["plan"][sw["i"]]))
        sw["i"] += 1
        if sw["i"] < len(sw["plan"]):
            self._sweep_set(sw["plan"][sw["i"]])
            return
        best = max(sw["scores"])
        worst = min(s_ for s_, _ in sw["scores"])
        if not sw["refined"] and best[0] > 0 and (best[0] - worst) / best[0] > 0.15:
            step = abs(sw["plan"][1] - sw["plan"][0]) if len(sw["plan"]) > 1 else 10
            sw["plan"], sw["i"], sw["refined"] = list(np.linspace(best[1] - step, best[1] + step, 7)), 0, True
            self._sweep_set(sw["plan"][0])
            return
        ok = best[0] > 0 and (best[0] - worst) / best[0] > 0.15
        if ok:
            self._sweep_set(best[1])  # the sharpest marker: keep it
        else:
            try:
                self.cap.set(cv2.CAP_PROP_AUTOFOCUS, 1)  # focus can't be set on this camera: leave it to the camera
            except cv2.error:
                pass
        self.focus_found = best[1] if ok else None
        done, self._sweep = sw["done"], None
        try:
            done(ok)
        except Exception:
            pass

    def focus_then_lock(self, seconds=2.5):
        """Let the camera focus by itself for a moment, then lock focus, exposure and colour."""
        self.autofocus(True)
        self._lock_at = time.time() + seconds

    def lock(self, focus=None):
        self._later(lambda: self._lock_now(focus))

    def _lock_now(self, focus=None):
        """Fixed focus, exposure and white balance. The focus the camera just found is read first
        and set back after autofocus is switched off: many drivers otherwise jump back to an old
        manual focus position the moment autofocus goes off (the "snap" out of focus). Reading the
        current exposure and setting it back switches DirectShow cameras to manual at today's value."""
        found = getattr(self, "focus_found", None)
        native = found if (found is not None and LOCK_FOCUS and focus is None) else None  # found on the marker (camera's own units)
        if focus is None and native is None:
            # Exposure and white balance are locked; focus stays with the camera until Calibrate
            # has focused on the marker (see focus_on) - autofocus alone can pick the background.
            for prop, val in ((cv2.CAP_PROP_AUTOFOCUS, 1), (cv2.CAP_PROP_AUTO_WB, 0)):
                try:
                    self.cap.set(prop, val)
                except cv2.error:
                    pass
            try:
                e = self.cap.get(cv2.CAP_PROP_EXPOSURE)
                if e not in (None, 0, -1):
                    self.cap.set(cv2.CAP_PROP_EXPOSURE, e)
                else:
                    self.cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.25)
            except cv2.error:
                pass
            return
        pos = None
        try:
            pos = self.cap.get(cv2.CAP_PROP_FOCUS)
        except cv2.error:
            pass
        for prop, val in ((cv2.CAP_PROP_AUTOFOCUS, 0), (cv2.CAP_PROP_AUTO_WB, 0)):
            try:
                self.cap.set(prop, val)
            except cv2.error:
                pass
        if native is not None:
            try:
                self.cap.set(cv2.CAP_PROP_FOCUS, float(native))
            except cv2.error:
                pass
        elif focus is None and pos is not None and pos > 0:
            try:
                self.cap.set(cv2.CAP_PROP_FOCUS, pos)
            except cv2.error:
                pass
        try:
            e = self.cap.get(cv2.CAP_PROP_EXPOSURE)
            if e not in (None, 0, -1):
                self.cap.set(cv2.CAP_PROP_EXPOSURE, e)
            else:
                self.cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.25)
        except cv2.error:
            pass
        if focus is not None:
            lo, hi = self.focus_range
            self.cap.set(cv2.CAP_PROP_AUTOFOCUS, 0)
            self.cap.set(cv2.CAP_PROP_FOCUS, lo + (hi - lo) * float(focus) / 100.0)

    def settings_dialog(self):
        self._later(lambda: self.cap.set(cv2.CAP_PROP_SETTINGS, 1))  # the driver's own window

    def read(self):
        self._run_cmds()
        ok, frame = self.cap.read()
        if ok and getattr(self, "_sweep", None):
            self._sweep_step(frame)
        if ok:
            self._last = frame
            if getattr(self, "_verify_at", None) and time.time() >= self._verify_at:
                self._verify_at = None
                before = getattr(self, "_sharp_before", None)
                if LOCK_FOCUS and before and sharpness(frame) < 0.8 * before:
                    # this camera loses its focus when autofocus is switched off: leave autofocus on
                    try:
                        self.cap.set(cv2.CAP_PROP_AUTOFOCUS, 1)
                    except cv2.error:
                        pass
                    self.af_kept_on = True
        if ok and self.want_lock and not self.locked:
            self.locked = True
            self.focus_then_lock()  # the first picture is here: focus, then lock
        return frame if ok else None

    def close(self):
        try:
            self.cap.release()
        except Exception:
            pass


def open_camera(index, res="3840x2160", lock=True, focus=None, timeout=60.0, say=lambda text: None, alive=lambda: True):
    """Open a camera and wait for its first picture, giving up after `timeout` seconds.

    DirectShow is tried first (usually quickest); if it gives no picture within 25 s the
    Windows Media Foundation route is tried. A driver can block inside OpenCV, so each try
    runs in its own thread and is simply abandoned (and closed later) if it takes too long."""
    routes = [("DirectShow", cv2.CAP_DSHOW), ("Media Foundation", cv2.CAP_MSMF)] if os.name == "nt" else [("camera", cv2.CAP_ANY)]
    t0 = time.time()
    last_err = "no picture"
    for k, (name, api) in enumerate(routes):
        deadline = t0 + (timeout if k == len(routes) - 1 else min(25.0, timeout))
        if time.time() > deadline - 1 or not alive():
            break
        box = {}

        def attempt(box=box, api=api, deadline=deadline):
            try:
                src = CameraSource(index, res, lock, focus, api)
                f = None
                while f is None and time.time() < deadline and not box.get("abandoned"):
                    f = src.read()
                    if f is None:
                        time.sleep(0.1)
                if f is None:
                    src.close()
                    box["err"] = "the camera opened but sent no picture"
                    return
                if box.get("abandoned"):
                    src.close()  # it came back after we gave up on it
                    return
                box["src"], box["frame"] = src, f
            except Exception as e:
                box["err"] = str(e)

        th = threading.Thread(target=attempt, daemon=True)
        th.start()
        while th.is_alive() and time.time() < deadline and alive():
            say(f"Starting the camera ({name}) - {int(time.time() - t0)} s")
            th.join(0.5)
        if "src" in box:
            return box["src"], box["frame"]
        box["abandoned"] = True
        last_err = box.get("err") or f"no picture after {int(time.time() - t0)} seconds"
    if not alive():
        raise RuntimeError("Stopped.")
    raise RuntimeError(f"The camera didn't start ({last_err}). Unplug it and plug it back in, close other "
                       "programs that use it, or choose another camera, then try again.")


def now_tick(sess, every=3.0):
    """True at most every few seconds (for retrying slow things)."""
    t = time.time()
    if t - getattr(sess, "_tick", 0.0) >= every:
        sess._tick = t
        return True
    return False


def sharpness(frame):
    """How sharp the picture is (variance of the Laplacian on a central crop): higher is sharper."""
    h, w = frame.shape[:2]
    g = cv2.cvtColor(frame[h // 4:3 * h // 4, w // 4:3 * w // 4], cv2.COLOR_BGR2GRAY)
    g = cv2.resize(g, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
    return float(cv2.Laplacian(g, cv2.CV_64F).var())


class FolderSource:
    """Stands in for the camera: shows each test image for `hold` seconds, then an empty
    board for `gap` seconds (as if the crown had been picked up), then the next image."""

    def __init__(self, folder, hold=2.5, gap=1.2):
        self.files = sorted(p for p in Path(folder).iterdir() if p.suffix.lower() in IMAGE_EXT)
        if not self.files:
            raise RuntimeError(f"No test images in {folder}")
        self.hold, self.gap = hold, gap
        self.t0 = time.time()
        self.cache = {}
        first = self._img(0)
        self.size = (first.shape[1], first.shape[0])
        self.done = False

    def _img(self, k):
        if k not in self.cache:
            self.cache = {k: cm.imread(self.files[k])}
        return self.cache[k]

    def _empty(self, img):
        # the same scene without the crown: crowns filled with the surface colour
        small = cv2.resize(img, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA)
        g = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        bright = (g > np.percentile(g, 50) + 40).astype(np.uint8)
        bright = cv2.dilate(bright, np.ones((9, 9), np.uint8))
        n, lab, st, _ = cv2.connectedComponentsWithStats(bright)
        fill = np.median(small[bright == 0], axis=0)
        out = small.copy()
        for i in range(1, n):
            x, y, w, h, a = st[i]
            if w * h < 0.15 * small.shape[0] * small.shape[1] and not (abs(w - h) < 0.2 * max(w, h) and self._is_marker(g, x, y, w, h)):
                out[lab == i] = fill
        return cv2.resize(out, (img.shape[1], img.shape[0]), interpolation=cv2.INTER_LINEAR)

    @staticmethod
    def _is_marker(g, x, y, w, h):
        patch = g[y:y + h, x:x + w]
        return patch.size > 0 and (patch < 60).mean() > 0.25 and (patch > 200).mean() > 0.25

    def read(self):
        period = self.hold + self.gap
        t = time.time() - self.t0
        k = int(t // period)
        if k >= len(self.files):
            self.done = True
            k = len(self.files) - 1
            return self._empty(self._img(k))
        img = self._img(k)
        time.sleep(0.03)
        return img if (t % period) < self.hold or self.done else self._empty(img)

    def close(self):
        pass


def _windows_camera_names():
    """Camera names as Windows lists them (usually the same order as DirectShow)."""
    if os.name != "nt":
        return []
    try:
        import subprocess
        cmd = ["powershell", "-NoProfile", "-Command",
               "Get-PnpDevice -Class Camera,Image -Status OK | Select-Object -ExpandProperty FriendlyName"]
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=8,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        return [ln.strip() for ln in out.splitlines() if ln.strip()]
    except Exception:
        return []


def list_cameras(max_index=6):
    """The cameras' names, in the order OpenCV numbers them - without opening any camera
    (opening one to test it can disturb a camera that is in use, or even reset it).

    Best: DirectShow's own list (pygrabber), in exactly that order. Otherwise Windows' list of
    cameras, which is normally in the same order."""
    try:
        from pygrabber.dshow_graph import FilterGraph
        names = list(FilterGraph().get_input_devices())
        if names:
            return [{"id": f"camera:{i}", "name": n} for i, n in enumerate(names)]
    except Exception:
        pass
    names = _windows_camera_names()
    if names:
        return [{"id": f"camera:{i}", "name": n} for i, n in enumerate(names[:max_index])]
    return [{"id": "camera:0", "name": "Camera 1"}]


class CaptureSession:
    """Just a camera picture (for taking the board photo in photo mode). Opens in the
    background; `state` is starting / ready / error."""

    def __init__(self, index=0, res="3840x2160"):
        self.src, self.frame, self.view_jpg, self.running = None, None, None, True
        self.state, self.text, self.error, self.t0 = "starting", "Starting the camera", None, time.time()
        threading.Thread(target=self._run, args=(index, res), daemon=True).start()

    def _run(self, index, res):
        try:
            self.src, first = open_camera(index, res, lock=False, timeout=60.0,
                                          say=lambda t: setattr(self, "text", t), alive=lambda: self.running)
        except Exception as e:
            self.state, self.error, self.text = "error", str(e), str(e)
            return
        if not self.running:
            self.src.close()
            return
        self._show(first)
        self.state, self.text = "ready", "Camera ready"
        last_ok = time.time()
        while self.running:
            f = self.src.read()
            if f is None:
                if time.time() - last_ok > 5:
                    self.state, self.error = "error", "The camera stopped sending pictures."
                    break
                time.sleep(0.05)
                continue
            last_ok = time.time()
            self._show(f)

    def _show(self, f):
        self.frame = f
        if time.time() - getattr(self, "_last", 0.0) > 0.08:
            self._last = time.time()
            sc = min(1.0, 1280 / f.shape[1])
            ok, buf = cv2.imencode(".jpg", cv2.resize(f, None, fx=sc, fy=sc, interpolation=cv2.INTER_AREA),
                                   [cv2.IMWRITE_JPEG_QUALITY, 78])
            if ok:
                self.view_jpg = buf.tobytes()

    def status(self):
        return {"state": self.state, "text": self.text, "error": self.error, "seconds": int(time.time() - self.t0)}

    def close(self):
        self.running = False
        time.sleep(0.1)
        if self.src is not None:
            self.src.close()


# ---------------------------------------------------------------- the session
class LiveSession:
    def __init__(self, out_dir, marker_mm=30.0, background="auto", log=print):
        self.lock = threading.RLock()
        self.out_dir = Path(out_dir)
        self.marker_mm = float(marker_mm)
        self.background = background
        self.log = log
        self.src, self.running = None, False
        self.frame, self.frame_t, self.view_jpg = None, 0.0, None
        self.px_per_mm = 0.0
        self.marker_boxes = []
        self.pool_all, self.textured = [], None
        self.limits = (0.18, 0.02)
        self.entries, self.next_id = [], 1
        self.tracks = []      # entries currently on the surface
        self.current = None   # the entry shown in the side panel (the most recent change)
        self.status, self.hint = "Camera off", ""
        self.timing = 0.0
        self.bg_lab, self.bg_small, self.surface, self.bg_t = None, None, None, 0.0
        self.empty_frames = []
        self.relearn = False
        self.focus_score = 0.0
        self.calibrated = False
        self.sid = f"{time.time():.3f}"  # this camera session (crown numbers start again with each one)
        self.extra_pool = []   # second look: files from the workdays before the dates (set when ready)
        self.use_shade = False  # experimental shade matching (live baseline, see cm.ShadeBaseline)
        self.shades = cm.ShadeBaseline()
        self._white = None
        self.on_sure = None    # called with a file name when a crown is surely matched
        self.error = None
        self.eliminate = True    # confirmed files leave the list - two new crowns after their crown was taken away
        self.bg_version = 0      # counts each newly learned empty surface (training saves each one once)
        self.identified = 0      # counts crowns given a case (the interface reacts to it)
        self.health = ("Good", "ok", "", "")
        self.last_frame_t = 0.0
        self.moving_since = None
        self.motion_count, self.look_count, self.look_after_motion = 0, 0, 0  # for training's extra pictures
        # Size: a crown's outline sits a few mm above the surface, nearer the lens, so the camera
        # sees it slightly larger - the more so the higher the outline and the closer the camera.
        # For a resting position whose outline is h mm up, the photo is scaled by
        #     c0 - h * (pixels per mm) / FOCAL_PX
        # FOCAL_PX is the camera's focal length in pixels, fitted on the training pictures; c0
        # covers how exactly the marker was printed and keeps learning from confirmed crowns.
        self.scale_corr = 1.0   # c0
        self._spool_cache = {}
        self._xpool_cache = {}
        # The size is also fitted to the crowns themselves, so the program copes with set-ups that
        # change (mat raised or lowered, camera moved, marker not quite on the mat's level): after
        # a few crowns, the base size that makes the session's crowns fit their files best is used.
        self._size_rows = {}     # entry id -> (signature row data) for the size fit
        self._size_est = []      # recent fitted base sizes (smoothed with a median)
        self._size_pool = None   # (pose signatures, heights) the rows were computed against
        self.session_file = self.out_dir / "Live sessions" / f"{datetime.now():%Y-%m-%d %H%M%S}.csv"

    # ---- setup
    def set_pool(self, lib):
        with self.lock:
            self.pool_all = [cm.Candidate(c.file, c.shade, c.case, c.unit, c.nest_id, c.part_id, list(c.poses), list(c.masks), list(c.heights))
                             for c in lib]
            self.textured = None  # outlines are prepared on the first crown

    def set_limits(self, ok_diff, ok_margin):
        self.limits = (float(ok_diff), float(ok_margin))

    def start(self, source, res="3840x2160", lock=True, test_dir="", focus=None):
        """Opens the camera in the background (a 4K camera can take a few seconds) and
        returns at once; the status says when the picture is there or what went wrong."""
        self.stop()
        self.running = True
        self.status, self.hint, self.error = "Starting the camera", "Opening the camera - this can take a few seconds.", None

        def open_and_run():
            try:
                if str(source).startswith("folder") or source == "test":
                    src = FolderSource(test_dir)
                else:
                    src, first = open_camera(int(str(source).split(":")[-1]), res, lock, focus, timeout=60.0,
                                             say=lambda t: setattr(self, "hint", t), alive=lambda: self.running)
                    with self.lock:
                        self.frame, self.frame_t = first, time.time()
            except Exception as e:
                self.running = False
                self.status, self.hint, self.error = "Camera problem", str(e), str(e)
                return
            if not self.running:  # stopped while opening
                src.close()
                return
            self.src = src
            self._started_t = time.time()
            threading.Thread(target=self._grab_loop, daemon=True).start()
            self._work_loop()
        threading.Thread(target=open_and_run, daemon=True).start()
        return {"starting": True}

    def stop(self):
        self.running = False
        time.sleep(0.2)
        src, self.src = self.src, None
        if src is not None:
            try:
                src.close()
            except Exception:
                pass
        self.status = "Camera off"

    def camera_settings(self):
        if isinstance(self.src, CameraSource):
            self.src.settings_dialog()

    def set_focus(self, percent):
        if isinstance(self.src, CameraSource):
            self.src.set_focus(percent)
            self.relearn = True  # the picture changes with focus: learn the empty surface again

    def get_focus(self):
        return self.src.get_focus() if isinstance(self.src, CameraSource) else None

    def autofocus_once(self):
        """Let the camera focus by itself for a moment, then lock focus and exposure."""
        if not isinstance(self.src, CameraSource):
            return None
        self.src.focus_then_lock(2.5)
        time.sleep(3.0)
        return None

    def calibrate(self, frame=None):
        """Scale from a printed marker in view: its black square is marker_mm across."""
        f = frame if frame is not None else self.frame
        if f is None:
            raise RuntimeError("No camera picture yet.")
        obs = cm.detect_markers(f)
        if not obs:
            raise RuntimeError("No marker found in the picture. Put one printed marker in a corner of the view.")
        sides = [np.mean([np.linalg.norm(c[k] - c[(k + 1) % 4]) for k in range(4)]) for c in obs.values()]
        self.px_per_mm = float(np.mean(sides) / self.marker_mm)
        setup = getattr(self, "c0_setup", None)  # where the station's size correction was learned
        if setup and (abs(self.px_per_mm / max(setup.get("ppm", 0) or self.px_per_mm, 1e-6) - 1) > 0.08
                      or abs(setup.get("marker", self.marker_mm) - self.marker_mm) > 0.3):
            if abs(self.scale_corr - 1.0) > 1e-3:
                self.log(f"Live: the camera or the marker changed since the size correction was learned - starting afresh")
            self.scale_corr, self._size_est, self._spool_cache = 1.0, [], {}
            self.c0_setup = None
        boxes = []
        for c in obs.values():
            x0, y0 = c.min(0)
            x1, y1 = c.max(0)
            pad = (x1 - x0) * 0.35
            boxes.append((int(x0 - pad), int(y0 - pad), int(x1 + pad), int(y1 + pad)))
        self.marker_boxes = boxes
        self.marker_centres = {k: c.mean(axis=0) for k, c in obs.items()}  # where the marker was (for "Camera moved")
        self.marker_corners = next(iter(obs.values()))  # its white border is the colour reference
        self.relearn = True
        return self.px_per_mm

    def calibrate_all(self):
        """One step: let the camera focus and lock focus and exposure, read the marker for the
        scale, and learn the empty surface again (crowns lying there are painted out)."""
        if self.frame is None:
            raise RuntimeError("No camera picture yet.")
        if isinstance(self.src, CameraSource):
            self.src.focus_then_lock(2.5)
            time.sleep(3.2)  # wait for the focused, locked picture
            if LOCK_FOCUS:
                self.calibrate()  # find the marker first, then focus on it
                result = {}
                self.src.focus_on(self.marker_boxes[0], lambda ok: result.setdefault("ok", ok))
                t0 = time.time()
                while "ok" not in result and time.time() - t0 < 20:
                    time.sleep(0.1)
                self.focus_note = ("focused on the marker" if result.get("ok") else
                                   "this camera keeps focusing by itself")
                time.sleep(0.5)  # a picture at the final focus
        ppm = self.calibrate()
        n = self.crowns_in_view(self.frame)
        if n:
            raise RuntimeError(f"Take the crown{'s' if n > 1 else ''} out of view first ({n} on the mat), then press Calibrate again - "
                               "it needs an empty mat.")
        self.empty_checked = True  # the mat was empty: the empty-mat picture is taken as it is
        self.reset_background()
        self.calibrated = True
        return ppm

    def clear(self):
        """Wipe the live view: forget the crowns on the surface (nothing is confirmed) and look
        at the surface afresh."""
        with self.lock:
            for e in self.tracks:
                if e["decision"] is None:
                    e["decision"] = "cleared"
            self.tracks, self.current = [], None
            self.relearn = True
            self._force = True
            self.status, self.hint = "Cleared", ""
            self.log("Live: view cleared")

    def reset_background(self):
        """Learn the empty surface again from the next still picture (the surface must be empty)."""
        with self.lock:
            self.bg_lab = None
            self.empty_frames = []
            self.relearn = True

    # ---- loops
    def _grab_loop(self):
        while self.running and self.src is not None:
            f = self.src.read()
            if f is None:
                time.sleep(0.05)
                continue
            with self.lock:
                self.frame, self.frame_t = f, time.time()

    def _work_loop(self):
        prev, still_since, analysed, last_sharp, last_look, last_health = None, None, None, 0.0, 0.0, 0.0
        self._force = False
        while self.running:
            time.sleep(0.12)
            with self.lock:
                f, ft = self.frame, self.frame_t
            now = time.time()
            if f is None or now - ft > 3.0:
                if self.src is not None and f is not None:
                    self.health = ("No picture", "alert", "The camera stopped sending pictures.",
                                   "Check the USB cable, close other programs that use the camera, then stop and start the camera.")
                    self.health_all = [self.health]
                continue
            if not self.px_per_mm or (not self.marker_boxes and now_tick(self)):
                try:
                    self.calibrate(f)
                    self.log("Live: scale set from the marker")
                except RuntimeError:
                    if not self.px_per_mm:
                        self.status, self.hint = "Needs a marker", "Put ONE printed marker (cut out along its dashed line) in a corner of the view, then press Calibrate. Live mode needs just one."
                        self._check_health(f, moving=False)
                        self._render(f)
                        continue
            if now - last_sharp > 1.0:
                self.focus_score, last_sharp = sharpness(f), now
            small = cv2.cvtColor(cv2.resize(f, (480, int(480 * f.shape[0] / f.shape[1])), interpolation=cv2.INTER_AREA),
                                 cv2.COLOR_BGR2GRAY).astype(np.int16)
            # a crown is a tiny part of the picture: count clearly changed pixels rather than
            # averaging the whole frame (a 10 mm crown is ~200 pixels here)
            differs = lambda a, b: int(np.count_nonzero(np.abs(a - b) > 25)) >= 30
            moving = prev is not None and differs(small, prev)
            prev = small
            if now - last_health > 1.5:
                self._check_health(f, moving)
                last_health = now
            if moving:
                if still_since is not None:
                    self.motion_count += 1  # something moved (e.g. a crown turned over)
                still_since = None
                self.moving_since = self.moving_since or now
                self.status = "Hold still" if self.tracks else "Place a crown"
                self._render(f)
                continue
            self.moving_since = None
            still_since = still_since or now
            changed = analysed is None or differs(small, analysed) or self.relearn or self._force
            # look again every few seconds even if nothing seems to have changed, so the view
            # can never stay stuck on crowns that are gone
            due = now - last_look > 2.5
            if now - still_since >= 0.3 and (changed or due) and not self._refocusing(f, now - still_since):
                analysed, last_look, self._force = small, now, False
                t0 = time.time()
                try:
                    self._analyse(f)
                    self.look_count += 1
                    self.look_motion = self.motion_count  # this look came after the latest movement
                except Exception as e:  # keep the camera running whatever happens
                    self.status, self.hint = "Couldn't read the crown", str(e)
                self.timing = time.time() - t0
            elif now - still_since > 6 and not self.tracks and now - self.bg_t > 30:
                self._learn_empty(f)  # follow slow lighting changes while nothing is on the surface
            self._render(f)

    def _refocusing(self, f, still_for):
        """With autofocus on (the default), a hand in the picture can pull the focus; once the
        hand is gone the camera refocuses on the mat within a moment. A still picture that is
        clearly less sharp than this session's sharp pictures is not matched yet - the program
        waits (up to 3 s) for the focus to come back, so a crown is never read from a soft picture."""
        if LOCK_FOCUS or not isinstance(self.src, CameraSource) or not self.marker_boxes:
            return False
        # judged on the marker: always in the same place, sharp black-and-white edges, and the same
        # whether crowns lie on the mat or not
        x0, y0, x1, y1 = (int(v) for v in self.marker_boxes[0])
        crop = f[max(0, y0):max(0, y1), max(0, x0):max(0, x1)]
        if crop.size == 0:
            return False
        g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        sh = float(cv2.Laplacian(g, cv2.CV_64F).var())
        ref = getattr(self, "_sharp_ref", None)
        if ref is None or sh > ref:
            self._sharp_ref = sh  # the sharpest still picture so far...
        else:
            self._sharp_ref = 0.995 * ref + 0.005 * sh  # ...slowly following the set-up
        if ref and sh < 0.7 * ref and still_for < 3.0:
            self.status = "Focusing"
            return True
        return False

    # ---- picture health (passive: only says something when matching really suffers)
    def _crown_detail(self, f):
        """Brightness, contrast and share of clipped pixels inside the crowns on the surface (None
        if there are none): is there surface detail to compare, or is it washed out or too dark?"""
        with self.lock:
            contours = [e["contour"] for e in self.tracks if e.get("contour") is not None]
        if not contours:
            return None
        sc = 0.5
        g = cv2.cvtColor(cv2.resize(f, None, fx=sc, fy=sc, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2LAB)[..., 0]
        m = np.zeros(g.shape, np.uint8)
        for c in contours:
            cv2.drawContours(m, [(c * sc).astype(np.int32)], -1, 1, -1)
        m = cv2.erode(m, np.ones((7, 7), np.uint8))  # leave the edge out: only the crown's surface
        vals = g[m > 0].astype(np.float32)
        if vals.size < 200:
            return None
        hp = np.abs(g.astype(np.float32) - cv2.GaussianBlur(g.astype(np.float32), (0, 0), 3))[m > 0]
        # shadow: how much darker the mat is right next to the crowns than further away
        k1 = int(max(3, 1.5 * self.px_per_mm * sc)) | 1
        k2 = int(max(5, 6 * self.px_per_mm * sc)) | 1
        near = (cv2.dilate(m, np.ones((k1, k1), np.uint8)) > 0) & ~(m > 0)
        far = (cv2.dilate(m, np.ones((k2, k2), np.uint8)) > 0) & ~(cv2.dilate(m, np.ones((k1 * 2 + 1,) * 2, np.uint8)) > 0)
        shadow = 0.0
        if near.sum() > 50 and far.sum() > 50:
            ln, lf = float(np.percentile(g[near], 20)), float(np.median(g[far]))
            shadow = max(0.0, (lf - ln) / max(lf, 1.0))
        return float(np.median(vals)), float(np.percentile(hp, 75) * 2), float(np.mean(vals >= 250)), shadow

    def _sheet_not_cut(self, f):
        """Markers left on the print sheet: more than one marker in view (the sheet holds four), or
        white paper reaching well beyond the marker's own small white border."""
        half = cv2.resize(f, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
        obs = cm.detect_markers(half)
        if len(obs) >= 2:
            return True
        if not obs:
            return False
        c = next(iter(obs.values()))
        side = float(np.mean([np.linalg.norm(c[k] - c[(k + 1) % 4]) for k in range(4)]))
        g = cv2.cvtColor(half, cv2.COLOR_BGR2GRAY).astype(np.float32)
        ctr = c.mean(axis=0)
        white = np.percentile(g[int(max(0, ctr[1] - side)):int(ctr[1] + side), int(max(0, ctr[0] - side)):int(ctr[0] + side)], 95)
        # a ring from 1.0 to 1.6 marker sides out from the centre: on a cut marker that's the mat
        yy, xx = np.mgrid[0:g.shape[0], 0:g.shape[1]]
        d = np.maximum(np.abs(xx - ctr[0]), np.abs(yy - ctr[1]))
        ring = (d > 0.8 * side) & (d < 1.4 * side)  # the cut marker's own white border ends at ~0.63
        if ring.sum() < 50:
            return False
        frac_white = float(np.mean(g[ring] > 0.8 * white))
        return frac_white > 0.6

    def _check_health(self, f, moving):
        try:
            self.health_all = self._health(f, moving)
        except Exception:
            self.health_all = [("Good", "ok", "", "")]
        self.health = self.health_all[0]

    def _health(self, f, moving):
        """Everything that gets in the way of matching right now (several can apply at once),
        most serious first; [("Good", ...)] when nothing does. Lenient: only real problems."""
        issues = []
        add = lambda *x: issues.append(x)
        g = cv2.cvtColor(cv2.resize(f, (640, int(640 * f.shape[0] / f.shape[1])), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        surf = None
        if self.surface is not None:
            m, _ = self.surface
            surf = cv2.resize(m.astype(np.uint8), (g.shape[1], g.shape[0]), interpolation=cv2.INTER_NEAREST) > 0
        area = g[surf] if surf is not None and surf.mean() > 0.05 else g
        med = float(np.median(area))
        if not self.px_per_mm:
            return [("No marker", "alert", "The scale can't be read: no printed marker is visible.",
                     "Put one printed marker (cut out along its dashed line) flat in a corner of the view, then press Calibrate.")]
        if med < 18:
            add("Too dark", "alert", "The surface is almost black in the picture, so crown edges are hard to see.",
                    "Add light or raise the exposure in Camera settings.")
        if med > 225 or float(np.mean(area > 250)) > 0.25:
            add("Too bright", "alert", "Much of the surface is washed out to white, so crowns blend into it.",
                    "Lower the exposure in Camera settings, turn the light down, or use a darker matte surface.")
        if self.px_per_mm < 4.0:
            add("Too far", "alert", "The camera is so far away that a crown is only a few pixels across - too little to tell crowns apart.",
                    "Lower the camera or zoom in so the marker looks bigger, then press Calibrate.")
        if self.focus_score and self.focus_score < 8:
            add("Blurry", "alert", "The picture is out of focus, which blurs the crown outlines.",
                    "Use the Focus slider or Auto-focus, then lock.")
        # the marker: still there, and still the size it was at calibration?
        now = time.time()
        if now - getattr(self, "_marker_check", 0.0) > 3.0:
            self._marker_check = now
            half = cv2.resize(f, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
            obs = cm.detect_markers(half)
            self._marker_covered = False
            if obs:
                sides = [np.mean([np.linalg.norm(c[k] - c[(k + 1) % 4]) for k in range(4)]) * 2 for c in obs.values()]
                self._marker_seen, self._marker_ppm = now, float(np.mean(sides) / self.marker_mm)
                cal = getattr(self, "marker_centres", {})
                shifts = [np.linalg.norm(c.mean(axis=0) * 2 - cal[k]) / self.px_per_mm for k, c in obs.items() if k in cal]
                self._marker_shift = float(min(shifts)) if shifts else 0.0
                # contrast of the marker: black squares against the white border (dim light washes it out)
                c0 = next(iter(obs.values())) * 2
                self._marker_contrast = self._contrast(f, c0)
                if self._marker_shift > 6.0:
                    # the marker (or the camera) moved: follow it, so the marker itself is never taken for a crown,
                    # and learn the empty mat again as soon as nothing lies on it
                    x0, y0 = c0.min(axis=0); x1, y1 = c0.max(axis=0); pad = 0.25 * (x1 - x0)
                    self.marker_boxes = [(x0 - pad, y0 - pad, x1 + pad, y1 + pad)]
                    self.relearn = True
                else:
                    self._marker_covered = self._marker_has_something(f)
        if getattr(self, "_marker_check_sheet", 0.0) < now - 3.0:
            self._marker_check_sheet = now
            self._uncut = self._sheet_not_cut(f)
        if getattr(self, "_uncut", False):
            add("Cut markers", "alert", "The marker looks like it's still on the printed sheet: there is a large white area around it, "
                    "or several markers are in view together. The white paper confuses the picture and the scale.",
                    "Cut the marker out along its dashed line, keeping only its small white border, and stick it in a corner of the mat. Then press Calibrate.")
        seen = getattr(self, "_marker_seen", 0.0)
        if seen and now - seen < 8 and getattr(self, "_marker_ppm", 0.0):
            off = self._marker_ppm / self.px_per_mm - 1
            if abs(off) > 0.04:
                add("Recalibrate", "alert", f"The marker looks {abs(off) * 100:.0f} % {'bigger' if off > 0 else 'smaller'} than when the "
                        "program was calibrated: the camera has moved or zoomed, so crown sizes are off.",
                        "Clear the surface and press Calibrate.")
        elif now - getattr(self, "_started_t", now) > 8 and not getattr(self, "_marker_covered", False):
            add("Marker", "warn", "The printed marker isn't visible (moved, covered or out of view). Matching uses the scale from "
                    "the last calibration, which is only right if the camera hasn't moved since.",
                    "Put the marker back flat in a corner of the view, fully visible. If the camera was moved, press Calibrate.")
        if self.moving_since and time.time() - self.moving_since > 12:
            add("Moving", "warn", "The picture has kept changing for a while (a hand in view, a flickering light or a camera that moves).",
                    "Keep hands out of view between crowns and make sure the camera is fixed and the lights don't flicker.")
        if surf is not None and surf.mean() < 0.3:
            add("Surface", "warn", "Only a small part of the picture looks like a plain work surface.",
                    "Use a plain matte surface that fills most of the view, without patterns or seams.")
        detail = self._crown_detail(f)
        if detail is not None:
            cmed, contrast, clipped, shadow = detail
            # Only too dark is a problem today. Bright, washed-out crowns give crisp outlines: in the
            # 24 and 28 Dec batches they were right first more often (81 %) than crowns lit to show
            # surface detail (66 %). Surface detail only matters for crown anatomy, which isn't used yet.
            if cmed < 80:
                add("Crown detail", "warn", "The crowns look dark grey: too little light on them for a clean outline.",
                        "Raise the exposure in Camera settings or add light, then press Calibrate.")
        if getattr(self, "light_changed", False):
            add("Lighting", "warn", "Most of the surface looks different from when it was learned (the light or the camera's "
                    "brightness changed), so crowns can't be told apart from the surface.",
                    "Clear the surface and press Calibrate.")
        elif self.bg_lab is not None and not moving and not self.tracks:
            lo = 2.5 / self.px_per_mm
            lab_s = cv2.cvtColor(cv2.resize(f, None, fx=lo, fy=lo, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2LAB)
            if lab_s.shape == self.bg_small.shape:
                ch = self._change(lab_s, self.bg_small)
                sm, _ = self.surface
                if sm.shape == ch.shape and float(np.mean(ch[sm] > 35)) > 0.08:
                    add("Lighting", "warn", "The empty surface looks different from when it was learned (light or camera changed).",
                            "Clear the surface and press Calibrate.")
        # camera moved: the marker sits clearly elsewhere than at Calibrate (not too sensitive: 6 mm)
        if getattr(self, "_marker_shift", 0.0) > 6.0 and seen and now - seen < 8:
            add("Camera moved", "warn", f"The marker is {self._marker_shift:.0f} mm away from where it was at Calibrate: the camera (or the mat) has moved, "
                "so the learned empty surface no longer fits.", "Clear the surface and press Calibrate.")
        # a crown (or anything) lying on the marker: the marker can't be read and the crown is ignored
        with self.lock:
            on_marker = any(e.get("_on_marker") for e in self.tracks)
        # marker size: after many crowns, the size still has to be bent a lot - the marker was probably measured wrong
        if len(getattr(self, "_size_rows", [])) >= 8 and abs(self.scale_corr - 1.0) > 0.07:
            add("Marker size?", "warn", f"The crowns keep coming out about {abs(self.scale_corr - 1) * 100:.0f} % {'too small' if self.scale_corr > 1 else 'too big'}: "
                "the marker size entered may not be right.",
                "Measure one cut marker from dashed line to dashed line and check Advanced → Printed marker.")
        # too little light: the marker's black squares come out grey (the camera turns up its gain, the picture goes flat)
        if getattr(self, "_marker_contrast", 100.0) < 45:
            add("Too dark", "warn", "The picture is flat and grey: there is too little light on the mat, so outlines and the focus suffer.",
                "Turn on the room light or add light over the mat, then press Calibrate.")
        if self.marker_boxes and (on_marker or getattr(self, "_marker_covered", False)):
            add("Crown on marker", "warn", "Something lies on the marker, so the marker can't be read properly and that crown is left out.",
                "Take the crown off the marker, or move the marker to another corner and press Calibrate.")
        # crowns touching: one outline that fits no file and has two deep dents, like two crowns side by side
        with self.lock:
            looks = [(e.get("contour"), e.get("diff"), e.get("status")) for e in self.tracks]
        for cnt, diff, st in looks:
            if cnt is None or (st != "none" and (diff or 0) < 0.25):
                continue
            hull = cv2.convexHull(cnt, returnPoints=False)
            try:
                dfx = cv2.convexityDefects(cnt, hull)
            except cv2.error:
                dfx = None
            deep = [] if dfx is None else [d for d in dfx.reshape(-1, 4) if d[3] / 256.0 / self.px_per_mm > 1.0]
            # two crowns touch at a narrow contact; a bridge's units are joined by a wide connector
            pts = [cnt[d[2]][0].astype(float) for d in deep]
            neck = min((np.linalg.norm(a - b) for k, a in enumerate(pts) for b in pts[k + 1:]), default=99.0) / self.px_per_mm
            if len(deep) >= 2 and neck < 1.8 and cv2.contourArea(cnt) / self.px_per_mm ** 2 > 60:  # a bridge's connector is wider
                add("Crowns touching", "warn", "Two crowns seem to touch: their outlines run together, so neither can be matched.",
                    "Move the crowns apart so there is a little space around each.")
                break
        # dirty mat: only when it's really dirty (lots of specks on the empty surface)
        if not self.tracks and surf is not None and surf.mean() > 0.3:
            gg = g.astype(np.float32)
            spots = np.abs(gg - cv2.medianBlur(g, 9).astype(np.float32)) > 35
            spots &= surf
            n_sp, _, st_sp, _ = cv2.connectedComponentsWithStats(spots.astype(np.uint8))
            small = int(np.sum((st_sp[1:, cv2.CC_STAT_AREA] >= 1) & (st_sp[1:, cv2.CC_STAT_AREA] <= 40))) if n_sp > 1 else 0
            if small > 400 or float(spots.mean()) > 0.02:
                add("Dirty mat", "warn", "The mat is covered in specks (dust, crumbs or zirconia powder) that can blur outlines or look like tiny crowns.",
                    "Wipe the mat clean, then press Calibrate.")
        # light from one side only, so one part of the mat is much brighter than another
        if surf is not None and surf.mean() > 0.3:
            even = surf.copy()
            sc_ = g.shape[1] / f.shape[1]
            for (x0, y0, x1, y1) in self.marker_boxes:  # the marker is white on purpose: leave it out
                pad = (x1 - x0) * 0.4
                even[int(max(0, (y0 - pad) * sc_)):int((y1 + pad) * sc_), int(max(0, (x0 - pad) * sc_)):int((x1 + pad) * sc_)] = False
            v = g.astype(np.float32)
            v[~even] = float(np.median(g[even])) if even.any() else 0.0
            blur = cv2.GaussianBlur(v, (0, 0), 25)
            lo_, hi_ = np.percentile(blur[even], [5, 95]) if even.any() else (0.0, 0.0)
            # lenient: your mats measured up to 0.9x their own brightness from one part to another
            # and matched fine; only clearly one-sided light counts
            if hi_ - lo_ > max(55.0, 1.0 * med):
                add("Uneven light", "warn", "One part of the mat is much brighter than another, so crowns look different depending on where they lie.",
                    "Spread the light more evenly (a diffuser, or a second light on the other side).")
        if detail is not None:
            if clipped > 0.12 and cmed <= 190:
                add("Harsh light", "warn", "Bright shiny spots on the crowns wash out part of their surface.",
                    "Soften the light (a diffuser, or light reflected off a white card) or lower the exposure.")
            elif shadow > 0.45:
                add("Harsh light", "warn", "The crowns cast dark, hard shadows that can blur their outline.",
                    "Use softer, more diffuse light, or light from above as well as from the side.")
        # crowns at the very edge of the view are seen at an angle (and may be cut off)
        with self.lock:
            boxes = [cv2.boundingRect(e["contour"]) for e in self.tracks if e.get("contour") is not None]
        H, W = f.shape[:2]
        if any(x < 0.04 * W or y < 0.04 * H or x + w > 0.96 * W or y + h > 0.96 * H for x, y, w, h in boxes):
            add("Crown at edge", "warn", "A crown lies at the very edge of the view: it's seen at an angle and may be cut off.",
                "Place crowns nearer the middle of the view.")
        order = {"alert": 0, "warn": 1}
        issues.sort(key=lambda x: order.get(x[1], 2))
        return issues[:3] or [("Good", "ok", "The picture looks fine for matching.", "")]

    # ---- empty-surface model (the camera doesn't move, so "what changed" is the crowns)
    def learn_background(self, frames):
        """Empty-surface picture: the per-pixel median of a few frames (crowns that move
        between them drop out). Also works out the work surface: the largest smooth area."""
        self.bg_version = getattr(self, "bg_version", 0) + 1
        labs = [cv2.cvtColor(fr, cv2.COLOR_BGR2LAB) for fr in frames]
        med = np.median(np.stack(labs), axis=0).astype(np.uint8) if len(labs) > 1 else labs[0].copy()
        if not getattr(self, "empty_checked", False):
            med = self._clean_background(med)  # only before a Calibrate: crowns may still be lying there
        lo = 2.5 / self.px_per_mm
        with self.lock:
            self.bg_lab = med
            self.bg_small = cv2.resize(med, None, fx=lo, fy=lo, interpolation=cv2.INTER_AREA)
            self.surface = self._find_surface(med[..., 0], med)
            self.bg_t = time.time()
            self.relearn = False

    def crowns_in_view(self, f):
        """How many crown-like bright objects lie on the mat (the marker left out) - Calibrate
        wants an empty mat."""
        lab = cv2.cvtColor(f, cv2.COLOR_BGR2LAB)
        lo = 2.5 / self.px_per_mm
        small = cv2.resize(lab, None, fx=lo, fy=lo, interpolation=cv2.INTER_AREA)
        L = small[..., 0].astype(np.float32)
        disk = lambda r: cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
        flat = L - cv2.GaussianBlur(cv2.morphologyEx(L, cv2.MORPH_OPEN, disk(int(9 * 2.5))), (0, 0), 6)
        surface, _ = self._find_surface(lab[..., 0])
        if surface.shape != flat.shape:
            surface = cv2.resize(surface.astype(np.uint8), (flat.shape[1], flat.shape[0]), interpolation=cv2.INTER_NEAREST) > 0
        blobs = ((flat > 40) & surface).astype(np.uint8)
        for (x0, y0, x1, y1) in self.marker_boxes:  # the marker is white on purpose
            pad = (x1 - x0) * 0.3
            blobs[int(max(0, (y0 - pad) * lo)):int((y1 + pad) * lo), int(max(0, (x0 - pad) * lo)):int((x1 + pad) * lo)] = 0
        blobs = cv2.morphologyEx(blobs, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        n, _, st, _ = cv2.connectedComponentsWithStats(blobs)
        H, W = blobs.shape
        count = 0
        for i in range(1, n):
            x, y, w, h, a = st[i]
            if not 10 <= a / 6.25 <= 2000:
                continue
            if x < 0.04 * W or y < 0.04 * H or x + w > 0.96 * W or y + h > 0.96 * H:
                continue  # bright things at the very edge (the mat's rim, the camera arm) aren't crowns
            if max(w, h) > 3.5 * max(1, min(w, h)) and a / 6.25 < 150:
                continue  # long thin streaks (reflections) aren't crowns
            count += 1
        return count

    def _clean_background(self, lab):
        """Paint out anything bright that is already on the surface, so crowns lying there when
        the camera starts are still found (as soon as the surface model exists)."""
        lo = 2.5 / self.px_per_mm
        small = cv2.resize(lab, None, fx=lo, fy=lo, interpolation=cv2.INTER_AREA)
        L = small[..., 0].astype(np.float32)
        disk = lambda r: cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
        flat = L - cv2.GaussianBlur(cv2.morphologyEx(L, cv2.MORPH_OPEN, disk(int(9 * 2.5))), (0, 0), 6)
        surface, _ = self._find_surface(lab[..., 0])
        if surface.shape != flat.shape:
            surface = cv2.resize(surface.astype(np.uint8), (flat.shape[1], flat.shape[0]), interpolation=cv2.INTER_NEAREST) > 0
        blobs = ((flat > 40) & surface).astype(np.uint8)
        for (mx0, my0, mx1, my1) in self.marker_boxes:  # the marker belongs in the empty picture: never painted out
            pad = (mx1 - mx0) * 0.15
            blobs[int(max(0, (my0 - pad) * lo)):int((my1 + pad) * lo), int(max(0, (mx0 - pad) * lo)):int((mx1 + pad) * lo)] = 0
        blobs = cv2.dilate(cv2.morphologyEx(blobs, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)), disk(5))
        n, labels, st, _ = cv2.connectedComponentsWithStats(blobs)
        for i in range(1, n):
            x, y, w, h, a = st[i]
            if a / 6.25 > 2000:  # not a crown: leave it
                continue
            pad = 12
            x0, y0 = max(0, x - pad), max(0, y - pad)
            x1, y1 = min(blobs.shape[1], x + w + pad), min(blobs.shape[0], y + h + pad)
            X0, Y0 = int(x0 / lo), int(y0 / lo)
            X1, Y1 = min(lab.shape[1], int(x1 / lo)), min(lab.shape[0], int(y1 / lo))  # never past the picture's edge
            if X1 - X0 < 2 or Y1 - Y0 < 2:
                continue
            m = cv2.resize((labels[y0:y1, x0:x1] == i).astype(np.uint8), (X1 - X0, Y1 - Y0), interpolation=cv2.INTER_NEAREST)
            lab[Y0:Y1, X0:X1] = cv2.inpaint(np.ascontiguousarray(lab[Y0:Y1, X0:X1]), m, 5, cv2.INPAINT_TELEA)
        return lab

    def _learn_empty(self, f):
        """A still picture with no crown on the surface becomes (part of) the empty-surface model."""
        self.empty_frames = (self.empty_frames + [f])[-3:]
        self.learn_background(self.empty_frames)

    def _find_surface(self, L, lab=None):
        """The work surface: the mat the marker lies on. With a marker known, the mat is grown
        from the area right around the marker - similar brightness and just as smooth - so a
        carpet, a desk, a wheel or anything else around the mat is left out. Without a marker
        yet: the largest smooth area of the picture."""
        mat = self._mat_from_marker(L, lab)
        if mat is not None:
            return mat
        lo = 2.5 / self.px_per_mm if self.px_per_mm else 0.3
        small = cv2.resize(L, None, fx=lo, fy=lo, interpolation=cv2.INTER_AREA).astype(np.float32)
        hp = np.abs(small - cv2.GaussianBlur(small, (0, 0), 1.5))
        tex = cv2.blur(hp, (25, 25))
        H, W = tex.shape
        inner = np.zeros((H, W), bool)
        b = max(3, int(0.02 * W))
        inner[b:H - b, b:W - b] = True
        smooth = ((tex < 2.2 * (float(np.median(tex[inner])) + 0.2)) & inner).astype(np.uint8)
        disk = lambda r: cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
        smooth = cv2.morphologyEx(smooth, cv2.MORPH_CLOSE, disk(20))
        n, lab, st, _ = cv2.connectedComponentsWithStats(smooth)
        if n <= 1:
            return inner, lo
        big = (lab == (1 + int(np.argmax(st[1:, 4])))).astype(np.uint8)
        # crowns already lying there (and their crisp edges) leave holes in the "smooth" area:
        # they are on the surface, so fill every hole
        cnts, _ = cv2.findContours(big, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        filled = np.zeros_like(big)
        cv2.drawContours(filled, cnts, -1, 1, -1)
        filled = cv2.erode(filled, disk(5)) > 0  # keep a few mm off the surface's edge
        return filled, lo

    @staticmethod
    def _contrast(f, corners):
        """White border against black squares of the marker, in % of the brightness range."""
        ctr = corners.mean(0)
        inner = cv2.convexHull((ctr + (corners - ctr) * 0.85).astype(np.int32))
        x, y, w, h = cv2.boundingRect(inner)
        crop = f[max(0, y):y + h, max(0, x):x + w]
        if crop.size == 0:
            return 100.0
        m = np.zeros(crop.shape[:2], np.uint8)
        cv2.fillConvexPoly(m, inner - [max(0, x), max(0, y)], 1)
        L = cv2.cvtColor(crop, cv2.COLOR_BGR2LAB)[..., 0][m > 0].astype(np.float32)
        if L.size < 50:
            return 100.0
        return float(np.percentile(L, 95) - np.percentile(L, 10)) * 100 / 255

    def _marker_has_something(self, f):
        """Something lying on the marker: part of its box clearly differs from the empty mat
        picture (the marker's own black and white squares are in that picture too)."""
        if not self.marker_boxes or self.bg_lab is None:
            return False
        x0, y0, x1, y1 = (int(v) for v in self.marker_boxes[0])
        if self.bg_lab.shape[:2] != f.shape[:2]:
            return False
        a = cv2.cvtColor(f[max(0, y0):y1, max(0, x0):x1], cv2.COLOR_BGR2LAB)[..., 0].astype(np.int16)
        b = self.bg_lab[max(0, y0):y1, max(0, x0):x1, 0].astype(np.int16)
        if a.size == 0:
            return False
        diff = cv2.GaussianBlur(np.abs(a - b).astype(np.uint8), (0, 0), 3)
        return float(np.mean(diff > 45)) > 0.015  # a crown covers only a few % of the marker's box

    def _mat_from_marker(self, L, lab=None):
        if not self.marker_boxes or not self.px_per_mm:
            return None
        lo = 2.5 / self.px_per_mm
        small = cv2.resize(L, None, fx=lo, fy=lo, interpolation=cv2.INTER_AREA).astype(np.float32)
        ab = cv2.resize(lab[..., 1:3], (small.shape[1], small.shape[0]), interpolation=cv2.INTER_AREA).astype(np.float32) if lab is not None else None
        H, W = small.shape
        blur = cv2.GaussianBlur(small, (0, 0), 2.0)
        tex = cv2.blur(np.abs(small - cv2.GaussianBlur(small, (0, 0), 1.5)), (15, 15))
        x0, y0, x1, y1 = (v * lo for v in self.marker_boxes[0])
        cx, cy, side = (x0 + x1) / 2, (y0 + y1) / 2, max(x1 - x0, y1 - y0)
        yy, xx = np.mgrid[0:H, 0:W]
        d = np.maximum(np.abs(xx - cx), np.abs(yy - cy))
        ring = (d > 0.75 * side) & (d < 1.4 * side)
        if ring.sum() < 30:
            return None
        ref_L, ref_tex = float(np.median(blur[ring])), float(np.median(tex[ring]))
        # mostly the texture tells the mat from its surroundings; brightness only rules out what is
        # clearly different (a mat is often lit more on one side than the other)
        like = (np.abs(blur - ref_L) < max(30.0, 0.5 * ref_L)) & (tex < max(2.5 * ref_tex, ref_tex + 2.0))
        if ab is not None:  # and the same colour: a grey mat next to an olive carpet
            abb = cv2.GaussianBlur(ab, (0, 0), 2.0)
            ref_ab = np.median(abb[ring], axis=0)
            like &= (np.abs(abb[..., 0] - ref_ab[0]) + np.abs(abb[..., 1] - ref_ab[1])) < 9
        like |= d <= 0.75 * side  # the marker itself lies on the mat
        disk = lambda r: cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
        like = cv2.morphologyEx(like.astype(np.uint8), cv2.MORPH_OPEN, disk(2))
        like = cv2.morphologyEx(like, cv2.MORPH_CLOSE, disk(12))
        n, lab, st, _ = cv2.connectedComponentsWithStats(like)
        seed = lab[int(np.clip(cy, 0, H - 1)), int(np.clip(cx, 0, W - 1))]
        if seed == 0 or st[seed, 4] < 0.08 * H * W:
            return None  # the mat couldn't be told apart: fall back to the largest smooth area
        mat = (lab == seed).astype(np.uint8)
        cnts, _ = cv2.findContours(mat, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        filled = np.zeros_like(mat)
        cv2.drawContours(filled, cnts, -1, 1, -1)  # crowns lying on the mat are part of it
        b = max(3, int(0.02 * W))
        filled[:b], filled[-b:], filled[:, :b], filled[:, -b:] = 0, 0, 0, 0
        return cv2.erode(filled, disk(12)) > 0, lo  # keep about 5 mm off the mat's edge (shadows, tape, the stand)

    @staticmethod
    def _change(lab_f, lab_bg, drift=(0.0, 0.0, 0.0)):
        """How much brighter or more coloured each pixel is than the empty surface. Shadows
        (darker, same colour) don't count. `drift` is a whole-picture change in brightness and
        colour (the camera re-adjusting, a light coming on) that is taken out first."""
        dL = lab_f[..., 0].astype(np.int16) - lab_bg[..., 0].astype(np.int16) - np.int16(round(drift[0]))
        dab = (np.abs(lab_f[..., 1].astype(np.int16) - lab_bg[..., 1].astype(np.int16) - np.int16(round(drift[1])))
               + np.abs(lab_f[..., 2].astype(np.int16) - lab_bg[..., 2].astype(np.int16) - np.int16(round(drift[2]))))
        # colour change only counts where it isn't much darker: shadows, hands and sleeves are
        return np.maximum(dL, 0) + np.where(dL > -10, 1.5 * dab, 0)

    def _objects(self, f):
        """Crowns in the frame, as (Detection at the program's 10 px/mm, contour in frame pixels,
        centre), largest first. With an empty-surface picture, a crown is whatever is new on the
        work surface; without one yet, whatever is clearly brighter than the surface around it.
        Anything off the work surface (a carbon-fibre edge, a stand), touching the picture's
        edge (a hand, a sleeve) or on the marker is ignored."""
        s = cm.MPPM / self.px_per_mm
        lo = 2.5 / self.px_per_mm
        small_f = cv2.resize(f, None, fx=lo, fy=lo, interpolation=cv2.INTER_AREA)
        lab_s = cv2.cvtColor(small_f, cv2.COLOR_BGR2LAB)
        use_bg = self.bg_small is not None and self.bg_small.shape == lab_s.shape and self.bg_lab.shape[:2] == f.shape[:2]
        drift = (0.0, 0.0, 0.0)
        if use_bg:
            surface, _ = self.surface
            if surface.shape != lab_s.shape[:2]:
                surface = cv2.resize(surface.astype(np.uint8), (lab_s.shape[1], lab_s.shape[0]), interpolation=cv2.INTER_NEAREST) > 0
            # the typical difference over the surface is lighting, not crowns (they cover little of it)
            diff = lab_s.astype(np.int16) - self.bg_small.astype(np.int16)
            if surface.any():
                drift = tuple(float(np.median(diff[..., k][surface])) for k in range(3))
            small = self._change(lab_s, self.bg_small, drift)
            mask = ((small > 35) & surface).astype(np.uint8)
            if float(np.mean(mask[surface] > 0)) > 0.15:  # most of the surface "changed": lighting, not crowns
                self.light_changed = True
                return []
            self.light_changed = False
        else:
            L = lab_s[..., 0].astype(np.float32)
            disk = lambda r: cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
            bg = cv2.GaussianBlur(cv2.morphologyEx(L, cv2.MORPH_OPEN, disk(int(9 * 2.5))), (0, 0), 6)
            small = L - bg
            mask = (small > 40).astype(np.uint8)
        H, W = mask.shape
        border = max(3, int(0.02 * W))
        mask[:border], mask[-border:], mask[:, :border], mask[:, -border:] = 0, 0, 0, 0
        for (x0, y0, x1, y1) in self.marker_boxes:
            mask[max(0, int(y0 * lo)):int(y1 * lo), max(0, int(x0 * lo)):int(x1 * lo)] = 0
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
        n, labels, st, cen = cv2.connectedComponentsWithStats(mask)
        out = []
        if self.textured is None:
            self.textured = self.background == "carbon"
            cm.open_masks(self.pool_all, 1.5 if self.textured else 0.0)
        for i in range(1, n):
            x, y, w, h, a = st[i]
            if a / 6.25 < 8 or a / 6.25 > 1500:  # mm^2; bigger is a hand or a tool
                continue
            if x <= border + 1 or y <= border + 1 or x + w >= W - border - 1 or y + h >= H - border - 1:
                continue
            pad = int(5 * 2.5)
            X0, Y0 = max(0, int((x - pad) / lo)), max(0, int((y - pad) / lo))
            X1, Y1 = min(f.shape[1], int((x + w + pad) / lo)), min(f.shape[0], int((y + h + pad) / lo))
            if use_bg:
                # outline from the change itself, at full resolution: halfway between the
                # surface and the crown, which puts the edge where the eye sees it
                lab_c = cv2.cvtColor(f[Y0:Y1, X0:X1], cv2.COLOR_BGR2LAB)
                change = self._change(lab_c, self.bg_lab[Y0:Y1, X0:X1], drift)
                c = cv2.GaussianBlur(change.astype(np.float32), (0, 0), 1.0)
                inside = cv2.resize((labels[max(0, y - pad):y + h + pad, max(0, x - pad):x + w + pad] == i).astype(np.uint8),
                                    (X1 - X0, Y1 - Y0), interpolation=cv2.INTER_NEAREST) > 0
                level = float(np.percentile(c[inside], 75)) if inside.any() else 60.0
                m = (c > max(25.0, 0.5 * level)).astype(np.uint8)
                m = cv2.resize(m * 255, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
                m = (m > 127).astype(np.uint8) * 255
                cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
                if not cnts:
                    continue
                cnt = max(cnts, key=cv2.contourArea)
                if cv2.contourArea(cnt) / cm.MPPM ** 2 < 8:
                    continue
                bx, by, bw, bh = cv2.boundingRect(cnt)
                Hm, Wm = m.shape
                edges = (bx <= 1) + (by <= 1) + (bx + bw >= Wm - 1) + (by + bh >= Hm - 1)
                if edges >= 2:
                    continue  # the "change" fills the whole patch: a lighting difference, not a crown
                full = np.zeros_like(m)
                cv2.drawContours(full, [cnt], -1, 255, -1)
                # a crown stands out from the surface right around it in this very picture
                inside_s = cv2.resize(full, (X1 - X0, Y1 - Y0), interpolation=cv2.INTER_NEAREST) > 0
                k5 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (int(2 * 4 * self.px_per_mm) | 1,) * 2)
                ring = (cv2.dilate(inside_s.astype(np.uint8), k5) > 0) & ~inside_s
                if ring.sum() > 20 and inside_s.sum() > 20:
                    Lin, Lring = float(np.median(lab_c[..., 0][inside_s])), float(np.median(lab_c[..., 0][ring]))
                    abin = np.median(lab_c[..., 1:][inside_s], axis=0).astype(np.float32)
                    abring = np.median(lab_c[..., 1:][ring], axis=0).astype(np.float32)
                    if Lin - Lring < 15 and float(np.abs(abin - abring).sum()) < 10:
                        continue  # looks just like the surface around it
                (_, _), (rw, rh), _ = cv2.minAreaRect(cnt)
                if min(rw, rh) / cm.MPPM < 3.5 or max(rw, rh) / cm.MPPM > 65:
                    continue  # a sliver or something far longer than any bridge
                gray = cv2.resize(lab_c[..., 0], (full.shape[1], full.shape[0]), interpolation=cv2.INTER_AREA)
                colour = cm.crown_colour(lab_c, cv2.resize(full, (X1 - X0, Y1 - Y0), interpolation=cv2.INTER_NEAREST), self._white)
                trimmed = cm.trim_sprue(full, cm.MPPM)  # a possible sprue leftover: also compared without it
                try:
                    shape = cm.make_shape(full, cm.MPPM)
                except ValueError:
                    continue  # not a usable outline
                try:
                    alt = cm.make_shape(trimmed, cm.MPPM) if np.count_nonzero(trimmed) != np.count_nonzero(full) else None
                except ValueError:
                    alt = None
                d = cm.Detection(0, cnt, shape, colour, gray=gray, mask_ppm=full, alt_shape=alt)
            else:
                crop = cv2.resize(f[Y0:Y1, X0:X1], None, fx=s, fy=s, interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC)
                dets = cm.detect(crop, cm.PPM, None, texture_mm=1.5 if self.textured else 0.3)
                if not dets:
                    continue
                d = max(dets, key=lambda q: q.shape.area)
            contour_full = (d.contour.reshape(-1, 2) / s + [X0, Y0]).astype(np.int32)
            mo = cv2.moments(contour_full)
            centre = (mo["m10"] / max(mo["m00"], 1), mo["m01"] / max(mo["m00"], 1))
            if any(np.hypot(centre[0] - c2[0], centre[1] - c2[1]) < 3 * self.px_per_mm for _, _, c2 in out):
                continue
            out.append((d, contour_full, centre))
        out.sort(key=lambda t: -t[0].shape.area)
        return out

    REMOVE_AFTER = 2  # a confirmed file leaves the list once this many new crowns came after it

    def removed_files(self):
        """Files taken out of the list ("Remove confirmed files from the list"): a crown matched
        surely (or confirmed), taken away, and since then two new crowns have been placed. Until
        then its file stays, so a crown that's put back to check it again is still recognised -
        and putting it back starts the count again. Crowns lying on the surface keep their file."""
        if not self.eliminate:
            return set()
        last_done, on_surface = {}, {e.get("file") for e in self.tracks if e.get("file")}
        for e in self.entries:
            f = e.get("file")
            if f and e["decision"] in ("auto", "confirmed") and e.get("_done_at") is not None:
                last_done[f] = max(last_done.get(f, 0), e["_done_at"])
        gone = set()
        for f, at in last_done.items():
            if f in on_surface:
                continue
            # new crowns since it was taken away that turned out to be OTHER crowns (a crown put back
            # to re-check finds its own file again, so it doesn't count - and restarts the count)
            later = sum(1 for e in self.entries if e["id"] >= at and e.get("file") and e.get("file") != f)
            if later >= self.REMOVE_AFTER:
                gone.add(f)
        return gone

    def _pool(self, keep_file=None):
        removed = self.removed_files()
        removed.discard(keep_file)
        return [c for c in self.pool_all if c.file not in removed]

    def _size(self):
        return cm.SizeModel(self.scale_corr, self.px_per_mm, FOCAL_PX)

    def _scaled_pool(self, pool):
        """The pooled files as this camera sees them (shared core: cm.scaled_pool)."""
        spool = cm.scaled_pool(self.pool_all, self._size(), cache=self._spool_cache)
        by = {c.file: c for c in spool}
        return [by[c.file] for c in pool]

    def _score(self, d, pool):
        """Outline difference to every pooled file, best first: [(candidate, diff)]."""
        if not pool:
            return []
        spool = self._scaled_pool(pool)
        learned = {}
        S, _ = cm.score_crowns([d], spool, learned=learned)
        P = learned.get("prior")
        self._last_adj = {spool[j].file: float(P[0, j]) for j in np.flatnonzero(P[0])} if P is not None else {}
        pool = spool
        order = np.argsort(S[0])
        return [(pool[j], float(S[0, j])) for j in order if np.isfinite(S[0, j])]

    def _decide(self, ranked, shape, nviews=1, exclude=()):
        """One crown on its own (shared core: cm.judge with one crown)."""
        spool = self._scaled_pool(self._pool())
        idx = {c.file: k for k, c in enumerate(spool)}
        S = np.full((1, len(spool)), np.inf)
        for c, v in ranked:
            if c.file in idx and c.file not in exclude:
                S[0, idx[c.file]] = v
        j = cm.judge(S, [shape], spool, *self.limits, nviews=[nviews])[0]
        best = spool[j["cand"]] if j["cand"] is not None else None
        return best, j["margin"], j["status"], [(c, v) for c, v in ranked if c.file not in exclude]

    def _analyse(self, f):
        corners = getattr(self, "marker_corners", None)
        if corners is not None:  # the colour reference for this picture (follows small light changes)
            try:
                self._white = cm.marker_white(f, corners)
            except Exception:
                self._white = None
        return self._analyse_picture(f)

    def _analyse_picture(self, f):
        if self.bg_lab is None or (self.relearn and not self.tracks):
            self._learn_empty(f)  # first still picture (crowns already lying there are painted out)
        objs = self._objects(f)
        with self.lock:
            if self.bg_lab is not None and len(objs) > 12:
                self.status, self.hint = "Lighting changed", "Learning the empty surface again: clear the surface for a moment."
                self.reset_background()
                return
            px = self.px_per_mm
            # match what's on the surface now with the crowns seen before, by position
            unmatched = list(range(len(objs)))
            keep = []
            # a crown turned over or nudged usually lands within ~25 mm of where it was
            for e in sorted(self.tracks, key=lambda t: -t["id"]):
                best_k, best_d = None, 25.0 * px
                for k in unmatched:
                    dist = float(np.hypot(objs[k][2][0] - e["centre"][0], objs[k][2][1] - e["centre"][1]))
                    if dist < best_d:
                        best_k, best_d = k, dist
                if best_k is None:
                    self._finish(e)  # taken away
                    continue
                unmatched.remove(best_k)
                d, contour, centre = objs[best_k]
                moved = best_d > 2.0 * px
                patch = self._patch(f, centre)
                looks_different = float(np.mean(np.abs(patch - e["_patch"]))) > 8.0
                e["centre"], e["contour"], e["_patch"] = centre, contour, patch
                if moved or looks_different:
                    if e["status"] == "review" and not e["flipped"] and e["decision"] is None:
                        self._add_view(e, d)  # turned over: a second look
                    else:
                        self._new_look(e, d)  # moved or turned: look again
                keep.append(e)
            self.tracks = keep
            for k in unmatched:
                d, contour, centre = objs[k]
                e = dict(id=self.next_id, t=datetime.now().strftime("%H:%M:%S"), decision=None, flipped=False,
                         centre=centre, contour=contour, length=round(d.shape.length, 1), _patch=self._patch(f, centre))
                self.next_id += 1
                self.entries.append(e)
                self.tracks.append(e)
                self._new_look(e, d)
                self.current = e
            self._tidy()
            for e in self.tracks:
                e["_frame"] = f  # the picture it was last seen in (training mode saves it)
                if e.get("_size_det") is not e.get("_det"):
                    self._size_add(e, e["_det"])
                    e["_size_det"] = e["_det"]
            if self._size_update():
                for e in self.tracks:
                    if e["decision"] is None and len(e.get("views", [])) < 2:
                        self._new_look(e, e["_det"])
            self._settle()
            if not self.tracks:
                self.status, self.hint = "Place a crown", ""
                self.current = None
            elif self.current not in self.tracks:
                self.current = self.tracks[-1]
            self._set_status()

    def _tidy(self):
        """Crowns can't overlap. Overlapping outlines mean the view got confused (a crown found
        twice, a reflection, an outline left behind): keep the newest. And if many unexplained
        things pile up at once, start the view over."""
        boxes = {e["id"]: cv2.boundingRect(e["contour"]) for e in self.tracks if e.get("contour") is not None}
        drop = set()
        for a in self.tracks:
            for b in self.tracks:
                if a["id"] >= b["id"] or a["id"] in drop or b["id"] in drop or a["id"] not in boxes or b["id"] not in boxes:
                    continue
                ax, ay, aw, ah = boxes[a["id"]]
                bx, by, bw, bh = boxes[b["id"]]
                ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
                iy = max(0, min(ay + ah, by + bh) - max(ay, by))
                if ix * iy > 0.3 * min(aw * ah, bw * bh):
                    drop.add(a["id"])  # the older one
        for e in self.tracks:
            if e["id"] in drop and e["decision"] is None:
                e["decision"] = "cleared"
        self.tracks = [e for e in self.tracks if e["id"] not in drop]
        unexplained = [e for e in self.tracks if e.get("status") == "none" and e["decision"] is None]
        if len(self.tracks) > 10 or len(unexplained) > 4:
            for e in self.tracks:
                if e["decision"] is None:
                    e["decision"] = "cleared"
            self.tracks, self.current = [], None
            self.reset_background()  # something changed in the whole picture: look at it afresh
            self.hint = "The view was reset: too many unexplained shapes at once."

    def _patch(self, f, centre):
        """A small picture of the crown and its surroundings, to notice when it was touched."""
        half = int(15 * self.px_per_mm)
        x, y = int(centre[0]), int(centre[1])
        crop = f[max(0, y - half):y + half, max(0, x - half):x + half]
        if crop.size == 0:
            return np.zeros((48, 48), np.float32)
        g = cv2.cvtColor(cv2.resize(crop, (48, 48), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        return g.astype(np.float32)

    # ---- size fitted from the session's crowns
    def _size_add(self, e, d):
        """Remember this crown's outline for the size fit (its best-rotation correlation with
        every resting outline of every file, computed once)."""
        if not self.pool_all:
            return
        key = len(self.pool_all)
        if self._size_pool is None or self._size_pool[0] != key:
            P, owner, _ = cm._pose_table(self.pool_all)
            H = np.array([c.heights[k] if k < len(c.heights) else 3.0 for c in self.pool_all for k in range(len(c.poses))])
            self._size_pool = (key, P, H, np.conj(np.fft.rfft(P, axis=1)), (P ** 2).sum(1))
            self._size_rows = {}
        _, P, H, FP, p2 = self._size_pool
        sig = d.shape.sig
        C = np.fft.irfft(np.conj(FP) * np.conj(np.fft.rfft(sig))[None, :], n=cm.NA, axis=1)
        self._size_rows[e["id"]] = (float((sig ** 2).sum()), C.max(axis=1))
        if len(self._size_rows) > 60:
            self._size_rows.pop(next(iter(self._size_rows)))

    def _size_fit(self):
        """Base size (c0) at which the session's crowns fit their best files best. Robust: the
        worst quarter (crowns without a file, odd outlines) is left out of the score."""
        if self._size_pool is None or len(self._size_rows) < 4:
            return None
        _, P, H, FP, p2 = self._size_pool
        skip = {e["id"] for e in self.entries if e["decision"] in ("nofile", "corrected")}
        keep = [r for k, r in self._size_rows.items() if k not in skip]
        if len(keep) < 4:
            return None
        d2 = np.array([r[0] for r in keep])
        cmax = np.array([r[1] for r in keep])
        return cm.fit_size(d2, cmax, self.pool_all, self._size())

    def _size_update(self):
        est = self._size_fit()
        if est is None:
            return False
        if len(self._size_est) >= 4:
            med = float(np.median(self._size_est))
            if abs(est - med) > 0.06:
                return False  # an outlier (e.g. several pictures of a crown without a file): ignore it
            est = float(np.clip(est, med - 0.03, med + 0.03))  # and move only gradually
        self._size_est = (self._size_est + [est])[-9:]
        new = float(np.median(self._size_est))
        changed = abs(new - self.scale_corr) > 0.004
        self.scale_corr = new
        return changed

    def _new_look(self, e, d):
        e["looks"] = e.get("looks", 0) + 1  # each fresh look (moved, turned over, laid on its side)
        e["_det"] = d
        e["small"] = cm.is_small(d.shape)
        ranked = self._score(d, self._pool(keep_file=e.get("file") if e["decision"] in ("auto", "confirmed") else None))
        e["views"] = [{c.file: v for c, v in ranked}]
        e["_ranked"] = ranked
        e["_adj"] = dict(getattr(self, "_last_adj", {}))  # the learned ranking for this look
        e["flipped"] = False

    def _add_view(self, e, d):
        """The same crown, other side up: average both views' differences per file."""
        ranked2 = {c.file: (c, v) for c, v in self._score(d, self._pool())}
        adj2 = dict(getattr(self, "_last_adj", {}))
        e["_adj"] = {f: 0.5 * (e.get("_adj", {}).get(f, 0.0) + adj2.get(f, 0.0)) for f in set(e.get("_adj", {})) | set(adj2)}
        combined = [(ranked2[f][0], 0.5 * (v1 + ranked2[f][1])) for f, v1 in e["views"][0].items() if f in ranked2]
        combined.sort(key=lambda t: t[1])
        e["views"].append({c.file: v for c, v in ranked2.values()})
        e["_ranked"] = combined
        e["_det"] = d
        e["flipped"] = True
        self.current = e

    def _settle(self):
        """Give the crowns on the surface their files, all at once and without two crowns sharing a
        file - with the same judge as photo mode (cm.judge), so confidence, limits and 'no file'
        work exactly alike in every mode."""
        todo = [e for e in self.tracks if e["decision"] not in ("confirmed", "nofile", "corrected")]  # decided by the person: kept
        taken = {e["file"] for e in self.tracks if e["decision"] in ("confirmed", "corrected") and e.get("file")}
        if not todo:
            return
        spool = self._scaled_pool(self._pool())
        idx = {c.file: k for k, c in enumerate(spool)}
        S = np.full((len(todo), len(spool)), np.inf)
        for i, e in enumerate(todo):
            for c, v in e["_ranked"]:
                if c.file in idx and c.file not in taken:
                    S[i, idx[c.file]] = v
        sure = [e["file"] for e in self.entries if e.get("file") and (e["decision"] in ("auto", "confirmed", "corrected")
                                                                      or (e.get("status") == "ok" and e not in todo))]
        prior = cm.puck_prior(spool, getattr(self, "puck_of", None), sure)  # experimental, nesting reports
        LP = np.zeros_like(S)  # the learned ranking (shared core: cm.learned_adjust / cm.judge_learned)
        for i, e in enumerate(todo):
            for f, a in (e.get("_adj") or {}).items():
                if f in idx:
                    LP[i, idx[f]] = a
        C = self.shades.matrix([e["_det"].lab for e in todo], spool) if self.use_shade else None
        res = cm.judge_learned(S, [e["_det"].shape for e in todo], spool, *self.limits, nviews=[len(e["views"]) for e in todo], prior=prior,
                               Ccol=C, w_color=1.0 if C is not None else 0.0, learned=LP)
        for e, j in zip(todo, res):
            ranked = [(c, v) for c, v in e["_ranked"] if c.file not in taken]
            best = spool[j["cand"]] if j["cand"] is not None else None
            best = self._other_unit(e, best, ranked)
            if j["status"] != "ok" and self.eliminate:
                gone = self.removed_files()
                if gone:
                    if e.get("_gone_for") is not e.get("_det"):
                        e["_gone_ranked"] = self._score(e["_det"], [c for c in self.pool_all if c.file in gone])[:3]
                        e["_gone_for"] = e["_det"]
                    rr = e.get("_gone_ranked") or []
                    here = ranked[0][1] if ranked else cm.unmatched_cost(e["_det"].shape, len(e["views"]))
                    if rr and rr[0][1] < min(here, cm.unmatched_cost(e["_det"].shape, len(e["views"]))) - 0.03:
                        c, val = rr[0]  # a re-check, or an earlier crown took this file by mistake: show it, to be checked
                        e.update(file=c.file, case=c.case, shade=c.shade, diff=round(val, 3),
                                 margin=round((ranked[0][1] if ranked else val + 0.05) - val, 3), status="review", reused=True,
                                 alts=[dict(file=x.file, case=x.case, shade=x.shade, diff=round(v, 3)) for x, v in ranked[:4]])
                        continue
            if j["status"] != "ok" and self.extra_pool:
                # second look: a few workdays before the dates (prepared in the background, so no waiting)
                if e.get("_extra_for") is not e.get("_det"):
                    xpool = cm.scaled_pool(self.extra_pool, self._size(), cache=self._xpool_cache)
                    X, _ = cm.score_crowns([e["_det"]], xpool)
                    e["_extra_ranked"] = [(xpool[k], float(X[0, k])) for k in np.argsort(X[0]) if np.isfinite(X[0, k])][:6]
                    e["_extra_for"] = e["_det"]
                gone = self.removed_files()
                xr = [(c, v) for c, v in e.get("_extra_ranked", []) if c.file not in taken and c.file not in gone]
                got = cm.second_look(ranked, xr, e["_det"].shape, *self.limits, n_crowns=len(todo), nviews=len(e["views"]))
                if got:
                    c, val, lead, st = got
                    taken.add(c.file)
                    if not e.get("_earlier_logged"):
                        e["_earlier_logged"] = True
                        self.log(f"Live: crown {e['id']} - second look: {c.case} ({c.file}), from before the chosen dates")
                    e.update(file=c.file, case=c.case, shade=c.shade, diff=round(val, 3), margin=round(lead, 3), status=st, earlier=True,
                             alts=[dict(file=x.file, case=x.case, shade=x.shade, diff=round(v, 3)) for x, v in sorted(ranked[:4] + xr[:2], key=lambda t: t[1])[:5]])
                    if st == "ok" and not e.get("_counted"):
                        e["_counted"] = True
                        self.identified += 1
                    continue
            e.update(file=best.file if best else "", case=best.case if best else "", shade=best.shade if best else "",
                     diff=round(ranked[0][1], 3) if ranked else None, margin=round(j["margin"], 3), status=j["status"],
                     alts=[dict(file=c.file, case=c.case, shade=c.shade, diff=round(v, 3)) for c, v in ranked[:5]])
            if j["status"] == "ok" and not e.get("_counted"):
                e["_counted"] = True
                self.identified += 1
                self.log(f"Live: crown {e['id']} identified as {e['case']} ({e['file']})")
            if j["status"] == "ok" and not e.get("_shade_taught") and best is not None and \
                    cm.confidence(e.get("diff"), j["margin"], e.get("length", 0) > 15) >= 90:
                e["_shade_taught"] = True  # a very sure match: its colour joins the live baseline of its shade
                self.shades.add(best.shade, e["_det"].lab)

    def _other_unit(self, e, best, ranked):
        """Crowns of one case are told apart by their own files (A1 1 ..., A1 2 ...). If this
        crown's best file is a unit already used by another crown this session, and another unit
        of the same case fits about as well, it is that other crown - not the same one again."""
        if best is None:
            return None
        units = [c for c, v in ranked if c.case == best.case]
        if len(units) < 2:
            return best
        used = {x["file"] for x in self.entries if x is not e and x.get("case") == best.case and x.get("file")
                and (x["decision"] in ("auto", "confirmed") or x in self.tracks)}
        if best.file not in used:
            return best
        dv = {c.file: v for c, v in ranked}
        for c in units:
            if c.file not in used and dv[c.file] <= dv[best.file] + 0.05:
                return c
        return best  # the same crown again (e.g. put back): it keeps its file and isn't counted twice

    def _set_status(self):
        e = self.current
        if e is None:
            return
        n = len(self.tracks)
        many = f" ({n} crowns on the surface)" if n > 1 else ""
        if e["decision"] == "confirmed":
            self.status, self.hint = "Confirmed" + many, "Take the crown away and place the next one."
        elif e["status"] == "ok":
            self.status, self.hint = "Matched" + many, ""
        elif e["status"] == "review" and not e["flipped"]:
            self.status, self.hint = "Check" + many, "Two cases are close. Turn the crown upside down for a second look."
        elif e["status"] == "review":
            self.status, self.hint = "Check" + many, "Still close after the second look. Pick the case below."
        else:
            out_of_range = getattr(self, "range_note", "")
            self.status, self.hint = "No matching file" + many, ("No STL file from the chosen dates fits this crown." +
                                                                  (" " + out_of_range if out_of_range else ""))

    def _finish(self, e):
        """The crown was taken away: a confident match is confirmed automatically."""
        e.pop("_frame", None)
        e["_done_at"] = self.next_id  # its file leaves the list after REMOVE_AFTER new crowns
        if e["decision"] is None:
            e["decision"] = "auto" if e.get("status") == "ok" else ("nofile" if e.get("status") == "none" else "skipped")
            self._save()
            if e["decision"] == "auto" and e.get("file") and self.on_sure and \
                    cm.confidence(e.get("diff"), e.get("margin") or 0, e.get("length", 0) > 15) >= 90:
                try:
                    self.on_sure(e["file"])
                except Exception:
                    pass
            self.log(f"Live: crown {e['id']} taken away - " + {"auto": f"{e.get('case')} ({e.get('file')}) matched",
                     "nofile": "no matching file", "skipped": f"left unconfirmed (closest: {e.get('case') or '-'})"}[e["decision"]])
        if self.current is e:
            self.current = None

    def _learn_scale(self, e):
        """Nudge the size correction towards what fits this confirmed crown best."""
        d, c = e.get("_det"), next((c for c in self.pool_all if c.file == e.get("file")), None)
        if d is None or c is None:
            return
        best = None
        for k, (_, sh) in enumerate(c.poses):
            h = c.heights[k] if k < len(c.heights) else 3.0
            for sc in np.arange(0.88, 1.10, 0.005):
                v = float(cm.sig_rms(d.shape.sig * sc, np.array([sh.sig]))[0][0])
                if best is None or v < best[0]:
                    best = (v, sc + h * self.px_per_mm / FOCAL_PX)  # the c0 this crown asks for
        self.scale_corr = float(np.clip(0.8 * self.scale_corr + 0.2 * best[1], 0.90, 1.10))

    def _objects_without_bg(self, f):
        saved = self.bg_small
        self.bg_small = None
        try:
            return self._objects(f)
        finally:
            self.bg_small = saved

    # ---- user actions
    def confirm(self, entry_id=None, file=None, case=None, skip=False):
        """Confirm an entry (the shown one by default) as a file, as the best file of a case, or skip it."""
        with self.lock:
            e = next((x for x in self.entries if x["id"] == entry_id), None) if entry_id else (self.current or (self.entries[-1] if self.entries else None))
            if e is None:
                raise RuntimeError("No crown to confirm.")
            if skip:
                e.update(decision="skipped")
                if e in self.tracks:
                    e["decision"] = "skipped"
                self._save()
                return self._public(e)
            if case and not file:
                pool = {c.file: c for c in self._pool(keep_file=e.get("file"))}
                options = [a["file"] for a in e.get("alts", []) if a["case"] == case and a["file"] in pool]
                options += [f for f, c in pool.items() if c.case == case and f not in options]
                if not options:
                    raise RuntimeError(f"Case {case} has no unconfirmed STL file in the chosen dates.")
                file = options[0]
            c = next((c for c in self.pool_all if c.file == file), None)
            if c is None:
                raise RuntimeError(f"{file} isn't among the STL files.")
            e.update(decision="confirmed", file=c.file, case=c.case, shade=c.shade, status="ok")
            self.log(f"Live: crown {e['id']} confirmed by hand as {c.case} ({c.file})")
            self._settle()
            self._set_status()
            self._save()
            return self._public(e)

    def undo(self):
        with self.lock:
            done = [e for e in self.entries if e["decision"] in ("auto", "confirmed", "nofile", "skipped")]
            if not done:
                raise RuntimeError("Nothing to undo.")
            e = done[-1]
            e["decision"] = None if e in self.tracks else "skipped"
            if e in self.tracks:
                self._settle()
            self._save()
            return self._public(e)

    # ---- output
    def _public(self, e):
        if not e:
            return None
        out = {k: v for k, v in e.items() if k not in ("views", "contour", "centre") and not k.startswith("_")}
        out["views"] = len(e.get("views") or [])  # how many sides have been seen
        # how likely the shown case is right, in % (0 for "no file") - kept for every crown
        out["conf"] = cm.confidence(e.get("diff"), e.get("margin") or 0, (e.get("length") or 0) > 15) if e.get("case") else 0
        fd = getattr(self, "file_dates", {}).get(e.get("file") or "")
        if fd:
            out["file_date"] = str(fd)
        if e.get("earlier") or e.get("reused"):  # outside the dates, or a file already used: less sure
            out["conf"] = int(out["conf"] * 0.6)
        return out

    def state(self):
        with self.lock:
            confirmed = [e for e in self.entries if e["decision"] in ("auto", "confirmed")]
            taken = {e["file"] for e in confirmed}
            # cases with several crowns: how many files the case has, and how many of its crowns
            # have been seen (on the surface now, or matched / confirmed this session)
            per_case = {}
            for c in self.pool_all:
                per_case.setdefault(c.case, []).append(c.file)
            def counts(case):
                if not case or len(per_case.get(case, [])) < 2:
                    return None
                seen = {e["file"] for e in self.entries if e.get("case") == case and e.get("file")
                        and e["decision"] in (None, "auto", "confirmed") and (e["decision"] is not None or e in self.tracks)}
                return {"total": len(per_case[case]), "seen": len(seen), "files": per_case[case],
                        "seen_files": sorted(seen), "missing": [f for f in per_case[case] if f not in seen]}
            cur = self._public(self.current)
            if cur:
                cur["case_count"] = counts(cur.get("case"))
            recent = [self._public(e) for e in self.entries[-12:]][::-1]
            for r in recent:
                r["case_count"] = counts(r.get("case"))
            return dict(running=self.running, status=self.status, hint=self.hint, px_per_mm=round(self.px_per_mm, 2),
                        current=cur, on_surface=len(self.tracks),
                        entries=recent,
                        confirmed=len(confirmed), unconfirmed=sum(1 for e in self.entries if e["decision"] == "skipped"),
                        files_left=len([c for c in self.pool_all if c.file not in taken]), files_total=len(self.pool_all),
                        ms=round(self.timing * 1000), session_file=str(self.session_file),
                        source_done=bool(getattr(self.src, "done", False)), focus=self.get_focus(),
                        sharpness=round(self.focus_score), surface_learned=self.bg_lab is not None,
                        scale_corr=round(self.scale_corr, 3), size_crowns=len(self._size_rows), identified=self.identified, error=self.error, sid=self.sid,
                        motion_count=self.motion_count, look_motion=getattr(self, "look_motion", 0),
                        calibrated=self.calibrated, missing_cases=self._missing_cases(per_case),
                        nofile_count=sum(1 for e in self.entries if e["decision"] == "nofile"),
                        health=dict(zip(("word", "level", "detail", "advice"), self.health)),
                        health_all=[dict(zip(("word", "level", "detail", "advice"), h)) for h in getattr(self, "health_all", [self.health])],
                        eliminate=self.eliminate)

    def _missing_cases(self, per_case):
        """Cases with several crowns where some, but not all, have been seen this session."""
        out = []
        for case, files in per_case.items():
            if len(files) < 2:
                continue
            seen = {e["file"] for e in self.entries if e.get("case") == case and e.get("file") and e["decision"] in ("auto", "confirmed", None)}
            if 0 < len(seen) < len(files):
                out.append({"case": case, "seen": len(seen), "total": len(files), "missing": [f for f in files if f not in seen]})
        return out

    def _render(self, f):
        """Picture for the live view: every crown's outline in its status colour, with its case."""
        scale = min(1.0, 1280 / f.shape[1])
        img = cv2.resize(f, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        col = {"ok": (60, 200, 60), "review": (0, 165, 255), "none": (48, 59, 255)}
        with self.lock:
            tracks = list(self.tracks)
            cur = self.current
        for e in tracks:
            if e.get("contour") is None:
                continue
            c = (e["contour"] * scale).astype(np.int32)
            status = "ok" if e["decision"] == "confirmed" else e.get("status")
            k = col.get(status, (220, 220, 220))
            cv2.polylines(img, [c], True, (0, 0, 0), 7)
            cv2.polylines(img, [c], True, k, 4 if e is cur else 3)
            x, y, w, h = cv2.boundingRect(c)
            label = e.get("case") or "no file"
            org = (x, max(28, y - 12))
            cv2.putText(img, label, org, cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 7)
            cv2.putText(img, label, org, cv2.FONT_HERSHEY_SIMPLEX, 1.0, k, 2)
        for (x0, y0, x1, y1) in self.marker_boxes:
            cv2.rectangle(img, (int(x0 * scale), int(y0 * scale)), (int(x1 * scale), int(y1 * scale)), (120, 120, 120), 1)
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 78])
        if ok:
            with self.lock:
                self.view_jpg = buf.tobytes()

    def _save(self):
        """(Live sessions are recorded in the audit trail; nothing else is written.)"""
        return

    def _save_csv_unused(self):
        try:
            self.session_file.parent.mkdir(parents=True, exist_ok=True)
            with open(self.session_file, "w", newline="") as fh:
                w = csv.writer(fh)
                w.writerow(["time", "crown", "result", "case", "file", "outline difference", "lead", "second look"])
                for e in self.entries:
                    w.writerow([e["t"], e["id"], {"auto": "matched automatically", "confirmed": "confirmed by hand",
                                                  "nofile": "no file", "skipped": "skipped", "cleared": "cleared"}.get(e["decision"], "on camera"),
                                e.get("case", ""), e.get("file", ""), e.get("diff", ""), e.get("margin", ""),
                                "yes" if e.get("flipped") else ""])
        except OSError:
            pass
