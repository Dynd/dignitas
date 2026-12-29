#!/usr/bin/env python3
"""
crown_matcher.py - match sintered zirconia restorations in one overhead photo
to the STL files they were milled from, and therefore to their case numbers.

Pipeline
  1. Load the candidate STLs for one sintering batch; parse shade + 7-digit case
     number from each filename ("B1 1927412.stl", "OM1 2 1927722.stl").
  2. For every STL, find the poses it can physically rest in on a flat surface
     (convex hull + centre of mass) and render the top-down silhouette of each
     pose in millimetres. Sintered parts match the STL at 1:1 because the CAM
     enlargement factor cancels the sintering shrinkage.
  3. Rectify the photo to a metric top-down view using 4 ArUco markers on the mat.
  4. Segment every restoration and measure its outline (mm) and colour (CIELAB).
  5. Score every (restoration, STL) pair on silhouette overlap (IoU, rotations
     only - never mirrored, so left/right counterparts stay distinct) plus shade
     colour, then solve one global one-to-one assignment (Hungarian algorithm).
  6. Write an annotated image + CSV; low-confidence matches are flagged REVIEW.

Requires: numpy, scipy, opencv-python >= 4.7
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import struct
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
from scipy.optimize import linear_sum_assignment
from scipy.spatial import ConvexHull

PPM = 10.0  # working resolution, pixels per millimetre

# ---------------------------------------------------------------- filenames
CASE_RE = re.compile(r"(?<!\d)(\d{7})(?!\d)")


SHADE_RE = re.compile(r"(?:^|[A-Z])(?:[A-D][1-4](?:[,.]5)?|OM[1-3]|BL[1-4]|[0-5]M[1-3](?:[,.]5)?|[0-5][LR][1-3](?:[,.]5)?)$|^(?:[A-D][1-4](?:[,.]5)?|OM[1-3]|BL[1-4]|[0-5]M[1-3])$")


def parse_filename(name: str):
    """Lab file names: the shade is everything before the first space, the case number is the
    7-digit number, and a small number between them (if any) tells units of one case apart.
    'OM1 2 1927722.stl' -> ('OM1', '1927722', 2). Returns None when there is no case number."""
    stem = re.sub(r"\s+", " ", Path(name).stem.strip())
    m = CASE_RE.search(stem)
    if not m:
        return None
    before = stem[:m.start()].split()
    # the shade: the first word that looks like one (A1-D4, OM1, BL2, 2M2 ..., also with a prefix
    # such as "ZA2"); other labs put words like "ML" or "RUSH" before or after it
    shade = next((t.upper() for t in before if SHADE_RE.search(t.upper())), before[0].upper() if before else "")
    # the unit: a small number between the shade and the case number, plain or in brackets: "2", "(2)"
    nums = [t.strip("()") for t in before[1:] if t.strip("()").isdigit() and len(t.strip("()")) <= 2]
    unit = int(nums[-1]) if nums else 1
    return shade, m.group(1), unit


# ---------------------------------------------------------------- STL + geometry
def load_stl(path) -> np.ndarray:
    """Return triangles as (N, 3, 3) float64. Handles binary and ASCII STL."""
    data = Path(path).read_bytes()
    if len(data) >= 84:
        n = struct.unpack("<I", data[80:84])[0]
        if len(data) == 84 + 50 * n:  # binary STL size is exact
            rec = np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
            return np.frombuffer(data, rec, count=n, offset=84)["v"].astype(np.float64)
    vals = re.findall(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)", data)
    return np.array([[float(x) for x in v] for v in vals]).reshape(-1, 3, 3)


def mass_center(tris):
    v0, v1, v2 = tris[:, 0], tris[:, 1], tris[:, 2]
    vol = np.einsum("ij,ij->i", v0, np.cross(v1, v2)) / 6.0
    return ((v0 + v1 + v2) / 4.0 * vol[:, None]).sum(0) / vol.sum()


def _solid_angle(a, b, c):
    """Solid angle of triangle(s) seen from the origin (Van Oosterom & Strackee)."""
    la, lb, lc = (np.linalg.norm(x, axis=-1) for x in (a, b, c))
    num = np.abs(np.einsum("...i,...i", a, np.cross(b, c)))
    den = (la * lb * lc + np.einsum("...i,...i", a, b) * lc
           + np.einsum("...i,...i", a, c) * lb + np.einsum("...i,...i", b, c) * la)
    return 2.0 * np.arctan2(num, den)


def rot_a_to_b(a, b):
    a, b = a / np.linalg.norm(a), b / np.linalg.norm(b)
    v, c = np.cross(a, b), float(a @ b)
    if np.linalg.norm(v) < 1e-9:
        return np.eye(3) if c > 0 else np.diag([1.0, -1.0, -1.0])
    vx = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + vx + vx @ vx / (1.0 + c)


def stable_poses(tris, min_prob=0.005, max_poses=14):
    """Rotations (3x3) that put the part on a stable resting facet of its convex hull, with a
    rough probability (solid angle of the facet seen from the centre of mass). Vectorised."""
    pts = np.unique(tris.reshape(-1, 3).round(3), axis=0)
    hull = ConvexHull(pts)
    com = mass_center(tris)
    eq = hull.equations
    t = pts[hull.simplices]                       # (F, 3, 3) hull triangles
    n, d = eq[:, :3], eq[:, 3]
    p = com[None, :] - (n @ com + d)[:, None] * n  # centre of mass dropped onto each facet plane
    v0, v1, v2 = t[:, 1] - t[:, 0], t[:, 2] - t[:, 0], p - t[:, 0]
    d00, d01, d11 = (v0 * v0).sum(1), (v0 * v1).sum(1), (v1 * v1).sum(1)
    d20, d21 = (v2 * v0).sum(1), (v2 * v1).sum(1)
    den = d00 * d11 - d01 * d01
    ok = den > 1e-12
    bv = np.where(ok, (d11 * d20 - d01 * d21) / np.where(ok, den, 1), -1)
    bw = np.where(ok, (d00 * d21 - d01 * d20) / np.where(ok, den, 1), -1)
    inside = ok & (bv >= -1e-6) & (bw >= -1e-6) & (bv + bw <= 1 + 1e-6)
    omega = _solid_angle(t[:, 0] - com, t[:, 1] - com, t[:, 2] - com)
    # a resting facet may be split into several coplanar triangles: pool them by plane
    key = np.round(np.c_[n * 400, d * 20]).astype(np.int64)
    _, grp = np.unique(key, axis=0, return_inverse=True)
    grp = grp.ravel()
    stable_groups = np.unique(grp[inside])
    poses = []
    for g in stable_groups:
        members = grp == g
        prob = float(omega[members].sum() / (4 * np.pi))
        nn = n[members][np.argmax(omega[members])]
        poses.append((prob, nn))
    poses.sort(key=lambda x: -x[0])
    merged = []  # facets a couple of degrees apart give the same outline
    for prob, nn in poses:
        for k, (q, mm) in enumerate(merged):
            if nn @ mm > 0.9994:
                merged[k] = (q + prob, mm)
                break
        else:
            merged.append((prob, nn))
    total = sum(q for q, _ in merged) or 1.0
    out = [(q / total, rot_a_to_b(nn, np.array([0.0, 0.0, -1.0]))) for q, nn in merged]
    out.sort(key=lambda x: -x[0])
    keep = [x for x in out if x[0] >= min_prob][:max_poses]
    return keep or out[:1]


STL_PPM = 20.0  # STL outlines are drawn at 0.05 mm (photos are measured at PPM, 0.1 mm)


def render_silhouette(tris_rot, ppm=STL_PPM, pad=3):
    """Top-down silhouette of a posed mesh. Camera looks down -z, so image rows
    run toward -y; this keeps handedness (no accidental mirror image)."""
    n = np.cross(tris_rot[:, 1] - tris_rot[:, 0], tris_rot[:, 2] - tris_rot[:, 0])
    t = tris_rot[n[:, 2] > 0][:, :, :2].copy()  # camera-facing triangles cover the silhouette
    t[:, :, 1] *= -1
    mn = t.reshape(-1, 2).min(0)
    px = np.round((t - mn) * ppm + pad).astype(np.int32)
    w, h = px.reshape(-1, 2).max(0) + pad + 1
    mask = np.zeros((h, w), np.uint8)
    for tri in px:
        cv2.fillConvexPoly(mask, tri, 255)
    return mask


# ---------------------------------------------------------------- shape descriptor
NA = 360          # outline signature: outer radius in 360 directions
# Resolution of the outline comparison: 0.05 mm pixels, or 0.1 mm with the "Speed" option
# (set_fast_matching). Live and training mode also measure crowns at this resolution; photo mode
# measures at 0.1 mm (that's the detail a phone photo of the whole board holds).
MPPM = float(os.environ.get("CM_MPPM", 20.0))


def set_fast_matching(on):
    """Speed: compare outlines at 0.1 mm instead of 0.05 mm (a little less accurate)."""
    global MPPM
    MPPM = 10.0 if on else 20.0


@dataclass
class Shape:
    mask: np.ndarray   # binary outline at MPPM, tight crop
    cx: float          # centroid in mask pixels
    cy: float
    area: float        # mm^2
    length: float      # mm, along the principal axis
    width: float       # mm
    sig: np.ndarray    # (NA,) outer radius in mm from the centroid, by direction
    res: float = 20.0  # mask pixels per mm (0.05 mm: live / training; 0.1 mm: photo mode, Speed)


def _signature(contour, cx, cy, ppm):
    c = contour.reshape(-1, 2).astype(np.float64)
    dx, dy = c[:, 0] - cx, c[:, 1] - cy
    ang = (np.degrees(np.arctan2(dy, dx)) % 360).astype(int) % NA
    sig = np.zeros(NA)
    np.maximum.at(sig, ang, np.hypot(dx, dy) / ppm)
    empty = sig == 0
    if empty.any() and (~empty).any():
        idx = np.arange(NA)
        sig[empty] = np.interp(idx[empty], idx[~empty], sig[~empty], period=NA)
    return sig


PHOTO_RES = 10.0  # photo mode compares at 0.1 mm: a phone photo of a whole board holds no finer detail


def _to_photo_res(mask):
    """An STL outline drawn at 0.05 mm, brought to photo mode's 0.1 mm the way drawing it at 0.1 mm
    would: a pixel counts when any part of it is covered (as the triangle filling does)."""
    k = int(round(STL_PPM / PHOTO_RES))
    if k <= 1:
        return mask
    h, w = mask.shape[:2]
    m = mask[:h - h % k, :w - w % k] > 0
    return (m.reshape(h // k, k, w // k, k).max(axis=(1, 3)) * 255).astype(np.uint8)


def photo_side(gray, mask):
    """How much darker the middle of the crown is than its rim, in the picture (-1..1). Looking
    into the cavity gives a darker middle; the biting surface is bright all over. A hint only."""
    if gray is None or mask is None:
        return 0.0
    m = (mask > 0).astype(np.uint8)
    if gray.shape[:2] != m.shape[:2] or m.sum() < 100:
        return 0.0
    dt = cv2.distanceTransform(m, cv2.DIST_L2, 3)
    if dt.max() < 4:
        return 0.0
    inner, rim = dt > 0.55 * dt.max(), (dt > 0) & (dt < 0.3 * dt.max())
    gi, gr = float(np.median(gray[inner])), float(np.median(gray[rim]))
    return float(np.clip((gr - gi) / max(gr, 1.0), -1.0, 1.0))


def make_shape(mask, ppm=PPM, res=None) -> Shape:
    m = (mask > 0).astype(np.uint8)
    cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not cnts or m.sum() < 4:
        raise ValueError("empty outline")
    cont = max(cnts, key=cv2.contourArea)
    mom = cv2.moments(m, binaryImage=True)
    cx, cy = mom["m10"] / mom["m00"], mom["m01"] / mom["m00"]
    mu20, mu02, mu11 = mom["mu20"], mom["mu02"], mom["mu11"]
    ang = 0.5 * np.arctan2(2 * mu11, mu20 - mu02)
    pts = cont.reshape(-1, 2) - [cx, cy]
    u = pts @ np.array([np.cos(ang), np.sin(ang)])
    v = pts @ np.array([-np.sin(ang), np.cos(ang)])
    res = float(res or MPPM)
    small = cv2.resize(m * 255, None, fx=res / ppm, fy=res / ppm, interpolation=cv2.INTER_AREA) > 127
    return Shape(small.astype(np.uint8), cx * res / ppm, cy * res / ppm, mom["m00"] / ppm**2,
                 float(u.max() - u.min() + 1) / ppm, float(v.max() - v.min() + 1) / ppm,
                 _signature(cont, cx, cy, ppm), res)


def sig_rms(a, B):
    """Outline signature a (NA,) against many signatures B (K, NA): RMS radial difference (mm)
    at the best rotation, and that rotation (degrees). Rotation only - never mirrored, so a
    #19 and a #30 stay distinct."""
    fa = np.fft.rfft(a)
    corr = np.fft.irfft(np.fft.rfft(B, axis=1) * np.conj(fa)[None, :], n=NA, axis=1)
    ss = (a ** 2).sum() + (B ** 2).sum(1)[:, None] - 2 * corr
    k = np.argmin(ss, axis=1)
    return np.sqrt(np.maximum(ss[np.arange(len(B)), k], 0) / NA), k


def align(a: Shape, b: Shape, angle):
    """Lay outline b (rotated by `angle` from sig_rms, refined a few degrees and a pixel either
    way) onto outline a. Rotation only, never mirrored. Returns (overlap IoU, mean boundary
    distance in mm at that alignment)."""
    side = int(max(np.hypot(*a.mask.shape), np.hypot(*b.mask.shape))) + 6
    c = side / 2
    Ma = np.float32([[1, 0, c - a.cx], [0, 1, c - a.cy]])
    A = cv2.warpAffine(a.mask, Ma, (side, side), flags=cv2.INTER_NEAREST)
    Ab = A > 0
    asum = np.count_nonzero(Ab)
    best = (0.0, None)
    for d_ang in (0.0, -2.0, 2.0, -4.0, 4.0):
        M = cv2.getRotationMatrix2D((b.cx, b.cy), float(angle) + d_ang, 1.0)
        M[:, 2] += (c - b.cx, c - b.cy)
        B = cv2.warpAffine(b.mask, M, (side, side), flags=cv2.INTER_NEAREST)
        Bb = B > 0
        bsum = np.count_nonzero(Bb)
        for dx, dy in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)):
            Bs = np.roll(Bb, (dy, dx), axis=(0, 1)) if (dx or dy) else Bb
            inter = np.count_nonzero(Ab & Bs)
            iou = inter / (asum + bsum - inter)
            if iou > best[0]:
                best = (iou, Bs)
    iou, Bs = best
    if Bs is None:
        return 0.0, 99.0
    ea = Ab ^ cv2.erode(A, np.ones((3, 3), np.uint8)).astype(bool)
    eb = Bs ^ cv2.erode(Bs.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
    if not ea.any() or not eb.any():
        return iou, 99.0
    da = cv2.distanceTransform((~ea).astype(np.uint8), cv2.DIST_L2, 3)
    db = cv2.distanceTransform((~eb).astype(np.uint8), cv2.DIST_L2, 3)
    return iou, float(0.5 * (da[eb].mean() + db[ea].mean()) / a.res)


# ---------------------------------------------------------------- candidate library
@dataclass
class Candidate:
    file: str
    shade: str
    case: str
    unit: int
    nest_id: str = ""
    part_id: str = ""
    poses: list = field(default_factory=list)  # list of (prob, Shape)
    masks: list = field(default_factory=list)  # raw outlines at PPM, one per pose
    heights: list = field(default_factory=list)  # outline height above the surface (mm), one per pose


def _cache_key(path):
    st = Path(path).stat()
    return hashlib.sha1(f"{Path(path).name.lower()}|{st.st_size}|{int(st.st_mtime)}|v8".encode()).hexdigest()[:16]


def _cached(path, cache_dir):
    try:
        return (Path(cache_dir) / f"{_cache_key(path)}.npz").exists()
    except OSError:
        return False


def outline_height(tris_rot):
    """How high above the surface the outline of a resting crown is (mm): the outline seen from
    above is made by the widest part of the crown, in every direction. A camera close above sees
    a higher outline a little larger (it's nearer the lens)."""
    v = tris_rot.reshape(-1, 3)
    z0 = v[:, 2].min()
    c = v[:, :2].mean(0)
    ang = np.arctan2(v[:, 1] - c[1], v[:, 0] - c[0])
    r = np.hypot(v[:, 0] - c[0], v[:, 1] - c[1])
    bins = ((ang + np.pi) / (2 * np.pi) * 90).astype(int) % 90
    order = np.lexsort((r, bins))  # within each direction, the farthest point comes last
    last = np.r_[np.flatnonzero(np.diff(bins[order])), len(order) - 1]
    return float(np.median(v[order[last], 2] - z0))


def _silhouettes(path, cache_dir):
    """Outlines (and outline heights) of every resting pose, cached by file name, size and date.
    A moved file keeps all three, so moving it between folders doesn't cost a re-read."""
    key = _cache_key(path)
    cpath = cache_dir / f"{key}.npz"
    if cpath.exists():
        z = np.load(cpath, allow_pickle=True)
        heights = list(z["heights"]) if "heights" in z else [3.0] * len(z["probs"])
        relief = list(z["relief"]) if "relief" in z else [0.0] * len(z["probs"])
        return list(z["masks"]), list(z["probs"]), heights, list(z["masks10"]), relief
    tris = load_stl(path)
    poses = stable_poses(tris)
    masks = [render_silhouette(tris @ R.T) for _, R in poses]                    # 0.05 mm
    masks10 = [render_silhouette(tris @ R.T, ppm=PHOTO_RES) for _, R in poses]  # 0.1 mm (photo mode, Speed)
    heights = [outline_height(tris @ R.T) for _, R in poses]
    relief = [_top_relief(tris @ R.T) for _, R in poses]  # < 0: cavity up, > 0: biting surface up
    probs = [pr for pr, _ in poses]
    arr, arr10 = np.empty(len(masks), dtype=object), np.empty(len(masks10), dtype=object)
    arr[:], arr10[:] = masks, masks10
    np.savez_compressed(cpath, masks=arr, masks10=arr10, probs=np.array(probs), heights=np.array(heights), relief=np.array(relief))
    return masks, probs, heights, masks10, relief


SKIP_HOLIDAYS = True  # Advanced: "Skip holidays" (set from the settings)


def _nth_weekday(year, month, weekday, n):
    """The n-th given weekday of a month (n = -1: the last one)."""
    import datetime as _dt
    if n > 0:
        d = _dt.date(year, month, 1)
        d += _dt.timedelta(days=(weekday - d.weekday()) % 7)
        return d + _dt.timedelta(weeks=n - 1)
    d = _dt.date(year, month + 1, 1) - _dt.timedelta(days=1) if month < 12 else _dt.date(year, 12, 31)
    return d - _dt.timedelta(days=(d.weekday() - weekday) % 7)


def lab_holidays(year):
    """The days a US dental lab is normally closed: New Year's Day, Memorial Day, Independence
    Day, Labor Day, Thanksgiving and the day after, Christmas Day (a holiday on a Saturday is
    observed on the Friday before, on a Sunday on the Monday after)."""
    import datetime as _dt

    def observed(d):
        return d - _dt.timedelta(days=1) if d.weekday() == 5 else (d + _dt.timedelta(days=1) if d.weekday() == 6 else d)
    thanks = _nth_weekday(year, 11, 3, 4)
    return {observed(_dt.date(year, 1, 1)), _nth_weekday(year, 5, 0, -1), observed(_dt.date(year, 7, 4)),
            _nth_weekday(year, 9, 0, 1), thanks, thanks + _dt.timedelta(days=1), observed(_dt.date(year, 12, 25))}


def is_workday(d):
    return d.weekday() < 5 and not (SKIP_HOLIDAYS and d in lab_holidays(d.year))


def previous_workday(day):
    import datetime as _dt
    d = day - _dt.timedelta(days=1)
    while not is_workday(d):  # weekends, and lab holidays unless switched off
        d -= _dt.timedelta(days=1)
    return d


def smart_range(today=None, ages=(1, 2)):
    """The Smart dates: the workdays `ages` back from today (1 = yesterday's workday). By default
    yesterday's workday and the one before; the program learns the ages from the crowns it sees."""
    import datetime as _dt
    today = today or _dt.date.today()
    days, d = {}, today
    for k in range(1, max(ages) + 1):
        d = previous_workday(d)
        days[k] = d
    return days[max(ages)], days[min(ages)]


def latest_workday(day):
    import datetime as _dt
    while day.weekday() >= 5:
        day -= _dt.timedelta(days=1)
    return day


SMART_AGES = (1, 2)  # learned per station (crown_matcher_app sets it from the settings)


def default_range(today=None):
    """The Smart dates (see smart_range): by default yesterday's workday and the one before."""
    return smart_range(today, SMART_AGES)


def day_window(day, day_to=None):
    """Files to read. With one day: that workday and the workday before it (Monday reaches back
    to Friday, plus anything saved over the weekend). With two: from the first day to the end
    of the second. Returns (start, end) datetimes."""
    import datetime as _dt
    if day_to is None:
        return (_dt.datetime.combine(previous_workday(day), _dt.time.min),
                _dt.datetime.combine(day + _dt.timedelta(days=1), _dt.time.min))
    a, b = min(day, day_to), max(day, day_to)
    return _dt.datetime.combine(a, _dt.time.min), _dt.datetime.combine(b + _dt.timedelta(days=1), _dt.time.min)


class Cancelled(Exception):
    """A newer request replaced this one (e.g. the dates were changed)."""


def folder_date(name, near=None):
    """A date in a folder's name ("2026-12-21", "20261221", "12-21-2026", "21.12.2026", "2026_12_21",
    or just "12.28" / "12-28" with no year - then the year closest to `near` is taken), or None.
    Case numbers (7 digits) are never taken for dates."""
    import datetime as _dt
    m = re.fullmatch(r"\W*([01]?\d)[._-]([0-3]?\d)\W*", name.strip())  # month.day, no year
    if m:
        ref = near or _dt.date.today()
        best = None
        for y in (ref.year - 1, ref.year, ref.year + 1):
            try:
                d = _dt.date(y, int(m.group(1)), int(m.group(2)))
            except ValueError:
                continue
            if best is None or abs((d - ref).days) < abs((best - ref).days):
                best = d
        return best
    pats = [(r"(?<!\d)(20\d\d)[-_. ]?([01]\d)[-_. ]?([0-3]\d)(?!\d)", (1, 2, 3)),   # year month day
            (r"(?<!\d)([0-3]?\d)\.([01]?\d)\.(20\d\d)(?!\d)", (3, 2, 1)),            # day.month.year
            (r"(?<!\d)([01]?\d)[-_/]([0-3]?\d)[-_/](20\d\d)(?!\d)", (3, 1, 2))]        # month-day-year
    for pat, (yi, mi, di) in pats:
        m = re.search(pat, name)
        if m:
            try:
                return _dt.date(int(m.group(yi)), int(m.group(mi)), int(m.group(di)))
            except ValueError:
                continue
    return None


def list_stl_files(folder, day, progress=None, day_to=None, cancelled=lambda: False):
    """STL files saved within day_window(day) (by file date), found without opening any file.
    Subfolders are searched, but a subfolder that hasn't changed since before the window can't
    have received those files, so it isn't entered - this keeps a folder with thousands of
    older STLs fast."""
    a, b = day_window(day, day_to)
    start, end = a.timestamp(), b.timestamp()
    lo_d, hi_d = a.date() - __import__("datetime").timedelta(days=2), b.date() + __import__("datetime").timedelta(days=2)
    found, stack, seen = [], [str(folder)], 0
    while stack:
        d = stack.pop()
        try:
            it = os.scandir(d)
        except OSError:
            continue
        with it:
            for e in it:
                seen += 1
                if seen % 2000 == 0:
                    if cancelled():
                        raise Cancelled()
                    if progress:
                        progress(seen, len(found))
                try:
                    if e.is_dir(follow_symlinks=False):
                        if e.name.startswith((".", "$")):
                            continue
                        named = folder_date(e.name, hi_d)
                        if named is not None:  # a day folder (other labs keep one per day): go by its name
                            if lo_d <= named <= hi_d:
                                stack.append(e.path)
                        elif e.stat(follow_symlinks=False).st_mtime >= start:
                            stack.append(e.path)
                    elif e.name.lower().endswith(".stl"):
                        if start <= e.stat(follow_symlinks=False).st_mtime < end:
                            found.append(Path(e.path))
                except OSError:
                    continue
    if progress:
        progress(seen, len(found))
    return sorted(found)


def _silhouette_job(args):
    path, cache_dir = args
    try:
        return _silhouettes(path, Path(cache_dir)), None
    except Exception as e:  # a broken or unreadable STL must not stop the batch
        return None, f"{Path(path).name}: {e}"


MASKS10 = {}  # file name -> its outlines drawn at 0.1 mm (photo mode and the Speed option)
POSE_RELIEF = {}  # file name -> per resting position: < 0 cavity up, > 0 biting surface up


def open_masks(lib, open_mm=0.0, fine=None):
    """Shape descriptors for every candidate pose, opened like the photo outlines were. fine:
    the 0.05 mm outlines (live and training mode); otherwise the 0.1 mm ones (photo mode, and
    live with Speed) - both are drawn when a file is prepared, so switching needs no re-scan."""
    fine = MPPM >= 20 if fine is None else fine
    ppm, res = (STL_PPM, 20.0) if fine else (PHOTO_RES, PHOTO_RES)
    r = int(round(open_mm * ppm))
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1)) if r > 0 else None
    for c in lib:
        shapes = []
        masks = c.masks if fine else (MASKS10.get(c.file) or [_to_photo_res(m) for m in c.masks])
        for (pr, _), m in zip(c.poses, masks):
            mm = m
            if k is not None:
                mm = cv2.morphologyEx(cv2.copyMakeBorder(m, r, r, r, r, cv2.BORDER_CONSTANT, value=0), cv2.MORPH_OPEN, k)
            shapes.append((pr, make_shape(mm, ppm, res)))
        c.poses = shapes
    return lib


_POOL = {"ex": None, "n": 0}


def _pool(workers):
    """One set of helper processes for the program's whole life. Starting them is slow (each is
    a copy of the program), and starting and stopping them for every change of dates is what
    could leave a preparation hanging on its last file."""
    from concurrent.futures import ProcessPoolExecutor
    if _POOL["ex"] is None or _POOL["n"] != workers:
        _POOL["ex"], _POOL["n"] = ProcessPoolExecutor(max_workers=workers), workers
    return _POOL["ex"]


def _drop_pool():
    ex, _POOL["ex"] = _POOL["ex"], None
    if ex is not None:
        ex.shutdown(wait=False, cancel_futures=True)


def todo_left(results):
    return [k for k, r in enumerate(results) if r is None]


def _prepare_parallel(jobs, todo, results, workers, cancelled, tick, stall=60.0):
    """Prepare files on several cores. If nothing finishes for `stall` seconds, the files still
    out are given up on (named in the log) instead of waiting for ever."""
    from concurrent.futures import wait, FIRST_COMPLETED
    from concurrent.futures.process import BrokenProcessPool
    ex = _pool(min(workers, max(2, len(todo))))
    try:
        futs = {ex.submit(_silhouette_job, jobs[k]): k for k in todo}
    except BrokenProcessPool:
        _drop_pool()
        ex = _pool(min(workers, max(2, len(todo))))
        futs = {ex.submit(_silhouette_job, jobs[k]): k for k in todo}
    pending = set(futs)
    last = time.time()
    while pending:
        if cancelled():  # the helpers finish what they hold (it's cached); we just stop waiting
            raise Cancelled()
        done, pending = wait(pending, timeout=1.0, return_when=FIRST_COMPLETED)
        if done:
            last = time.time()
        for f in done:
            k = futs[f]
            try:
                results[k] = f.result()
            except BrokenProcessPool:
                _drop_pool()
                return [futs[g] for g in pending | {f} if results[futs[g]] is None]  # finish these one by one
            except Exception as e:
                results[k] = (None, f"{Path(jobs[k][0]).name}: {e}")
            if tick:
                tick()
        if pending and time.time() - last > stall:
            for f in pending:
                k = futs[f]
                results[k] = (None, f"{Path(jobs[k][0]).name}: still not read after {int(stall)} s, skipped")
            _drop_pool()  # those helpers are stuck; start fresh next time
            return []
    return []


def _job_with_timeout(job, timeout):
    """One file in this process, but never waiting for ever on a file that can't be read."""
    box = {}
    th = threading.Thread(target=lambda: box.setdefault("r", _silhouette_job(job)), daemon=True)
    th.start()
    th.join(timeout)
    return box.get("r") or (None, f"{Path(job[0]).name}: not read within {int(timeout)} s, skipped")


def build_library(stl_dir, cache_dir=None, recursive=False, progress=None, files=None, workers=None, cancelled=lambda: False):
    """Candidates for one oven run: `files` if given (the day window), else a batch.json in
    stl_dir (one candidate per part listed in the nesting reports, shade taken from the puck,
    STL paths may be absolute), else every *.stl in stl_dir."""
    stl_dir = Path(stl_dir)
    cache_dir = Path(cache_dir or stl_dir / ".silhouette_cache")
    cache_dir.mkdir(parents=True, exist_ok=True)
    manifest = stl_dir / "batch.json"
    if files is not None:
        entries, skipped = [], 0
        for p in files:
            meta = parse_filename(p.name)
            if meta is None:
                skipped += 1  # scans, models, jaws ... - not crowns
                continue
            entries.append((p, p.name, *meta, "", ""))
        if skipped:
            print(f"  ({skipped} STL files without a 7-digit case number in the name left out)")
    elif manifest.exists():
        entries = []
        for r in json.loads(manifest.read_text()):
            if not r.get("stl") or not r.get("case"):
                print(f"  ! {r.get('part_id')} {r.get('filename')}: no usable STL/case number - not a candidate")
                continue
            entries.append((stl_dir / r["stl"], r["filename"], r.get("shade_puck") or r.get("shade_file") or "",
                            r["case"], int(r.get("unit") or 1), r.get("nest_id", ""), r.get("part_id", "")))
    else:
        entries = []
        files = stl_dir.rglob("*") if recursive else stl_dir.glob("*")
        for p in sorted(f for f in files if f.suffix.lower() == ".stl" and f.is_file()):
            meta = parse_filename(p.name)
            if meta is None:
                print(f"  ! skipping {p.name}: filename does not contain shade + 7-digit case")
                continue
            entries.append((p, p.name, *meta, "", ""))
    # outlines: cached ones are instant; new files are prepared on all CPU cores at once
    jobs = [(str(e[0]), str(cache_dir)) for e in entries]
    results = [None] * len(jobs)
    workers = workers if workers is not None else max(1, min(8, (os.cpu_count() or 2) - 1))
    done = 0
    todo = []
    for k, (path, _) in enumerate(jobs):
        if k % 50 == 0 and cancelled():
            raise Cancelled()
        if _cached(path, cache_dir):
            results[k] = _silhouette_job(jobs[k])
            done += 1
        else:
            todo.append(k)
    if progress:
        progress(done, len(jobs))
    if todo and workers > 1 and len(todo) > 2:
        try:
            todo = _prepare_parallel(jobs, todo, results, workers, cancelled,
                                     lambda: progress(len(jobs) - len(todo_left(results)), len(jobs)) if progress else None)
        except Cancelled:
            raise
        except Exception as e:  # no process pool available: carry on one by one
            print(f"  (parallel preparation unavailable: {e})")
            todo = [k for k in todo if results[k] is None]
    for k in todo:
        if cancelled():
            raise Cancelled()
        results[k] = _job_with_timeout(jobs[k], 90.0)
        if progress:
            progress(len(jobs) - len(todo_left(results)), len(jobs))
    lib = []
    for (path, fname, shade, case, unit, nest_id, part_id), (res, err) in zip(entries, results):
        if res is None:
            print(f"  ! could not read {err}")
            continue
        masks, probs, heights, masks10, relief = res
        MASKS10[fname] = list(masks10)
        POSE_RELIEF[fname] = [float(r) for r in relief]
        c = Candidate(fname, shade.upper(), case, unit, nest_id, part_id)
        c.masks = list(masks)
        c.heights = list(heights)
        c.poses = [(pr, None) for pr in probs]
        lib.append(c)
    return open_masks(lib, 0.0)


# ---------------------------------------------------------------- photo side
ARUCO_DICT = cv2.aruco.DICT_4X4_50


def mat_marker_corners_mm(mat_w, mat_h, marker, margin):
    """Expected TL,TR,BR,BL corners (mm) of markers 0..3 at the mat's corners."""
    origins = {0: (margin, margin), 1: (mat_w - margin - marker, margin),
               2: (mat_w - margin - marker, mat_h - margin - marker), 3: (margin, mat_h - margin - marker)}
    return {i: np.array([[x, y], [x + marker, y], [x + marker, y + marker], [x, y + marker]], np.float32)
            for i, (x, y) in origins.items()}


def detect_markers(img):
    """Markers 0-3. Large phone photos are also searched at reduced size (glare and very large
    markers can defeat the detector at full size); corners are then refined at full size."""
    det = cv2.aruco.ArucoDetector(cv2.aruco.getPredefinedDictionary(ARUCO_DICT), cv2.aruco.DetectorParameters())
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    found = {}
    for f in (1.0, 0.5, 0.35, 0.25):
        if f < 1.0 and max(gray.shape) * f < 900:
            break
        g = gray if f == 1.0 else cv2.resize(gray, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
        corners, ids, _ = det.detectMarkers(g)
        if ids is not None:
            for c, i in zip(corners, ids.ravel()):
                if 0 <= int(i) <= 3 and int(i) not in found:
                    found[int(i)] = c.reshape(4, 2).astype(np.float64) / f
        if len(found) == 4:
            break
    term = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.01)
    for i, c in found.items():
        side = np.linalg.norm(c[1] - c[0])
        w = int(max(3, min(15, side / 12)))
        pts = c.astype(np.float32).reshape(-1, 1, 2)
        try:
            cv2.cornerSubPix(gray, pts, (w, w), (-1, -1), term)
            if np.abs(pts.reshape(4, 2) - c).max() < side * 0.1:
                found[i] = pts.reshape(4, 2).astype(np.float64)
        except cv2.error:
            pass
    return found


def fit_board(obs, marker=30.0):
    """Where each marker sits on the board, worked out from the markers' known size alone, plus
    the homography board-mm -> image. Markers are expected roughly at the corners of a
    rectangle and roughly square to each other; small placement errors are fitted, not assumed
    away. Returns ({id: 4x2 corners in mm}, H, rms px)."""
    from scipy.optimize import least_squares
    ids = sorted(obs)
    ref = ids[0]
    sq = np.array([[0, 0], [marker, 0], [marker, marker], [0, marker]], np.float64)
    H0, _ = cv2.findHomography(sq, obs[ref])
    def back(pts, H):
        q = np.c_[pts, np.ones(len(pts))] @ np.linalg.inv(H).T
        return q[:, :2] / q[:, 2:]
    init = []
    for i in ids[1:]:
        b = back(obs[i], H0)
        v = b[1] - b[0]
        init += [b[0][0], b[0][1], float(np.arctan2(v[1], v[0]))]
    x0 = np.r_[(H0 / H0[2, 2]).ravel()[:8], init]
    def layout(x):
        out = {ref: sq}
        for k, i in enumerate(ids[1:]):
            px, py, a = x[8 + 3 * k: 11 + 3 * k]
            R = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
            out[i] = sq @ R.T + [px, py]
        return out
    def resid(x):
        H = np.r_[x[:8], 1.0].reshape(3, 3)
        res = []
        for i, c in layout(x).items():
            q = np.c_[c, np.ones(4)] @ H.T
            res.append((q[:, :2] / q[:, 2:] - obs[i]).ravel())
        # weak priors: markers square to each other (3 deg) and on a rectangle (5 mm)
        lay = layout(x)
        res.append(np.array(x[10::3]) / np.radians(3.0))
        tl = {i: c[0] for i, c in lay.items()}
        if {0, 1}.issubset(tl):
            res.append([(tl[1][1] - tl[0][1]) / 5.0])
        if {0, 3}.issubset(tl):
            res.append([(tl[3][0] - tl[0][0]) / 5.0])
        if {1, 2}.issubset(tl):
            res.append([(tl[2][0] - tl[1][0]) / 5.0])
        if {3, 2}.issubset(tl):
            res.append([(tl[2][1] - tl[3][1]) / 5.0])
        return np.concatenate([np.ravel(r) for r in res])
    sol = least_squares(resid, x0, method="lm", x_scale="jac")
    H = np.r_[sol.x[:8], 1.0].reshape(3, 3)
    lay = layout(sol.x)
    img_res = []
    for i, c in lay.items():
        q = np.c_[c, np.ones(4)] @ H.T
        img_res.append(q[:, :2] / q[:, 2:] - obs[i])
    return lay, H, float(np.sqrt(np.mean(np.concatenate(img_res) ** 2)))


def rectify(img, mat_w=None, mat_h=None, marker=30.0, margin=12.0, ppm=PPM):
    """Top-down metric view of the board. With mat_w/mat_h the marker positions come from the
    entered board size; without them (the default) they are worked out from the markers' own
    30 mm size. Returns (image, keepout mask, board mask, info)."""
    obs = detect_markers(img)
    if len(obs) < 2:
        raise RuntimeError(f"Found {len(obs)} of the 4 corner markers")
    if mat_w and mat_h:
        lay = {i: c for i, c in mat_marker_corners_mm(mat_w, mat_h, marker, margin).items() if i in obs}
        H, _ = cv2.findHomography(np.concatenate([lay[i] for i in sorted(lay)]),
                                  np.concatenate([obs[i] for i in sorted(lay)]), cv2.RANSAC, 1.5 * ppm / 4)
        rms = 0.0
    else:
        if len(obs) < 3:
            raise RuntimeError("Found only 2 of the 4 corner markers; at least 3 are needed to measure the board")
        lay, H, rms = fit_board(obs, marker)
    allc = np.concatenate(list(lay.values()))
    span = allc.max(0) - allc.min(0)
    if rms > 4.0 or span.max() > 1500 or span.min() < 80:
        raise RuntimeError("The board couldn't be measured from the markers (are all four flat and in view?). "
                           "Enter the board size under Advanced instead")
    x0, y0 = allc.min(0) - 6
    x1, y1 = allc.max(0) + 6
    T = np.array([[1 / ppm, 0, x0], [0, 1 / ppm, y0], [0, 0, 1]])
    W, Hh = int((x1 - x0) * ppm), int((y1 - y0) * ppm)
    out = cv2.warpPerspective(img, np.linalg.inv(H @ T), (W, Hh), flags=cv2.INTER_LINEAR)
    keepout = np.zeros((Hh, W), np.uint8)
    for c in lay.values():  # blank out each marker with its white border and a little slack
        pts = (c - [x0, y0]) * ppm
        cen = pts.mean(0)
        grow = 1 + 2 * (QUIET_MM + 3) / marker
        cv2.fillConvexPoly(keepout, np.round((pts - cen) * grow + cen).astype(np.int32), 255)
    board = np.zeros((Hh, W), np.uint8)  # only look within the rectangle the markers span
    bx0, by0 = (allc.min(0) - [x0, y0]) * ppm
    bx1, by1 = (allc.max(0) - [x0, y0]) * ppm
    board[int(by0):int(by1), int(bx0):int(bx1)] = 255
    px_mm = float(np.mean([np.linalg.norm(o[1] - o[0]) for o in obs.values()]) / marker)
    info = dict(markers=sorted(obs), rms_px=round(rms, 2), photo_px_per_mm=round(px_mm, 2),
                board_mm=[round(float(x1 - x0), 1), round(float(y1 - y0), 1)])
    return out, keepout, board, info


def background_is_textured(img, ppm=PPM):
    """Carbon fibre and similar boards show strong fine texture; a matte board doesn't."""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    small = cv2.resize(g, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA)
    hp = small - cv2.GaussianBlur(small, (0, 0), 2.0 * ppm / 10)
    dark = small < np.percentile(small, 60)  # mostly background
    return float(np.median(np.abs(hp[dark]))) > 1.2  # carbon fibre ~3.3, matte ~0.3


def segment(img, ppm=PPM, keepout=None, min_area_mm2=8.0, texture_mm=0.3, region=None):
    """Restorations are bright and warm; background is dark. A grey-level opening
    wider than any background texture removes it (use texture_mm=1.5 for a
    carbon-fibre board; 0.3 is enough for a plain matte mat), a large-scale
    background estimate removes glare gradients, and the outline is then refined
    on the un-opened image so incisal edges and cusp tips are not rounded off."""
    disk = lambda r: cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    L, _, b = cv2.split(cv2.cvtColor(img, cv2.COLOR_BGR2LAB))
    r_tex = max(1, int(round(texture_mm * ppm)))
    Lo = cv2.morphologyEx(L, cv2.MORPH_OPEN, disk(r_tex))
    bo = cv2.morphologyEx(b, cv2.MORPH_OPEN, disk(r_tex))
    f = 8  # estimate the slowly varying background (glare) on a downscaled copy for speed
    small = cv2.resize(Lo, None, fx=1 / f, fy=1 / f, interpolation=cv2.INTER_AREA)
    small = cv2.GaussianBlur(cv2.morphologyEx(small, cv2.MORPH_OPEN, disk(max(2, int(9 * ppm / f)))), (0, 0), 3 * ppm / f)
    bg = cv2.resize(small, (L.shape[1], L.shape[0]), interpolation=cv2.INTER_LINEAR)
    warm = lambda ch: cv2.subtract(ch, np.full_like(ch, 128))
    score = cv2.addWeighted(cv2.subtract(Lo, bg), 1.0, warm(bo), 2.5, 0)
    t, coarse = cv2.threshold(score, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    if texture_mm >= 1.0:
        # textured board: refining on the raw image would glue bright weave stripes onto the
        # outline, so keep the opened outline; the STL outlines are opened the same way.
        # Under glare the weave's bright stripes can merge into patches the opening keeps, so
        # also require the crown to be brighter than the local level of the bright stripes.
        # (Applied as an extra opening only where it changes the outline: stripe bumps.)
        mask = cv2.morphologyEx(coarse, cv2.MORPH_OPEN, disk(2))
        closed = cv2.morphologyEx(L, cv2.MORPH_CLOSE, disk(max(2, int(1.2 * ppm))))
        sm = cv2.resize(closed, None, fx=1 / f, fy=1 / f, interpolation=cv2.INTER_AREA)
        sm = cv2.GaussianBlur(cv2.morphologyEx(sm, cv2.MORPH_OPEN, disk(max(2, int(9 * ppm / f)))), (0, 0), 2 * ppm / f)
        stripe = cv2.resize(sm, (L.shape[1], L.shape[0]), interpolation=cv2.INTER_LINEAR)
        lit = cv2.subtract(cv2.GaussianBlur(L, (0, 0), 0.3 * ppm), stripe)
        brighter = np.where(cv2.addWeighted(lit, 1.0, warm(b), 1.5, 0) > 12, 255, 0).astype(np.uint8)
        brighter = cv2.morphologyEx(brighter, cv2.MORPH_OPEN, disk(r_tex))
        cnts_b, _ = cv2.findContours(brighter, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        filled = np.zeros_like(brighter)
        cv2.drawContours(filled, cnts_b, -1, 255, -1)  # shaded insides of crowns stay in
        trimmed = cv2.bitwise_and(mask, filled)
        # only accept the trim per object when it removes a modest part (a stray bump), never
        # when it would eat a pale crown that is barely brighter than the glare
        n, lab_ = cv2.connectedComponents(mask)
        if n > 1:
            area_all = np.bincount(lab_.ravel(), minlength=n)
            area_kept = np.bincount(lab_.ravel(), weights=(trimmed > 0).ravel(), minlength=n)
            frac = area_kept / np.maximum(area_all, 1)
            use_trim = (frac > 0.80)[lab_]
            mask = np.where(use_trim, trimmed, mask).astype(np.uint8)
            mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, disk(r_tex))
    else:
        raw = cv2.addWeighted(cv2.subtract(L, bg), 1.0, warm(b), 2.5, 0)
        fine = np.where(raw >= t, 255, 0).astype(np.uint8)
        mask = cv2.bitwise_and(fine, cv2.dilate(coarse, disk(r_tex // 2 + 2)))
        mask = cv2.bitwise_or(mask, coarse)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, disk(2))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, disk(max(1, int(0.4 * ppm))))
    if keepout is not None:
        mask[keepout > 0] = 0
    if region is not None:
        mask[region == 0] = 0
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    keep = []
    edge = None
    if region is not None:  # glare along the board's edge is not a crown
        edge = cv2.dilate(cv2.morphologyEx(region, cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8)), np.ones((5, 5), np.uint8))
    for c in cnts:
        if cv2.contourArea(c) / ppm**2 < min_area_mm2:
            continue
        if edge is not None:
            pts = c.reshape(-1, 2)
            if edge[pts[:, 1], pts[:, 0]].any():
                continue
        (_, _), (rw, rh), _ = cv2.minAreaRect(c)
        if min(rw, rh) / ppm < 3.0:  # thin slivers (board edges, reflections)
            continue
        keep.append(c)
    return keep


def measure_color(lab_img, contour, ppm=PPM):
    """Median CIELAB inside the part, ignoring the rim, specular highlights and shadows.
    lab_img: float32 CIELAB image (L 0-100), computed once per photo."""
    x, y, w, h = cv2.boundingRect(contour)
    m = np.zeros((h, w), np.uint8)
    cv2.drawContours(m, [contour - [x, y]], -1, 255, -1)
    k = int(ppm) | 1
    m = cv2.erode(m, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    lab = lab_img[y:y + h, x:x + w][m > 0]
    if len(lab) < 20:
        return None
    lo, hi = np.percentile(lab[:, 0], [15, 85])
    return np.median(lab[(lab[:, 0] >= lo) & (lab[:, 0] <= hi)], axis=0)


@dataclass
class Detection:
    idx: int
    contour: np.ndarray
    shape: Shape
    lab: np.ndarray | None
    gray: np.ndarray | None = None      # the crown's picture (brightness) at PPM, same frame as mask_ppm
    alt_shape: Shape | None = None      # the outline without a possible sprue leftover (see trim_sprue)
    mask_ppm: np.ndarray | None = None  # the crown's outline mask at PPM (for crown anatomy)


def trim_sprue(mask, ppm=PPM, stub_mm=3.0, min_area_mm2=1.2, min_thick_mm=0.45):
    """A sprue leftover: after milling, the crown is cut free from the disc and a short stub of the
    connector can stay on it. Seen from above it's a small knob on the outline that the STL file
    doesn't have, joined to the crown by a narrow neck. Found as what a 3 mm wide rounding takes
    off the outline that is a solid little piece (at least 1.2 mm2 and 0.45 mm thick) - the thin
    slivers it also takes off ordinary corners are kept. At most one is removed. Used for every
    crown outline from a picture, in every mode."""
    if os.environ.get("CM_NO_SPRUE"):
        return mask
    m = (mask > 0).astype(np.uint8)
    if m.sum() < 50:
        return mask
    r = max(1, int(round(stub_mm / 2 * ppm)))
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    padded = cv2.copyMakeBorder(m, r + 2, r + 2, r + 2, r + 2, cv2.BORDER_CONSTANT)
    opened = cv2.morphologyEx(padded, cv2.MORPH_OPEN, k)[r + 2:-r - 2, r + 2:-r - 2]
    extra = (m & (1 - opened)).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(extra, connectivity=8)
    cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    cont = max(cnts, key=cv2.contourArea).reshape(-1, 2)
    hull = cv2.convexHull(cont.reshape(-1, 1, 2), returnPoints=False)
    try:
        defects = cv2.convexityDefects(cont.reshape(-1, 1, 2), hull)
        defects = [] if defects is None else defects.reshape(-1, 4)
    except cv2.error:
        defects = []
    best = None
    for c in range(1, n):
        area = st[c, cv2.CC_STAT_AREA] / ppm ** 2
        if area < min_area_mm2 or area > 6.0:
            continue
        comp = (lab == c).astype(np.uint8)
        thick = float(cv2.distanceTransform(comp, cv2.DIST_L2, 3).max()) * 2 / ppm
        if thick < min_thick_mm:
            continue
        # a stub joins the crown at a neck: the outline dents in right beside it
        near = cv2.dilate(comp, np.ones((int(1.5 * ppm) | 1,) * 2, np.uint8)) > 0
        dent = False
        for dp in defects:
            if dp[3] / 256.0 / ppm >= 0.15 and near[int(cont[dp[2]][1]), int(cont[dp[2]][0])]:
                dent = True
                break
        if dent and (best is None or area > best[0]):
            best = (area, c)
    if best is None:
        return mask
    out = m.copy()
    out[lab == best[1]] = 0
    n2, lab2, st2, _ = cv2.connectedComponentsWithStats(out, connectivity=8)  # keep the crown itself
    if n2 > 2:
        out = (lab2 == 1 + int(np.argmax(st2[1:, cv2.CC_STAT_AREA]))).astype(np.uint8)
    if out.sum() < 0.75 * m.sum():  # a stub is a small knob on a crown, never most of the outline
        return mask
    return (out * 255).astype(np.uint8) if mask.max() > 1 else out


def detect(img, ppm=PPM, keepout=None, texture_mm=0.3, region=None, res=None):
    cnts = segment(img, ppm, keepout, texture_mm=texture_mm, region=region)
    row_h = 15 * ppm  # sort into reading order (rows, then columns)
    cnts.sort(key=lambda c: (int(cv2.boundingRect(c)[1] // row_h), cv2.boundingRect(c)[0]))
    lab_img = cv2.cvtColor(img.astype(np.float32) / 255.0, cv2.COLOR_BGR2LAB)
    dets = []
    for i, c in enumerate(cnts):
        x, y, w, h = cv2.boundingRect(c)
        local = np.zeros((h + 6, w + 6), np.uint8)
        cv2.drawContours(local, [c - [x - 3, y - 3]], -1, 255, -1)
        try:
            shape = make_shape(local, ppm, res)
        except ValueError:
            continue  # not a usable outline (a speck of a patterned background)
        trimmed = trim_sprue(local, ppm)
        try:
            alt = make_shape(trimmed, ppm, res) if np.count_nonzero(trimmed) != np.count_nonzero(local) else None
        except ValueError:
            alt = None
        crop = img[max(0, y - 3):y + h + 3, max(0, x - 3):x + w + 3]
        gray = cv2.copyMakeBorder(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), max(0, 3 - y), 0, max(0, 3 - x), 0, cv2.BORDER_REPLICATE)[:h + 6, :w + 6]
        gray = gray if gray.shape == local.shape else None
        dets.append(Detection(len(dets) + 1, c, shape, measure_color(lab_img, c, ppm), alt_shape=alt, gray=gray, mask_ppm=local))
    return dets


# ---------------------------------------------------------------- matching
def _pose_table(lib):
    P, owner, shapes = [], [], []
    for j, c in enumerate(lib):
        for _, sh in c.poses:
            P.append(sh.sig)
            owner.append(j)
            shapes.append(sh)
    return np.array(P), np.array(owner), shapes


class _SigTable:
    """Best-rotation correlation of every crown signature with every pose signature, computed
    once (batched FFTs). Because the best rotation doesn't depend on a uniform scale or outline
    offset, the RMS difference for any scale/offset then follows in closed form - which makes
    checking the photo's scale against the files almost free."""

    def __init__(self, D, P, owner, nfiles, chunk=24):
        self.D, self.P, self.owner, self.nf = D, P, owner, nfiles
        FP = np.conj(np.fft.rfft(P, axis=1))
        self.cmax = np.empty((len(D), len(P)))
        self.rot = np.empty((len(D), len(P)), int)
        for a in range(0, len(D), chunk):
            FD = np.fft.rfft(D[a:a + chunk], axis=1)
            # corr[i, k, s] = sum_t D_i[t] P_k[t + s]  (same convention as sig_rms)
            C = np.fft.irfft(np.conj(FP)[None, :, :] * np.conj(FD)[:, None, :], n=NA, axis=2)
            self.rot[a:a + chunk] = np.argmax(C, axis=2)
            self.cmax[a:a + chunk] = np.max(C, axis=2)
        self.d2, self.dsum = (D ** 2).sum(1), D.sum(1)
        self.p2, self.psum = (P ** 2).sum(1), P.sum(1)
        order = np.argsort(owner, kind="stable")
        self.order = order
        self.starts = np.r_[0, np.flatnonzero(np.diff(owner[order])) + 1]

    def rms(self, scale=1.0, offset=0.0):
        ss = (scale ** 2 * self.d2[:, None] - 2 * scale * offset * self.dsum[:, None] + NA * offset ** 2
              + self.p2[None, :] - 2 * scale * self.cmax + 2 * offset * self.psum[None, :])
        return np.sqrt(np.maximum(ss, 0) / NA)

    def per_file(self, scale=1.0, offset=0.0):
        """(R, pose, rot): best pose per crown x file."""
        rms = self.rms(scale, offset)[:, self.order]
        R = np.minimum.reduceat(rms, self.starts, axis=1)
        nd = len(self.D)
        pose = np.zeros((nd, self.nf), int)
        rot = np.zeros((nd, self.nf), int)
        for j, a in enumerate(self.starts):
            b = self.starts[j + 1] if j + 1 < len(self.starts) else rms.shape[1]
            k = self.order[a + np.argmin(rms[:, a:b], axis=1)]
            pose[:, self.owner[self.order[a]]] = k
        files = self.owner[self.order[self.starts]]
        out_R = np.full((nd, self.nf), 99.0)
        out_R[:, files] = R
        rot = np.take_along_axis(self.rot, pose, axis=1)
        return out_R, pose, rot


def _rms_matrix(D, P, owner, nfiles, scale=1.0, offset=0.0):
    """Best (over poses and rotations) RMS radial difference for every crown x file."""
    return _SigTable(D, P, owner, nfiles).per_file(scale, offset)


def calibrate_scale(dets, lib, lo=0.84, hi=1.10):
    """The photo's millimetres come from the printed markers. If the marker sheet was printed
    a little off size, every crown looks a few percent too big or small. The STL files are the
    exact size of the crowns, so the scale at which the batch fits best is used - but only when
    it fits clearly better than the markers' own scale. Returns (scale, offset_mm)."""
    D = np.array([d.shape.sig for d in dets])
    P, owner, _ = _pose_table(lib)
    nf = len(lib)
    if nf < 4 or len(D) < 4:
        return 1.0, 0.0
    T = _SigTable(D, P, owner, nf)
    def quality(sc, off):
        R = T.per_file(sc, off)[0]
        return float(np.sort(R.min(0))[: max(3, nf * 3 // 4)].mean())
    base = quality(1.0, 0.0)
    best = (base, 1.0, 0.0)
    for sc in np.arange(lo, hi + 1e-9, 0.01):
        for off in (-0.2, -0.1, 0.0, 0.1, 0.2):
            q = quality(sc, off)
            if q < best[0]:
                best = (q, sc, off)
    q, sc, off = best
    if q > 0.85 * base:  # not clearly better: trust the markers
        return 1.0, 0.0
    # (A finer correction for crowns standing above the markers was tried on the known crowns
    # of the board photo; it accepted one known crown wrongly, so the board photo keeps the
    # markers' scale unless it is clearly off. Live mode learns its own correction.)
    return round(float(sc), 3), round(float(off), 2)


def rescale_detections(dets, scale, offset_mm, ppm=PPM):
    """Apply a scale correction (and a small outline offset) to the crowns found in the photo."""
    if scale == 1.0 and offset_mm == 0.0:
        return dets
    out = []
    for d in dets:
        mo = cv2.moments(d.contour)
        cx, cy = mo["m10"] / mo["m00"], mo["m01"] / mo["m00"]
        c = ((d.contour.reshape(-1, 2) - [cx, cy]) * scale).astype(np.float32)
        x0, y0 = c.min(0) - 6
        w, h = (c.max(0) - c.min(0) + 13).astype(int)
        m = np.zeros((h, w), np.uint8)
        cv2.fillPoly(m, [np.round(c - [x0, y0]).astype(np.int32)], 255)
        r = int(round(abs(offset_mm) * ppm))
        if r:
            k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
            m = cv2.dilate(m, k) if offset_mm > 0 else cv2.erode(m, k)
        out.append(Detection(d.idx, d.contour, make_shape(m, ppm, d.shape.res), d.lab))
    return out


def shape_scores(dets, lib, top_k=8, min_iou=0.80, progress=None, details=None):
    """Outline difference of every crown with its most likely files, in mm (lower is better),
    scaled for size so a bridge and a single crown are judged alike. Fast: outline signatures
    pick the best resting pose, rotation and the top_k files per crown; only those get the
    overlap check. Pairs that don't overlap at least min_iou are impossible (inf)."""
    D = np.array([d.shape.sig for d in dets])
    P, owner, shapes = _pose_table(lib)
    T = _SigTable(D, P, owner, len(lib))
    R, pose, rot = T.per_file()
    if details is not None:  # the crown's side from the picture; per pose: its likelihood and outline height
        for i, d in enumerate(dets):
            details[("side", i)] = photo_side(getattr(d, "gray", None), getattr(d, "mask_ppm", None))
        first = {}
        for k, o in enumerate(owner):
            first.setdefault(int(o), k)
        pinfo = []
        for j, c in enumerate(lib):
            for n, (pr, _) in enumerate(c.poses):
                pinfo.append((float(pr), float(c.heights[n]) if n < len(c.heights) else 3.0))
    S = np.full((len(dets), len(lib)), np.inf)
    mm = np.full((len(dets), len(lib)), np.inf)
    for i, d in enumerate(dets):
        if progress and i % 5 == 0:
            progress(i, len(dets))
        order = np.argsort(R[i])
        cand = list(order[:top_k]) + [j for j in order[top_k:] if R[i, j] <= 1.3 * R[i, order[0]]][:6]
        for j in cand:
            sh = shapes[pose[i, j]]
            if not (0.7 <= d.shape.area / sh.area <= 1.43) or abs(d.shape.length - sh.length) > 3.0:
                continue
            iou, dist = align(d.shape, sh, rot[i, j])
            if iou < min_iou:
                continue
            diff = 0.5 * (R[i, j] + dist)               # radial + boundary difference, mm
            mm[i, j] = diff
            S[i, j] = diff / max(1.0, sh.length / 12.0)   # mm for a single crown, eased for long bridges
            if details is not None:
                pr, ph = pinfo[pose[i, j]]
                k = int(pose[i, j])
                pk = np.roll(P[k], -int(rot[i, j]))                      # the file's outline, turned like the crown's
                resid = D[i] - pk
                kern = np.ones(15) / 15.0
                smooth = np.convolve(np.r_[resid[-7:], resid, resid[:7]], kern, mode="valid")[:len(resid)]
                fine = float(np.sqrt(np.mean((resid - smooth) ** 2)))   # small bumps and corners that don't match
                scale = float(T.cmax[i, k] / max(T.d2[i], 1e-9))        # how much the file would like to be resized
                pidx = k - first.get(int(j), k)
                rel = POSE_RELIEF.get(lib[j].file, [])
                details[(i, int(j))] = dict(R=float(R[i, j]), dist=float(dist), iou=float(iou), fine=fine, scale=scale,
                                            relief=float(rel[pidx]) if 0 <= pidx < len(rel) else 0.0,
                                            area=float(d.shape.area / sh.area), dlen=float(d.shape.length - sh.length),
                                            dwid=float(d.shape.width - sh.width), prob=pr, height=ph, length=float(sh.length))
    return S, mm


def color_costs(dets, lib, refs, de_scale=10.0):
    C = np.zeros((len(dets), len(lib)))
    for i, d in enumerate(dets):
        for j, c in enumerate(lib):
            if d.lab is not None and c.shade in refs:
                C[i, j] = min(np.linalg.norm(d.lab - np.asarray(refs[c.shade])) / de_scale, 1.0)
    return C


def assign(dets, lib, S, Ccol, w_color, unmatched_cost=0.30):
    """One-to-one assignment of crowns to files on outline difference (+ optional shade
    penalty), with a 'no match' option.

    Confidence ("margin") is the assignment's stability: how much worse the best assignment of
    the whole board becomes if this crown is NOT allowed this case. That is smarter than
    comparing a crown with its runner-up alone: if the runner-up file clearly belongs to some
    other crown, the match is secure even when the two outlines are close. Other units of the
    same case are excluded together, because mixing them up is harmless for sorting."""
    cost = np.where(np.isfinite(S), S + w_color * Ccol, 10.0)
    nd, nf = len(dets), len(lib)
    # bridges are few and their outlines are harder to trace exactly, so a long piece may differ
    # a little more from its file before it counts as having no file
    unm = np.array([unmatched_cost * (1.35 if d.shape.length > 15 else 1.0) for d in dets])
    full = np.hstack([cost, np.repeat(unm[:, None], nd, axis=1)])
    rows, cols = linear_sum_assignment(full)
    base = full[rows, cols].sum()
    case_cols = {}
    for k, c in enumerate(lib):
        case_cols.setdefault(c.case, []).append(k)
    out = {}
    for r, c in zip(rows, cols):
        if c >= nf:
            out[r] = None
            continue
        f2 = full.copy()
        f2[r, case_cols[lib[c].case]] = 50.0
        a, b = linear_sum_assignment(f2)
        out[r] = (c, cost[r, c], float(f2[a, b].sum() - base))
    return out


def learn_shade_refs(dets, lib, result, S, max_diff=0.15, min_margin=0.05):
    groups = {}
    for r, res in result.items():
        if res is None or dets[r].lab is None:
            continue
        c, _, margin = res
        if S[r, c] <= max_diff and margin >= min_margin:
            groups.setdefault(lib[c].shade, []).append(dets[r].lab)
    return {k: np.median(v, axis=0).tolist() for k, v in groups.items()}


def _cand_info(lib, c, diff):
    k = lib[c]
    return dict(cand=int(c), case=k.case, shade=k.shade, file=k.file, nest_id=k.nest_id,
                part_id=k.part_id, diff=round(float(diff), 3) if np.isfinite(diff) else None)


# ===================================================================== the one matching logic
# Photo mode, live mode and training mode find crowns differently (a board photo with four
# markers, or a camera over an empty surface), but from the crown outlines onwards they share
# exactly these functions: the size model, fitting the size to the crowns, scoring against the
# STL files, and deciding (assignment, confidence, limits). An improvement here improves all.

FOCAL_PX = {"live": 1370.0, "photo": 3000.0}  # focal length in pixels: the IPEVO at 4K / a phone camera


class SizeModel:
    """How large the camera sees a crown: a crown's outline sits h mm above the surface, nearer
    the lens, so it looks bigger by 1 / (c0 - h * px_per_mm / focal_px). c0 covers how exactly the
    marker was printed and placed; it's fitted to the crowns (fit_size)."""

    def __init__(self, c0=1.0, px_per_mm=10.0, focal_px=FOCAL_PX["live"]):
        self.c0, self.px_per_mm, self.focal_px = float(c0), float(px_per_mm), float(focal_px)

    def scale(self, h):
        return self.c0 - h * self.px_per_mm / self.focal_px

    def key(self):
        return (round(self.c0, 3), round(self.px_per_mm, 2), round(self.focal_px))


def scaled_pool(pool, size, cache=None):
    """The files with every resting outline enlarged as this camera sees it."""
    key = (size.key(), len(pool), pool[0].file if pool else "", pool[0].poses[0][1].res if pool and pool[0].poses else 0)
    if cache is not None and cache.get("key") == key:
        return cache["pool"]
    out = []
    for c in pool:
        poses = []
        for k, (pr, sh) in enumerate(c.poses):
            h = c.heights[k] if k < len(c.heights) else 3.0
            f = 1.0 / max(0.5, size.scale(h))
            m = cv2.resize(sh.mask, None, fx=f, fy=f, interpolation=cv2.INTER_NEAREST)
            poses.append((pr, Shape(m, sh.cx * f, sh.cy * f, sh.area * f * f, sh.length * f, sh.width * f, sh.sig * f, sh.res)))
        out.append(Candidate(c.file, c.shade, c.case, c.unit, c.nest_id, c.part_id, poses, c.masks, c.heights))
    if cache is not None:
        cache.update(key=key, pool=out)
    return out


def size_rows(sigs, pool):
    """What the size fit needs per crown: its outline's energy and its best-rotation correlation
    with every resting outline of every file (one batch of FFTs)."""
    P, owner, _ = _pose_table(pool)
    T = _SigTable(np.asarray(sigs), P, owner, len(pool))
    return T.d2, T.cmax


def fit_size(d2, cmax, pool, size, lo=0.85, hi=1.15):
    """The base size c0 at which the crowns fit their best files best. Robust: the worst quarter
    (crowns without a file, odd outlines) is left out of the score. None with fewer than 4."""
    if len(d2) < 4:
        return None
    P, owner, _ = _pose_table(pool)
    H = np.array([c.heights[k] if k < len(c.heights) else 3.0 for c in pool for k in range(len(c.poses))])
    p2 = (P ** 2).sum(1)
    hp = H * size.px_per_mm / size.focal_px

    def quality(c0):
        sc = (c0 - hp)[None, :]
        ss = sc ** 2 * np.asarray(d2)[:, None] - 2 * sc * np.asarray(cmax) + p2[None, :]
        best = np.sqrt(np.maximum(ss, 0) / NA).min(axis=1)
        k = max(3, int(len(best) * 0.75))
        return float(np.sort(best)[:k].mean())
    grid = np.arange(lo, hi + 1e-9, 0.01)
    c1 = grid[int(np.argmin([quality(c) for c in grid]))]
    fine = np.arange(c1 - 0.012, c1 + 0.0121, 0.002)
    return float(fine[int(np.argmin([quality(c) for c in fine]))])


def crown_limits(ok_diff, ok_margin, shape, n_crowns, nviews=1):
    """The difference a crown may have and the lead it needs to be accepted automatically.
    One rule for every mode: a crown judged alone needs a clearer lead than one judged on a full
    board, where the other crowns rule alternatives out (on the training pictures a single crown
    needed 3x the board's lead before no wrong case was accepted); after turning it over, the
    two sides together are far more telling."""
    long_piece, small = shape.length > 15, is_small(shape)
    if nviews >= 2:
        d, m = ok_diff, ok_margin * 1.5
    else:
        alone = max(0.0, 1.0 - (n_crowns - 1) / 20.0)  # 1 for a single crown, 0 from 21 crowns on
        d, m = ok_diff * (1 - 0.1 * alone), ok_margin * (1 + 2 * alone)
    d, m = accept_limits(d, m, long_piece, small)
    if long_piece:
        # every right bridge on the board photo fitted within 0.27; a bridge whose file was
        # missing fitted another bridge at 0.33 with a fair lead - so never above 0.30
        d = min(d, 0.30)
    if long_piece and nviews < 2 and n_crowns <= 10:
        # bridges from one side, few crowns: every right one in the training that led by 0.09 or more
        # had a difference up to 0.21; bridges without a file (big batch of 23 Dec) came in at
        # 0.24-0.28 with leads up to 0.17 - so a bridge alone needs a difference of 0.22 or less
        d, m = min(d, 0.22), max(m, 0.09)
    return d, m


def unmatched_cost(shape, nviews=1, base=0.30):
    """Above this outline difference a crown counts as having no file (bridges' outlines can't
    be traced as tightly; two sides averaged are judged more strictly)."""
    return base * (1.35 if shape.length > 15 else 1.0) * (0.8 if nviews >= 2 else 1.0)


def judge(S, shapes, pool, ok_diff, ok_margin, nviews=None, Ccol=None, w_color=0.0, prior=None):
    """Decide for a set of crowns at once (a board, or the crowns on the surface): one-to-one
    assignment to files with a 'no file' option, each match's confidence ("lead") = how much worse
    the best assignment becomes if that crown may not have that case (other units of the same
    case are interchangeable), and the status from crown_limits.
    Returns per crown: dict(cand, diff, margin, status 'ok' / 'review' / 'none')."""
    n = len(shapes)
    nviews = nviews or [1] * n
    if n == 0:
        return []
    pr = 0.0
    if prior is not None:
        pr = np.asarray(prior, float)
        pr = pr[None, :] if pr.ndim == 1 else pr
    cost = np.where(np.isfinite(S), S + (w_color * Ccol if Ccol is not None else 0.0) + pr, 10.0)
    nf = len(pool)
    unm = np.array([unmatched_cost(sh, nv) for sh, nv in zip(shapes, nviews)])
    full = np.hstack([cost, np.repeat(unm[:, None], n, axis=1)])
    rows, cols = linear_sum_assignment(full)
    base = full[rows, cols].sum()
    case_cols = {}
    for k, c in enumerate(pool):
        case_cols.setdefault(c.case, []).append(k)
    out = [None] * n
    for r, c in zip(rows, cols):
        if c >= nf:
            out[r] = dict(cand=None, diff=None, margin=0.0, status="none")
            continue
        f2 = full.copy()
        f2[r, case_cols[pool[c].case]] = 50.0
        a, b = linear_sum_assignment(f2)
        margin = float(f2[a, b].sum() - base)
        lim_d, lim_m = crown_limits(ok_diff, ok_margin, shapes[r], n, nviews[r])
        ok = S[r, c] <= lim_d and margin >= lim_m  # the outline itself must fit; the lead may include the reports' advantage
        out[r] = dict(cand=int(c), diff=float(S[r, c]), margin=margin, status="ok" if ok else "review")
    return out


def puck_prior(pool, puck_of, sure_files, bonus=0.03, min_sure=2):
    """Experimental (nesting reports): crowns sorted together come from the same few milled pucks.
    Once at least two crowns are surely matched to files of one puck, that puck's other files get
    a small advantage over look-alikes from elsewhere. Files not in any report are never put at a
    disadvantage, so a report that failed to export does no harm. Returns a cost per file (<= 0)."""
    if not puck_of:
        return None
    hits = {}
    for f in sure_files:
        pk = puck_of.get(str(f).lower())
        if pk:
            hits[pk] = hits.get(pk, 0) + 1
    active = {pk for pk, n in hits.items() if n >= min_sure}
    if not active:
        return None
    return np.array([-bonus if puck_of.get(c.file.lower()) in active else 0.0 for c in pool])


# ---------------------------------------------------------------- learned ranking
# Trained on every training answer so far (399 crowns from 9 batches, the right case among the
# closest 10 for 321): which of a crown's closest candidates is the right one, from everything
# measured about each - the outline difference, how far behind the best it is, the signature
# fit, the boundary distance, the overlap, area and size agreement, how likely the resting
# position is, the crown's height in it and whether the case has several crowns. Each batch
# judged by a model trained on the other batches: 64-65 % right first instead of 62 %, and no
# batch did worse. Retrained as new training batches come in (train_rank.py).
# 3.1: plus a hint which side is up - the picture (a darker middle = looking into the cavity)
# against how each candidate would have to lie (agrees 87 % of the time where both are clear).
# Each batch judged by a model trained on the others: 66 % right first instead of 62 %, no batch
# worse. Also measured but not used yet, because they added nothing in that test: how much each
# file had to be resized, and the fine detail of the outline (re-tested with every new batch).
RANK_W = [-1.0224, -1.1851, -0.5958, -0.7191, -0.686, 0.6599, 0.0177, 0.0049, 0.1805, -0.1984, -0.1211, 0.5216]
RANK_MU = [0.1681, 0.0625, 0.1005, 0.0646, 0.0643, 0.0259, 0.3827, 0.3215, -1.7055, 3.142, 0.2543, 0.0172]
RANK_SD = [0.0783, 0.0674, 0.1632, 0.091, 0.0372, 0.0261, 0.418, 0.3251, 1.3588, 0.9878, 0.4355, 0.1026]
RANK_TOP, RANK_MAX_SHIFT = 8, 0.05


def learned_adjust(cands, side=0.0):
    """cands: [(file index, outline difference, measurements, files of its case)] for one crown,
    closest first. Returns {file index: extra cost}: the learned ranking turned into outline
    units (one unit of the learned score = what the outline difference alone would mean), the
    closest file keeping its cost, and never moving a file by more than RANK_MAX_SHIFT."""
    c = cands[:RANK_TOP]
    if len(c) < 2:
        return {}
    S0 = c[0][1]
    Rb = min(m["R"] for _, _, m, _ in c)
    Db = min(m["dist"] for _, _, m, _ in c)
    lie = lambda r: 1.0 if r < -0.05 else (-1.0 if r > 0.05 else 0.0)  # candidate lies cavity up / biting surface up
    F = np.array([[S, S - S0, m["R"] - Rb, m["dist"] - Db, 1 - m["iou"], abs(np.log(max(m["area"], 1e-3))),
                   abs(m["dlen"]), abs(m["dwid"]), np.log(max(m["prob"], 1e-3)), m["height"], float(nf > 1),
                   side * lie(m.get("relief", 0.0))]  # a hint only: a mismatch costs a little, never rules a file out
                  for _, S, m, nf in c])
    sc = ((F - np.array(RANK_MU)) / np.array(RANK_SD)) @ np.array(RANK_W)
    k = RANK_SD[0] / abs(RANK_W[0])
    cost = -sc * k
    out = {}
    for n, (j, S, _, _) in enumerate(c):
        adj = (cost[n] - S) - (cost[0] - S0)
        out[j] = float(np.clip(adj, -RANK_MAX_SHIFT, RANK_MAX_SHIFT))
    return out


def judge_learned(S, shapes, pool, ok_diff, ok_margin, nviews=None, Ccol=None, w_color=0.0, prior=None, learned=None):
    """cm.judge, with the learned ranking choosing between close candidates - but never making
    anything automatic that wasn't before: where it agrees with the outline alone, the result
    is exactly as before; where it picks another case, that case is shown to be checked."""
    base = judge(S, shapes, pool, ok_diff, ok_margin, nviews=nviews, Ccol=Ccol, w_color=w_color, prior=prior)
    if learned is None or not np.any(learned):
        return base
    pr = learned if prior is None else learned + (np.asarray(prior)[None, :] if np.ndim(prior) == 1 else prior)
    lrn = judge(S, shapes, pool, ok_diff, ok_margin, nviews=nviews, Ccol=Ccol, w_color=w_color, prior=pr)
    out = []
    for b, l in zip(base, lrn):
        if l["cand"] == b["cand"] or l["cand"] is None:
            out.append(b)
        else:
            out.append(dict(l, status="review", learned=True))
    return out


def learned_prior(S, details, lib):
    """The learned ranking for a set of crowns as extra costs (same shape as S, 0 elsewhere)."""
    P = np.zeros_like(S)
    nfiles = {}
    for c in lib:
        nfiles[c.case] = nfiles.get(c.case, 0) + 1
    for i in range(S.shape[0]):
        order = [int(j) for j in np.argsort(S[i]) if np.isfinite(S[i, j]) and (i, int(j)) in details][:RANK_TOP]
        adj = learned_adjust([(j, float(S[i, j]), details[(i, j)], nfiles.get(lib[j].case, 1)) for j in order],
                             side=details.get(("side", i), 0.0))
        for j, a in adj.items():
            P[i, j] = a
    return P


def score_crowns(dets, pool, progress=None, learned=None):
    """Outline difference of every crown with every file (shape_scores). A crown that may carry a
    sprue leftover is also compared without it, and each file gets the better of the two: a real
    stub no longer spoils the match, and a feature mistaken for a stub costs nothing."""
    details = {} if learned is not None else None
    S, mm = shape_scores(dets, pool, progress=progress, details=details)
    if learned is not None:  # the learned ranking, from what was measured for each crown's closest files
        learned["prior"] = learned_prior(S, details, pool)
    alt = [k for k, d in enumerate(dets) if getattr(d, "alt_shape", None) is not None]
    if alt:
        dd = [Detection(dets[k].idx, dets[k].contour, dets[k].alt_shape, dets[k].lab) for k in alt]
        S2, _ = shape_scores(dd, pool)
        for i, k in enumerate(alt):
            S[k] = np.minimum(S[k], S2[i])
    return S, mm


def _top_relief(tris_rot, ppm=5.0):
    """Seen from above: is the middle of the visible surface lower than its rim (looking into the
    cavity) or higher (the biting surface)? < 0 = cavity up."""
    v = tris_rot.reshape(-1, 3)
    pts = np.vstack([v, tris_rot.mean(1)])
    x, y, z = pts[:, 0], pts[:, 1], pts[:, 2]
    ix = np.round((x - x.min()) * ppm).astype(int) + 2
    iy = np.round((y - y.min()) * ppm).astype(int) + 2
    h = np.full((iy.max() + 3, ix.max() + 3), -1e9, np.float32)
    np.maximum.at(h, (iy, ix), z)
    m = (h > -1e8).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    h = np.where(h > -1e8, h, np.nan)
    d = cv2.distanceTransform(m, cv2.DIST_L2, 3)
    if d.max() < 3:
        return 0.0
    inner, rim = d > 0.55 * d.max(), (d > 0) & (d < 0.25 * d.max())
    span = np.nanmax(h) - np.nanmin(h)
    return float((np.nanmedian(h[inner]) - np.nanmedian(h[rim])) / max(span, 1e-3))


def pose_positions(tris):
    """How the crown lies in each resting position: "right side up" (biting surface up), "upside
    down" (cavity up) or "on its side" (a profile view: clearly smaller outline than lying flat)."""
    poses = stable_poses(tris)
    rel, area = [], []
    for _, R in poses:
        rt = tris @ R.T
        rel.append(_top_relief(rt))
        area.append(float(np.count_nonzero(render_silhouette(rt))))
    amax = max(area) if area else 1.0
    return ["on its side" if a / amax < 0.72 else ("upside down" if r < -0.05 else "right side up") for r, a in zip(rel, area)]


EXTRA_WORKDAYS = 3  # second look: at most this many workdays before the chosen dates


def extra_range(d_from):
    """The second look's days: up to EXTRA_WORKDAYS workdays before the chosen dates (never more)."""
    d = d_from
    for _ in range(EXTRA_WORKDAYS):
        d = previous_workday(d)
    import datetime as _dt
    return d, d_from - _dt.timedelta(days=1)


def second_look(base_ranked, extra_ranked, shape, ok_diff, ok_margin, n_crowns=1, nviews=1, better_by=0.03):
    """A crown without a confident match in the chosen dates is also compared with the files of a
    few earlier workdays (prepared in the background). A file from there is only taken if it fits
    clearly better (by `better_by`) than anything in the chosen dates; then its status follows
    crown_limits, with the lead counted against both. Returns (candidate, diff, lead, status) or None.
    base_ranked / extra_ranked: [(candidate, cost)] best first."""
    if not extra_ranked:
        return None
    c, e = extra_ranked[0]
    base_best = base_ranked[0][1] if base_ranked else unmatched_cost(shape, nviews)
    if e > min(base_best, unmatched_cost(shape, nviews)) - better_by:
        return None
    rivals = [v for x, v in base_ranked if x.case != c.case] + [v for x, v in extra_ranked[1:] if x.case != c.case]
    lead = (min(rivals) if rivals else unmatched_cost(shape, nviews)) - e
    lim_d, lim_m = crown_limits(ok_diff, ok_margin, shape, n_crowns, nviews)
    # a file from outside the dates must lead twice as clearly before it's taken without a check
    return c, e, lead, ("ok" if e <= lim_d and lead >= 2 * lim_m else "review")


def confidence(diff, lead, long_piece=False):
    """How likely a match is right, in %, from its outline difference and its lead over the next
    case - fitted on all training answers so far (239 crowns, incl. crowns without a file):
    around a lead of 0.03 about half are right, from 0.10 on about nine in ten."""
    if diff is None:
        return 0
    d = float(diff) * (0.5 if long_piece else 1.0)  # bridges' outlines differ about twice as much (see accept_limits)
    z = 2.755 + 43.85 * float(lead) - 35.55 * d
    return int(round(100 / (1 + np.exp(-z))))


class ShadeBaseline:
    """Experimental shade matching with a LIVE baseline: each shade's colour as this camera and
    this light show it right now, learned from the crowns matched surely in this session (live,
    training) or on this board (photo). Nothing is kept from earlier days, so a different camera,
    lamp or location simply builds its own baseline - no colour training is needed and nothing
    goes stale. A shade only counts once 2 sure crowns of it have been seen; until then it costs
    nothing. On your diffuse-light pictures, yellowness told A2 (+15.6) and A3 (+22.0) clearly
    apart (spread about 1.5 within a shade); brightness varies too much with crown shape to use."""

    def __init__(self, min_n=2, weight=0.012):
        self.obs, self.min_n, self.weight = {}, min_n, weight

    def add(self, shade, colour):
        if colour is not None and shade:
            self.obs.setdefault(shade.upper(), []).append(np.asarray(colour, float))

    def ready(self, shade):
        return len(self.obs.get((shade or "").upper(), [])) >= self.min_n

    def _sigma(self):
        spreads = [np.std([c[2] for c in v]) for v in self.obs.values() if len(v) >= 2]
        return max(1.2, float(np.median(spreads))) if spreads else 2.0

    def cost(self, colour, shade):
        """Extra cost (outline units) when the crown's colour is far from the shade's baseline:
        up to 3 x weight at three spreads or more; 0 when unknown."""
        if colour is None or not self.ready(shade):
            return 0.0
        ref = np.mean(self.obs[shade.upper()], axis=0)
        d = abs(float(colour[2]) - ref[2]) + 0.5 * abs(float(colour[1]) - ref[1])  # yellowness, a little redness
        return self.weight * min(d / self._sigma(), 3.0)

    def matrix(self, colours, pool):
        C = np.zeros((len(colours), len(pool)))
        for i, col in enumerate(colours):
            if col is None:
                continue
            for j, c in enumerate(pool):
                C[i, j] = self.cost(col, c.shade)
        return C


def crown_colour(lab8, mask, white=None):
    """A crown's colour from an 8-bit Lab crop and its mask: median of its inside (rim, shine and
    shadow left out), relative to the marker's white when known: (L % of white, a, b)."""
    m = cv2.erode((mask > 0).astype(np.uint8), np.ones((7, 7), np.uint8)) > 0
    if m.sum() < 30:
        return None
    v = lab8[m].astype(np.float32)
    lo, hi = np.percentile(v[:, 0], [15, 85])
    v = v[(v[:, 0] >= lo) & (v[:, 0] <= hi)]
    if len(v) < 10:
        return None
    L, a, b = np.median(v, axis=0)
    col = np.array([L * 100 / 255, a - 128, b - 128])
    if white is not None:
        col = np.array([col[0] / max(white[0], 1e-3) * 100, col[1] - white[1], col[2] - white[2]])
    return col


def marker_white(img, corners):
    """The marker's white border (between the black square and the dashed line) in 8-bit Lab
    terms (L 0-100, a, b around 0): the colour reference in every picture."""
    ctr = corners.mean(0)
    outer = cv2.convexHull((ctr + (corners - ctr) * 1.22).astype(np.int32))
    inner = cv2.convexHull((ctr + (corners - ctr) * 1.04).astype(np.int32))
    x, y, w, h = cv2.boundingRect(outer)
    x, y = max(0, x), max(0, y)
    crop = img[y:y + h, x:x + w]
    if crop.size == 0:
        return None
    m = np.zeros(crop.shape[:2], np.uint8)
    cv2.fillConvexPoly(m, outer - [x, y], 1)
    cv2.fillConvexPoly(m, inner - [x, y], 0)
    lab = cv2.cvtColor(crop, cv2.COLOR_BGR2LAB)[m > 0].astype(np.float32)
    if len(lab) < 30:
        return None
    L, a, b = np.median(lab, axis=0)
    return np.array([L * 100 / 255, a - 128, b - 128])


def accept_limits(ok_diff, ok_margin, long_piece, small=False):
    """Bridges' outlines can't be traced as tightly, but they rarely look like each other: allow
    a larger difference, and ask for a clearer lead. Small and narrow crowns (front teeth) have
    little outline to tell them apart, so they need a clearer lead and a closer fit."""
    if long_piece:
        return ok_diff * 2.0, max(ok_margin, 0.05)
    if small:
        return ok_diff * 0.9, ok_margin * 1.5
    return ok_diff, ok_margin


def is_small(shape):
    """Front teeth and small crowns: narrower than 7 mm or smaller than 45 mm2 seen from above."""
    return bool(shape.width < 7.0 or shape.area < 45.0)


def run_matching(dets, lib, refs=None, w_color=0.25, ok_diff=0.18, ok_margin=0.02, use_color=True, n_alts=4,
                 calibrate=True, unmatched=0.30, progress=None, photo_px_per_mm=10.0, puck_of=None, extra=None, focal_px=None):
    """Photo mode: the shared matching logic (SizeModel, fit_size, scaled_pool, judge) applied to
    every crown on the board at once, plus optional shade. Each row carries the top alternatives
    for review. Crowns with no fitting file come back UNMATCHED; one that fits a file already
    taken by another crown just as well gets a note (a second copy?)."""
    say = progress or (lambda text, f: None)
    size = SizeModel(1.0, photo_px_per_mm, focal_px or FOCAL_PX["photo"])  # the camera's own focal length if known
    if calibrate and len(dets) >= 4:
        say("Checking the photo's scale against the files", 0.0)
        d2, cmax = size_rows([d.shape.sig for d in dets], lib)
        c0 = fit_size(d2, cmax, lib, size)
        if c0 is not None:
            size.c0 = c0
    info = {"scale": round(size.c0, 3), "offset_mm": 0.0}
    pool = scaled_pool(lib, size)
    learned = {}
    S, _ = score_crowns(dets, pool, progress=lambda k, n: say(f"Comparing crown {k} of {n} with the files", 0.15 + 0.6 * k / max(n, 1)),
                        learned=learned)
    LP = learned.get("prior")
    say("Working out the best match for every crown", 0.8)
    shapes = [d.shape for d in dets]
    as_dict = lambda res: {r: (j["cand"], j["diff"], j["margin"]) if j["cand"] is not None else None for r, j in enumerate(res)}
    learned = {}
    Ccol, wc = np.zeros_like(S), 0.0
    if use_color:  # experimental: the same live shade baseline as live mode, learned from this board
        first = judge_learned(S, shapes, pool, ok_diff, ok_margin, learned=LP)
        base = ShadeBaseline()
        for r, j in enumerate(first):
            if j["cand"] is not None and j["status"] == "ok" and confidence(S[r, j["cand"]], j["margin"], shapes[r].length > 15) >= 90:
                base.add(lib[j["cand"]].shade, dets[r].lab)
        Ccol, wc = base.matrix([d.lab for d in dets], lib), 1.0
        learned = {k: np.mean(v, axis=0).tolist() for k, v in base.obs.items()}
    res = judge_learned(S, shapes, pool, ok_diff, ok_margin, Ccol=Ccol, w_color=wc, learned=LP)
    prior = puck_prior(pool, puck_of, [pool[j["cand"]].file for j in res if j["status"] == "ok"])
    if prior is not None:  # second look with the pucks the sure matches came from
        res = judge_learned(S, shapes, pool, ok_diff, ok_margin, Ccol=Ccol, w_color=wc, prior=prior, learned=LP)
    looked = {}
    if extra:  # second look a few workdays further back, for crowns without a confident match
        unsure = [r for r, j in enumerate(res) if j["status"] != "ok"]
        if unsure:
            say("Looking a few days further back for the unsure crowns", 0.85)
            xpool = scaled_pool(extra, size)
            X, _ = score_crowns([dets[r] for r in unsure], xpool)
            used = set()
            for i, r in enumerate(unsure):
                base_ranked = [(lib[k], float(S[r, k])) for k in np.argsort(S[r]) if np.isfinite(S[r, k])][:6]
                xr = [(extra[k], float(X[i, k])) for k in np.argsort(X[i]) if np.isfinite(X[i, k]) and extra[k].file not in used][:6]
                got = second_look(base_ranked, xr, dets[r].shape, ok_diff, ok_margin, len(dets))
                if got:
                    c, e, lead, st = got
                    used.add(c.file)
                    looked[r] = (c, e, lead, st)
    cost = np.where(np.isfinite(S), S + wc * Ccol, np.inf)
    owner_of = {j["cand"]: r for r, j in enumerate(res) if j["cand"] is not None}
    rows = []
    for r, d in enumerate(dets):
        order = [int(c) for c in np.argsort(S[r]) if np.isfinite(S[r, c])][:n_alts + 1]  # closest outlines first
        alts = []
        for c in order:
            others = [float(S[r, k]) for k in order if k != c and lib[k].case != lib[c].case]
            a = _cand_info(lib, c, S[r, c])
            a["conf"] = confidence(S[r, c], (min(others) if others else unmatched_cost(d.shape)) - S[r, c], d.shape.length > 15)
            alts.append(a)
        j = res[r]
        if r in looked:  # found a few workdays before the chosen dates
            c, e, lead, st = looked[r]
            rows.append(dict(det=d.idx, status="OK" if st == "ok" else "REVIEW", case=c.case, shade=c.shade, file=c.file,
                             nest_id=c.nest_id, part_id=c.part_id, diff=round(e, 3), margin=round(lead, 3), cand=None, alts=alts,
                             note="Found in a file from before the chosen dates", long=bool(d.shape.length > 15),
                             small=is_small(d.shape), earlier=True, conf=confidence(e, lead, d.shape.length > 15)))
            continue
        if j["cand"] is None:
            row = dict(det=d.idx, status="UNMATCHED", case="", shade="", file="", nest_id="", part_id="",
                       diff=None, margin=0, cand=None, alts=alts, note="No matching STL file",
                       long=bool(d.shape.length > 15), small=is_small(d.shape))
            if order:
                k = order[0]
                other = owner_of.get(k)
                if other is not None and S[r, k] <= ok_diff and S[r, k] - S[other, k] <= 0.01:
                    row["note"] = f"Fits {lib[k].file} as closely as crown {dets[other].idx} - a second copy?"
            rows.append(row)
            continue
        rows.append(dict(_cand_info(lib, j["cand"], S[r, j["cand"]]), det=d.idx, status="OK" if j["status"] == "ok" else "REVIEW",
                         margin=round(j["margin"], 3), alts=alts, note="", long=bool(d.shape.length > 15),
                         small=is_small(d.shape), conf=confidence(S[r, j["cand"]], j["margin"], d.shape.length > 15)))
    matched = {row["cand"] for row in rows if row.get("cand") is not None}
    info["files_without_crown"] = [lib[j].file for j in range(len(lib)) if j not in matched]
    # Wrong dates: the crowns' files aren't among the candidates. Then many crowns find no file and
    # the size has to be bent a lot to make the rest fit (a board photo measured from four markers
    # is normally within a few %). On the board photo matched against the wrong days: 36 of 111
    # without a file, size bent to -8%, and 28 crowns wrongly accepted; with the right days: 4
    # without a file, -2%. So then nothing is accepted automatically.
    nofile_share = sum(1 for row in rows if row["status"] == "UNMATCHED") / max(1, len(rows))
    if len(rows) >= 10 and (nofile_share > 0.2 or abs(size.c0 - 1.0) > 0.06):
        info["dates_suspect"] = {"nofile": round(nofile_share * 100), "size": round((size.c0 - 1) * 100)}
        for row in rows:
            if row["status"] == "OK":
                row["status"] = "REVIEW"
                row["note"] = "These crowns don't fit the chosen dates well - check the dates."
    return rows, S, learned, info


def shade_groups(dets, lib, refs, max_de=12.0):
    """Shade-only mode (no shape matching): put each crown in the nearest shade present in
    the batch and list that shade's cases. Needs colour references measured earlier
    under the same camera and lights."""
    shades = sorted({c.shade for c in lib if c.shade in refs})
    rows = []
    for d in dets:
        best, de = None, None
        if d.lab is not None and shades:
            des = {sh: float(np.linalg.norm(d.lab - np.asarray(refs[sh]))) for sh in shades}
            best = min(des, key=des.get)
            de = des[best]
        if best is None or de > max_de:
            rows.append(dict(det=d.idx, status="UNMATCHED", case="", shade="", file="", nest_id="", part_id="",
                             diff=None, margin=0, cand=None, alts=[]))
            continue
        cands = [j for j, c in enumerate(lib) if c.shade == best]
        alts = [_cand_info(lib, j, np.inf) for j in cands]
        rows.append(dict(det=d.idx, status="SHADE GROUP", case="", shade=best, file="", nest_id="", part_id="",
                         diff=None, margin=round(de, 1), cand=None, alts=alts))
    return rows


def analyse(img, lib, board_mm=None, marker=30.0, margin=12.0, px_per_mm=None, background="auto",
            use_color=False, ok_diff=0.18, ok_margin=0.02, calibrate=True, refs=None, log=print, progress=None, puck_of=None,
            extra=None, focal_px=None):
    """Photo + candidate files -> crowns, matches and notes. board_mm=(w, h) uses an entered
    board size; None measures the board from the markers. background: auto / plain / carbon.
    progress(text, fraction) reports the stage (fractions follow measured stage times)."""
    say = progress or (lambda text, f: None)
    say("Finding the corner markers", 0.03)
    if px_per_mm:
        s_ = PPM / float(px_per_mm)
        rect, keepout, region = cv2.resize(img, None, fx=s_, fy=s_, interpolation=cv2.INTER_CUBIC), None, None
        rinfo = {"photo_px_per_mm": float(px_per_mm)}
    else:
        w, h = board_mm if board_mm else (None, None)
        rect, keepout, region, rinfo = rectify(img, w, h, marker, margin)
    say("Finding the crowns on the board", 0.20)
    textured = background == "carbon" or (background == "auto" and background_is_textured(rect))
    tex = 1.5 if textured else 0.3
    dets = detect(rect, PPM, keepout, texture_mm=tex, region=region, res=PHOTO_RES)
    say("Preparing the STL outlines for this photo", 0.55)
    log(f"{len(dets)} crowns found on the board")
    busy = None
    if len(dets) > max(40, 1.4 * len(lib)):
        # far more "crowns" than files: the surface has a pattern (wood grain, print, scratches)
        busy = {"found": len(dets), "files": len(lib)}
        log(f"{len(dets)} objects for {len(lib)} STL files: the background seems to have a pattern")
    open_masks(lib, tex if textured else 0.0, fine=False)  # photo mode: 0.1 mm (the photo's detail)
    rows, S, learned, minfo = run_matching(dets, lib, refs=refs, use_color=use_color, ok_diff=ok_diff,
                                           photo_px_per_mm=float(rinfo.get("photo_px_per_mm") or 10.0), puck_of=puck_of, extra=extra,
                                           focal_px=focal_px,
                                           ok_margin=ok_margin, calibrate=calibrate,
                                           progress=lambda text, f: say(text, 0.63 + 0.37 * f))
    info = dict(rinfo, **minfo, textured=textured, busy_background=busy)
    if minfo["scale"] != 1.0:
        log(f"Scale corrected by {100 * (minfo['scale'] - 1):+.0f}% from the STL files "
            "(the printed markers may not be exactly 30 mm)")
    return dict(rect=rect, dets=dets, rows=rows, info=info, learned=learned)


# ---------------------------------------------------------------- output
def imread(path):
    """cv2.imread fails on Windows paths with non-ASCII characters; decode from bytes instead."""
    data = np.fromfile(str(path), dtype=np.uint8)
    return cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None


def imwrite(path, img, quality=88):
    ok, buf = cv2.imencode(Path(path).suffix or ".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if ok:
        Path(path).write_bytes(buf.tobytes())
    return ok


def annotate(img, dets, rows, path):
    out = img.copy()
    col = {"OK": (60, 200, 60), "CONFIRMED": (60, 200, 60), "REVIEW": (0, 165, 255),
           "SHADE GROUP": (0, 165, 255), "UNMATCHED": (40, 40, 230), "NO MATCH": (40, 40, 230)}
    fs = max(0.5, img.shape[1] / 2500)
    for d, r in zip(dets, rows):
        c = col.get(r["status"], (200, 200, 200))
        cv2.drawContours(out, [d.contour], -1, c, max(2, int(fs * 3)))
        x, y, w, h = cv2.boundingRect(d.contour)
        lines = [f"#{d.idx} {r['case'] or 'no file'}", f"{r['shade']} {r['diff']:.2f}mm" if r["case"] and r.get("diff") is not None else ""]
        for k, t in enumerate(lines):
            if t:
                org = (x, y + h + int((k + 1) * 26 * fs))
                cv2.putText(out, t, org, cv2.FONT_HERSHEY_SIMPLEX, fs, (0, 0, 0), int(4 * fs) + 2)
                cv2.putText(out, t, org, cv2.FONT_HERSHEY_SIMPLEX, fs, c, int(2 * fs) + 1)
    imwrite(path, out)


def write_csv(rows, path):
    keys = ["det", "status", "case", "shade", "file", "nest_id", "part_id", "diff", "margin", "note"]
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


MAT_W, MAT_H = 457.2, 609.6   # default mat: 18 x 24 in poster, a standard US print-shop size
QUIET_MM = 4.0                 # white border around each marker


def _pdf(path, w_mm, h_mm, content):
    """Write a one-page vector PDF. `content` draws in millimetres with the origin at the
    top-left (y down). Vector output prints at exact size when printed at 100% / Actual size."""
    k = 72 / 25.4
    stream = f"{k:.5f} 0 0 {-k:.5f} 0 {h_mm * k:.3f} cm\n{content}".encode("cp1252")
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {w_mm * k:.3f} {h_mm * k:.3f}] "
             f"/Resources << /Font << /F1 4 0 R /F2 6 0 R >> >> /Contents 5 0 R >>").encode(),
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"]
    out, offsets = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"), []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    Path(path).write_bytes(bytes(out))


def _txt(x, y, pt, text, bold=False, gray=0.0):
    """Text with its baseline at (x, y) mm; size in points (the page is drawn in mm)."""
    t = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    return f"BT /{'F2' if bold else 'F1'} {pt * 25.4 / 72:.3f} Tf {gray:.2f} g 1 0 0 -1 {x:.2f} {y:.2f} Tm ({t}) Tj ET\n"


def _marker_ops(i, x, y, size, quiet=QUIET_MM):
    """Marker i with its top-left corner at (x, y) mm: white border, black square, white cells."""
    bits = cv2.aruco.generateImageMarker(cv2.aruco.getPredefinedDictionary(ARUCO_DICT), i, 6)  # 1 px per cell
    c = size / 6
    ops = [f"1 g {x - quiet:.3f} {y - quiet:.3f} {size + 2 * quiet:.3f} {size + 2 * quiet:.3f} re f",
           f"0 g {x:.3f} {y:.3f} {size:.3f} {size:.3f} re f", "1 g"]
    for r in range(6):
        for col in range(6):
            if bits[r, col] > 127:
                ops.append(f"{x + col * c:.3f} {y + r * c:.3f} {c:.3f} {c:.3f} re f")
    return "\n".join(ops) + "\n"


def mat_pdf(path, mat_w=MAT_W, mat_h=MAT_H, marker=30.0, margin=12.0):
    """Full sorting mat to print at a print shop: matte black field, markers 0-3 in the corners."""
    ops = [f"0.08 g 0 0 {mat_w:.3f} {mat_h:.3f} re f\n"]  # rich black prints flatter than 100% K on matte stock
    for i, r in mat_marker_corners_mm(mat_w, mat_h, marker, margin).items():
        ops.append(_marker_ops(i, float(r[0][0]), float(r[0][1]), marker))
    note = (f"Crown Matcher sorting mat  {mat_w:g} x {mat_h:g} mm.  Print at 100% (Actual size) on matte paper.  "
            f"Each marker must measure exactly {marker:g} mm.")
    ops.append(_txt(margin + marker + QUIET_MM + 6, margin + 5, 7.5, note, gray=0.28))
    _pdf(path, mat_w, mat_h, "".join(ops))


def marker_sheet_pdf(path, marker=30.0, page_w=215.9, page_h=279.4, board_inset=12.0):
    """The four markers on one Letter page, to cut out and stick near the corners of a board."""
    q, inset = QUIET_MM, 22.0
    spots = {0: (inset, 52), 1: (page_w - inset - marker, 52),
             2: (page_w - inset - marker, page_h - inset - marker - 8), 3: (inset, page_h - inset - marker - 8)}
    names = {0: "Top left", 1: "Top right", 2: "Bottom right", 3: "Bottom left"}
    ops = [_txt(inset, 18, 13, "Crown Matcher markers", bold=True),
           _txt(inset, 25, 8.5, "Print at 100% (Actual size), not Fit to page. Check both bars with a ruler.")]
    bx, by = (page_w - 100) / 2, 33.0  # 100 mm bar with 10 mm ticks
    ops.append(f"0 g {bx:.2f} {by:.2f} 100 0.5 re f\n")
    for t in range(11):
        h = 3.5 if t % 5 == 0 else 2
        ops.append(f"{bx + t * 10 - 0.2:.2f} {by - h:.2f} 0.4 {h:.2f} re f\n")
    ops.append(_txt(bx + 101.5, by + 1, 7, "100 mm"))
    ix, iy = (page_w - 101.6) / 2, 41.0  # 4 inch bar with 1/2 inch ticks
    ops.append(f"0 g {ix:.2f} {iy:.2f} 101.6 0.5 re f\n")
    for t in range(9):
        h = 3.5 if t % 2 == 0 else 2
        ops.append(f"{ix + t * 12.7 - 0.2:.2f} {iy - h:.2f} 0.4 {h:.2f} re f\n")
    ops.append(_txt(ix + 103.1, iy + 1, 7, "4 in"))
    outline = marker + 2 * q
    for i, (x, y) in spots.items():
        ops.append(_marker_ops(i, x, y, marker))
        ops.append(f"0.55 G 0.25 w [1.5 1.2] 0 d {x - q:.2f} {y - q:.2f} {outline:.2f} {outline:.2f} re S [] 0 d\n")
        ops.append(_txt(x - q, y + marker + q + 5, 8, f"{names[i]}  (marker {i})", bold=True))
    steps = [
        "1.  CUT ALONG THE DASHED LINE around each marker - not along the black square. The white border",
        "     between the black square and the dashed line must stay on. Don't use markers on the uncut sheet.",
        "2.  Photo mode: stick all four near the matching corners of the board, the same way up as on this sheet.",
        "     Live and training mode need only ONE marker (any of the four), flat in a corner of the camera's view.",
        "     Exact positions don't matter: the program works out where they are.",
        f"3.  Measure one marker across its dashed outline. It should be {outline:g} mm ({outline / 25.4:.2f} in).",
        "     If it isn't, enter what you measured in Crown Matcher under Advanced, Printed marker.",
        "Keep the markers flat and clean. A bent or scuffed marker may not be read.",
    ]
    ty = 116
    for k, line in enumerate(steps):
        ops.append(_txt(inset + 4, ty + k * 5.6 + (3 if k == len(steps) - 1 else 0), 9, line,
                        gray=0.35 if k == len(steps) - 1 else 0.0))
    _pdf(path, page_w, page_h, "".join(ops))


def make_mat(path, mat_w, mat_h, marker, margin, dpi=200):
    """Printable sorting mat. A .pdf path gives an exact-size vector file (recommended);
    any other extension gives a raster image at `dpi`."""
    if str(path).lower().endswith(".pdf"):
        mat_pdf(path, mat_w, mat_h, marker, margin)
        print(f"wrote {path}: print at 100% (Actual size) on matte paper, {mat_w:g} x {mat_h:g} mm")
        return
    ppm = dpi / 25.4
    img = np.full((int(mat_h * ppm), int(mat_w * ppm)), 25, np.uint8)
    d = cv2.aruco.getPredefinedDictionary(ARUCO_DICT)
    for i, r in mat_marker_corners_mm(mat_w, mat_h, marker, margin).items():
        x0, y0 = (r[0] * ppm).astype(int)
        s = int(marker * ppm)
        q = int(QUIET_MM * ppm)
        img[y0 - q:y0 + s + q, x0 - q:x0 + s + q] = 255
        img[y0:y0 + s, x0:x0 + s] = cv2.aruco.generateImageMarker(d, i, s)
    imwrite(path, img)
    print(f"wrote {path}: print at 100% scale on matte stock ({mat_w}x{mat_h} mm @ {dpi} dpi)")


# ---------------------------------------------------------------- CLI
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("match", "make-mat"):
        p = sub.add_parser(name)
        p.add_argument("--mat-w", type=float, default=MAT_W, help="mat width mm (default 18 x 24 in poster)")
        p.add_argument("--mat-h", type=float, default=MAT_H)
        p.add_argument("--marker", type=float, default=30.0, help="marker side mm")
        p.add_argument("--margin", type=float, default=12.0, help="marker distance from mat edge mm")
    m = sub.choices["match"]
    m.add_argument("photo")
    m.add_argument("stl_dir", help="folder with this batch's STL files")
    m.add_argument("--out", default="match_out")
    m.add_argument("--px-per-mm", type=float, help="skip ArUco rectification; photo already top-down at this scale")
    m.add_argument("--shade-refs", help="JSON {shade: [L,a,b]} measured under this camera/lighting")
    m.add_argument("--board-size", action="store_true", help="use --mat-w/--mat-h instead of measuring the board")
    m.add_argument("--texture-mm", type=float, default=0.3,
                   help="background texture scale to suppress; 1.5 for a carbon-fibre board")
    m.add_argument("--ok-diff", type=float, default=0.16, help="max outline difference (mm) to auto-accept")
    m.add_argument("--ok-margin", type=float, default=0.04, help="min lead (mm) over the next-best case to auto-accept")
    sub.choices["make-mat"].add_argument("--path", default="sorting_mat.pdf")
    a = ap.parse_args()

    if a.cmd == "make-mat":
        make_mat(a.path, a.mat_w, a.mat_h, a.marker, a.margin)
        return

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    print("loading STL library ...")
    lib = build_library(a.stl_dir)
    print(f"  {len(lib)} candidate parts")
    refs = json.loads(Path(a.shade_refs).read_text()) if a.shade_refs else None
    res = analyse(imread(a.photo), lib, board_mm=(a.mat_w, a.mat_h) if a.board_size else None,
                  marker=a.marker, margin=a.margin, px_per_mm=a.px_per_mm, use_color=bool(refs), refs=refs,
                  ok_diff=a.ok_diff, ok_margin=a.ok_margin)
    img, dets, rows, learned = res["rect"], res["dets"], res["rows"], res["learned"]
    if learned:
        (out / "shade_refs_learned.json").write_text(json.dumps(learned, indent=1))
    annotate(img, dets, rows, out / "annotated.jpg")
    write_csv(rows, out / "matches.csv")
    n_ok = sum(r["status"] == "OK" for r in rows)
    print(f"  {n_ok} OK, {sum(r['status'] == 'REVIEW' for r in rows)} REVIEW, "
          f"{sum(r['status'] == 'UNMATCHED' for r in rows)} UNMATCHED -> {out}/")


if __name__ == "__main__":
    main()
