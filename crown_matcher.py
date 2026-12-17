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
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
from scipy.optimize import linear_sum_assignment
from scipy.spatial import ConvexHull

PPM = 10.0  # working resolution, pixels per millimetre

# ---------------------------------------------------------------- filenames
CASE_RE = re.compile(r"(?<!\d)(\d{7})(?!\d)")


def parse_filename(name: str):
    """Lab file names: the shade is everything before the first space, the case number is the
    7-digit number, and a small number between them (if any) tells units of one case apart.
    'OM1 2 1927722.stl' -> ('OM1', '1927722', 2). Returns None when there is no case number."""
    stem = re.sub(r"\s+", " ", Path(name).stem.strip())
    m = CASE_RE.search(stem)
    if not m:
        return None
    first = stem.split(" ", 1)[0]
    shade = first.upper() if " " in stem and m.start() >= len(first) else ""
    between = stem[len(first):m.start()].split() if shade else []
    unit = int(between[0]) if len(between) == 1 and between[0].isdigit() and len(between[0]) <= 2 else 1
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


def stable_poses(tris, min_prob=0.02, max_poses=8):
    """Rotations (3x3) that put the part on a stable resting facet, with a rough
    probability (solid angle of the facet seen from the centre of mass)."""
    pts = np.unique(tris.reshape(-1, 3).round(4), axis=0)
    hull = ConvexHull(pts)
    com = mass_center(tris)
    eq, simp = hull.equations, hull.simplices
    tri_pts = pts[simp]
    areas = 0.5 * np.linalg.norm(np.cross(tri_pts[:, 1] - tri_pts[:, 0], tri_pts[:, 2] - tri_pts[:, 0]), axis=1)
    group = np.full(len(eq), -1)
    poses = []
    for i in np.argsort(-areas):  # merge coplanar hull triangles into facets
        if group[i] >= 0:
            continue
        same = (group < 0) & (eq[:, :3] @ eq[i, :3] > 0.9995) & (np.abs(eq[:, 3] - eq[i, 3]) < 0.02)
        group[same] = i
        idx = np.where(same)[0]
        n = eq[i, :3]
        p = com - (n @ com + eq[i, 3]) * n  # centre of mass projected onto facet plane
        # stable if the projection falls inside the facet (support polygon)
        inside = False
        for t in tri_pts[idx]:
            v0, v1, v2 = t[1] - t[0], t[2] - t[0], p - t[0]
            d00, d01, d11, d20, d21 = v0 @ v0, v0 @ v1, v1 @ v1, v2 @ v0, v2 @ v1
            den = d00 * d11 - d01 * d01
            if den <= 0:
                continue
            v = (d11 * d20 - d01 * d21) / den
            w = (d00 * d21 - d01 * d20) / den
            if v >= -1e-6 and w >= -1e-6 and v + w <= 1 + 1e-6:
                inside = True
                break
        if not inside:
            continue
        t = tri_pts[idx] - com
        prob = _solid_angle(t[:, 0], t[:, 1], t[:, 2]).sum() / (4 * np.pi)
        poses.append((prob, rot_a_to_b(n, np.array([0.0, 0.0, -1.0]))))
    poses.sort(key=lambda x: -x[0])
    total = sum(p for p, _ in poses) or 1.0
    poses = [(p / total, R) for p, R in poses]
    keep = [x for x in poses if x[0] >= min_prob][:max_poses]
    return keep or poses[:1]


def render_silhouette(tris_rot, ppm=PPM, pad=3):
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
@dataclass
class Shape:
    canon: np.ndarray  # binary mask at PPM/2, centroid at centre, principal axis horizontal
    area: float        # mm^2
    length: float      # mm, along principal axis
    width: float       # mm
    elong: float       # length / width


def make_shape(mask, ppm=PPM) -> Shape:
    m = (mask > 0).astype(np.uint8)
    mom = cv2.moments(m, binaryImage=True)
    cx, cy = mom["m10"] / mom["m00"], mom["m01"] / mom["m00"]
    mu20, mu02, mu11 = mom["mu20"], mom["mu02"], mom["mu11"]
    ang = 0.5 * np.degrees(np.arctan2(2 * mu11, mu20 - mu02))
    side = int(np.ceil(np.hypot(*m.shape))) + 4
    M = cv2.getRotationMatrix2D((cx, cy), ang, 1.0)
    M[:, 2] += (side / 2 - cx, side / 2 - cy)
    canon = cv2.warpAffine(m, M, (side, side), flags=cv2.INTER_NEAREST)
    ys, xs = np.nonzero(canon)
    length = (xs.max() - xs.min() + 1) / ppm
    width = (ys.max() - ys.min() + 1) / ppm
    small = cv2.resize(canon * 255, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA) > 127
    return Shape(small.astype(np.uint8), mom["m00"] / ppm**2, length, width, length / max(width, 1e-6))


def _pad_to(m, side):
    h, w = m.shape
    out = np.zeros((side, side), np.uint8)
    y0, x0 = (side - h) // 2, (side - w) // 2
    out[y0:y0 + h, x0:x0 + w] = m
    return out


def best_iou(a: Shape, b: Shape):
    """Max IoU over in-plane rotations (and small shifts). Mirroring is NOT allowed."""
    side = max(a.canon.shape[0], b.canon.shape[0])
    A, B = _pad_to(a.canon, side), _pad_to(b.canon, side)
    if min(a.elong, b.elong) < 1.15:  # near-round: principal axis is unreliable
        angles = np.arange(0, 360, 5.0)
    else:
        base = np.arange(-15, 16, 3.0)
        angles = np.concatenate([base, base + 180])
    c = (side / 2, side / 2)
    Ab = A > 0
    asum = Ab.sum()
    best = 0.0
    for ang in angles:
        R = cv2.warpAffine(B, cv2.getRotationMatrix2D(c, ang, 1.0), (side, side), flags=cv2.INTER_NEAREST) > 0
        for dx, dy in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)):
            Rs = np.roll(R, (dy, dx), axis=(0, 1)) if (dx or dy) else R  # tiny arrays: roll is fine
            inter = np.count_nonzero(Ab & Rs)
            iou = inter / (asum + np.count_nonzero(Rs) - inter)
            if iou > best:
                best = iou
    return best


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


def _silhouettes(path, cache_dir):
    """Outlines of every resting pose, cached by file name, size and date. A moved file keeps all
    three, so moving it between folders doesn't cost a re-read."""
    st = Path(path).stat()
    key = hashlib.sha1(f"{Path(path).name.lower()}|{st.st_size}|{int(st.st_mtime)}|v2".encode()).hexdigest()[:16]
    cpath = cache_dir / f"{key}.npz"
    if cpath.exists():
        z = np.load(cpath, allow_pickle=True)
        return list(z["masks"]), list(z["probs"])
    tris = load_stl(path)
    poses = stable_poses(tris)
    masks = [render_silhouette(tris @ R.T) for _, R in poses]
    probs = [pr for pr, _ in poses]
    arr = np.empty(len(masks), dtype=object)
    arr[:] = masks
    np.savez_compressed(cpath, masks=arr, probs=np.array(probs))
    return masks, probs


def list_stl_files(folder, day, days_back=1):
    """STL files saved on `day` or the `days_back` days before it (by file date), found without
    opening any file. Subfolders are searched, but a subfolder that hasn't changed since before
    the window can't have received those files, so it isn't entered - this keeps a folder with
    thousands of older STLs fast."""
    import datetime as _dt
    start = _dt.datetime.combine(day - _dt.timedelta(days=days_back), _dt.time.min).timestamp()
    end = _dt.datetime.combine(day + _dt.timedelta(days=1), _dt.time.min).timestamp()
    found, stack = [], [str(folder)]
    while stack:
        d = stack.pop()
        try:
            it = os.scandir(d)
        except OSError:
            continue
        with it:
            for e in it:
                try:
                    if e.is_dir(follow_symlinks=False):
                        if e.stat(follow_symlinks=False).st_mtime >= start and not e.name.startswith((".", "$")):
                            stack.append(e.path)
                    elif e.name.lower().endswith(".stl"):
                        if start <= e.stat(follow_symlinks=False).st_mtime < end:
                            found.append(Path(e.path))
                except OSError:
                    continue
    return sorted(found)


def build_library(stl_dir, cache_dir=None, recursive=False, progress=None, files=None):
    """Candidates for one oven run: `files` if given (the day window), else a batch.json in
    stl_dir (one candidate per part listed in the nesting reports, shade taken from the puck,
    STL paths may be absolute), else every *.stl in stl_dir."""
    stl_dir = Path(stl_dir)
    cache_dir = Path(cache_dir or stl_dir / ".silhouette_cache")
    cache_dir.mkdir(parents=True, exist_ok=True)
    manifest = stl_dir / "batch.json"
    if files is not None:
        entries = []
        for p in files:
            meta = parse_filename(p.name)
            if meta is None:
                print(f"  ! skipping {p.name}: no 7-digit case number in the name")
                continue
            entries.append((p, p.name, *meta, "", ""))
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
    lib = []
    for k, (path, fname, shade, case, unit, nest_id, part_id) in enumerate(entries):
        if progress:
            progress(k, len(entries))
        masks, probs = _silhouettes(path, cache_dir)
        c = Candidate(fname, shade.upper(), case, unit, nest_id, part_id)
        c.poses = [(pr, make_shape(m)) for pr, m in zip(probs, masks)]
        lib.append(c)
    return lib


# ---------------------------------------------------------------- photo side
ARUCO_DICT = cv2.aruco.DICT_4X4_50


def mat_marker_corners_mm(mat_w, mat_h, marker, margin):
    """Expected TL,TR,BR,BL corners (mm) of markers 0..3 at the mat's corners."""
    origins = {0: (margin, margin), 1: (mat_w - margin - marker, margin),
               2: (mat_w - margin - marker, mat_h - margin - marker), 3: (margin, mat_h - margin - marker)}
    return {i: np.array([[x, y], [x + marker, y], [x + marker, y + marker], [x, y + marker]], np.float32)
            for i, (x, y) in origins.items()}


def rectify(img, mat_w, mat_h, marker, margin, ppm=PPM):
    det = cv2.aruco.ArucoDetector(cv2.aruco.getPredefinedDictionary(ARUCO_DICT), cv2.aruco.DetectorParameters())
    corners, ids, _ = det.detectMarkers(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY))
    if ids is None:
        raise RuntimeError("No ArUco markers found - check lighting/focus, or pass --px-per-mm")
    ref = mat_marker_corners_mm(mat_w, mat_h, marker, margin)
    src, dst = [], []
    for c, i in zip(corners, ids.ravel()):
        if int(i) in ref:
            src.append(c.reshape(4, 2))
            dst.append(ref[int(i)] * ppm)
    if len(src) < 2:
        raise RuntimeError(f"Need at least 2 of markers 0-3, found {sorted(ids.ravel().tolist())}")
    # RANSAC only to drop a marker that is clearly wrong (1.5 mm); then all good corners are fitted
    H, _ = cv2.findHomography(np.concatenate(src), np.concatenate(dst), cv2.RANSAC, 1.5 * ppm)
    out = cv2.warpPerspective(img, H, (int(mat_w * ppm), int(mat_h * ppm)))
    keepout = np.zeros(out.shape[:2], np.uint8)  # blank out marker areas
    for r in ref.values():
        x0, y0 = ((r[0] - QUIET_MM - 2) * ppm).astype(int)
        x1, y1 = ((r[2] + QUIET_MM + 2) * ppm).astype(int)
        keepout[max(y0, 0):y1, max(x0, 0):x1] = 255
    return out, keepout


def segment(img, ppm=PPM, keepout=None, min_area_mm2=8.0, texture_mm=0.3):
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
    raw = cv2.addWeighted(cv2.subtract(L, bg), 1.0, warm(b), 2.5, 0)
    fine = np.where(raw >= t, 255, 0).astype(np.uint8)
    mask = cv2.bitwise_and(fine, cv2.dilate(coarse, disk(r_tex // 2 + 2)))
    mask = cv2.bitwise_or(mask, coarse)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, disk(2))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, disk(max(1, int(0.4 * ppm))))
    if keepout is not None:
        mask[keepout > 0] = 0
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    return [c for c in cnts if cv2.contourArea(c) / ppm**2 >= min_area_mm2]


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


def detect(img, ppm=PPM, keepout=None, texture_mm=0.3):
    cnts = segment(img, ppm, keepout, texture_mm=texture_mm)
    row_h = 15 * ppm  # sort into reading order (rows, then columns)
    cnts.sort(key=lambda c: (int(cv2.boundingRect(c)[1] // row_h), cv2.boundingRect(c)[0]))
    lab_img = cv2.cvtColor(img.astype(np.float32) / 255.0, cv2.COLOR_BGR2LAB)
    dets = []
    for i, c in enumerate(cnts):
        x, y, w, h = cv2.boundingRect(c)
        local = np.zeros((h + 6, w + 6), np.uint8)
        cv2.drawContours(local, [c - [x - 3, y - 3]], -1, 255, -1)
        dets.append(Detection(i + 1, c, make_shape(local, ppm), measure_color(lab_img, c, ppm)))
    return dets


# ---------------------------------------------------------------- matching
def shape_scores(dets, lib, area_tol=0.30, len_tol_mm=2.5):
    """IoU[det, cand] = best IoU over the candidate's resting poses (0 if gated out)."""
    S = np.zeros((len(dets), len(lib)))
    for i, d in enumerate(dets):
        for j, c in enumerate(lib):
            best = 0.0
            for _, s in c.poses:
                ratio = d.shape.area / s.area
                if not (1 - area_tol <= ratio <= 1 / (1 - area_tol)):
                    continue
                if abs(d.shape.length - s.length) > len_tol_mm:
                    continue
                best = max(best, best_iou(d.shape, s))
            S[i, j] = best
    return S


def color_costs(dets, lib, refs, de_scale=10.0):
    C = np.zeros((len(dets), len(lib)))
    for i, d in enumerate(dets):
        for j, c in enumerate(lib):
            if d.lab is not None and c.shade in refs:
                C[i, j] = min(np.linalg.norm(d.lab - np.asarray(refs[c.shade])) / de_scale, 1.0)
    return C


def assign(dets, lib, S, Ccol, w_color, unmatched_cost=0.45):
    cost = (1.0 - S) + w_color * Ccol
    cost[S <= 0] = 10.0
    nd = len(dets)
    full = np.hstack([cost, np.full((nd, nd), unmatched_cost)])  # dummy "no match" columns
    rows, cols = linear_sum_assignment(full)
    out = {}
    for r, c in zip(rows, cols):
        if c >= len(lib):
            out[r] = None
            continue
        # margin vs the best alternative with a DIFFERENT case number
        # (confusing two units of the same case is harmless for sorting)
        case = lib[c].case
        alt_row = [cost[r, k] for k in range(len(lib)) if lib[k].case != case]
        alt_col = [cost[k, c] for k in range(nd) if k != r]
        alt = min(alt_row + alt_col + [unmatched_cost])
        out[r] = (c, cost[r, c], alt - cost[r, c])
    return out


def learn_shade_refs(dets, lib, result, S, min_iou=0.85, min_margin=0.06):
    groups = {}
    for r, res in result.items():
        if res is None or dets[r].lab is None:
            continue
        c, _, margin = res
        if S[r, c] >= min_iou and margin >= min_margin:
            groups.setdefault(lib[c].shade, []).append(dets[r].lab)
    return {k: np.median(v, axis=0).tolist() for k, v in groups.items()}


def _cand_info(lib, c, iou):
    k = lib[c]
    return dict(cand=int(c), case=k.case, shade=k.shade, file=k.file, nest_id=k.nest_id,
                part_id=k.part_id, iou=round(float(iou), 3))


def run_matching(dets, lib, refs=None, w_color=0.25, ok_iou=0.80, ok_margin=0.04, use_color=True, n_alts=4):
    """Shape matching (+ optional shade). Each row carries the top alternatives so a
    reviewer can pick the right case when the match is not auto-accepted."""
    S = shape_scores(dets, lib)
    learned = {}
    if use_color and not refs:  # pass 1 shape-only, then learn shade colours from confident matches
        first = assign(dets, lib, S, np.zeros_like(S), 0.0)
        learned = learn_shade_refs(dets, lib, first, S)
        refs = learned
    Ccol = color_costs(dets, lib, refs or {}) if use_color else np.zeros_like(S)
    wc = w_color if use_color else 0.0
    result = assign(dets, lib, S, Ccol, wc)
    cost = (1.0 - S) + wc * Ccol
    rows = []
    for r, d in enumerate(dets):
        order = [int(c) for c in np.argsort(cost[r]) if S[r, c] > 0][:n_alts]
        alts = [_cand_info(lib, c, S[r, c]) for c in order]
        res = result.get(r)
        if res is None:
            rows.append(dict(det=d.idx, status="UNMATCHED", case="", shade="", file="", nest_id="", part_id="",
                             iou=0, margin=0, cand=None, alts=alts))
            continue
        c, _, margin = res
        ok = S[r, c] >= ok_iou and margin >= ok_margin
        rows.append(dict(_cand_info(lib, c, S[r, c]), det=d.idx, status="OK" if ok else "REVIEW",
                         margin=round(float(margin), 3), alts=alts))
    return rows, S, learned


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
                             iou=0, margin=0, cand=None, alts=[]))
            continue
        cands = [j for j, c in enumerate(lib) if c.shade == best]
        alts = [_cand_info(lib, j, 0) for j in cands]
        rows.append(dict(det=d.idx, status="SHADE GROUP", case="", shade=best, file="", nest_id="", part_id="",
                         iou=0, margin=round(de, 1), cand=None, alts=alts))
    return rows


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
        lines = [f"#{d.idx} {r['case'] or '?'}", f"{r['shade']} {r['iou']:.2f}" if r["case"] else ""]
        for k, t in enumerate(lines):
            if t:
                org = (x, y + h + int((k + 1) * 26 * fs))
                cv2.putText(out, t, org, cv2.FONT_HERSHEY_SIMPLEX, fs, (0, 0, 0), int(4 * fs) + 2)
                cv2.putText(out, t, org, cv2.FONT_HERSHEY_SIMPLEX, fs, c, int(2 * fs) + 1)
    imwrite(path, out)


def write_csv(rows, path):
    keys = ["det", "status", "case", "shade", "file", "nest_id", "part_id", "iou", "margin"]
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
    """The four markers on one Letter page, to cut out and stick on your own matte black board."""
    q, inset = QUIET_MM, 22.0
    spots = {0: (inset, 48), 1: (page_w - inset - marker, 48),
             2: (page_w - inset - marker, page_h - inset - marker - 8), 3: (inset, page_h - inset - marker - 8)}
    names = {0: "Top left", 1: "Top right", 2: "Bottom right", 3: "Bottom left"}
    ops = [_txt(inset, 18, 13, "Crown Matcher markers", bold=True),
           _txt(inset, 25, 8.5, "Print at 100% (Actual size), not Fit to page. Check the bar below measures 100 mm.")]
    bx, by = (page_w - 100) / 2, 34.0  # 100 mm scale bar with 10 mm ticks
    ops.append(f"0 g {bx:.2f} {by:.2f} 100 0.5 re f\n")
    for t in range(11):
        h = 3.5 if t % 5 == 0 else 2
        ops.append(f"{bx + t * 10 - 0.2:.2f} {by - h:.2f} 0.4 {h:.2f} re f\n")
    ops.append(_txt(bx + 101.5, by + 1, 7, "100 mm"))
    for i, (x, y) in spots.items():
        ops.append(_marker_ops(i, x, y, marker))
        # dashed cut line on the outer edge of the white border
        ops.append(f"0.55 G 0.25 w [1.5 1.2] 0 d {x - q:.2f} {y - q:.2f} {marker + 2 * q:.2f} {marker + 2 * q:.2f} re S [] 0 d\n")
        ops.append(_txt(x - q, y + marker + q + 5, 8, f"{names[i]}  (marker {i})", bold=True))
    steps = [
        "1.  Cut out each marker along the dashed line, keeping its white border. Don't cut into the black.",
        "2.  Stick each one in the same corner of a matte black board, the same way up as on this sheet.",
        f"3.  Place them so the outer edge of each black square is {board_inset:g} mm in from the board edges.",
        "4.  Measure the board's width and height in mm.",
        "5.  In Crown Matcher, open Advanced and enter the Board width and Board height,",
        f"     Marker size = {marker:g}, Marker inset = {board_inset:g}.",
        "Keep the markers flat and clean. A bent or scuffed marker may not be read.",
    ]
    ty = 112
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
    m.add_argument("--texture-mm", type=float, default=0.3,
                   help="background texture scale to suppress; 1.5 for a carbon-fibre board")
    m.add_argument("--ok-iou", type=float, default=0.80, help="min silhouette IoU to auto-accept")
    m.add_argument("--ok-margin", type=float, default=0.04, help="min lead over next-best case to auto-accept")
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
    img = imread(a.photo)
    if a.px_per_mm:
        s = PPM / a.px_per_mm
        img, keepout = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC), None
    else:
        img, keepout = rectify(img, a.mat_w, a.mat_h, a.marker, a.margin)
    dets = detect(img, PPM, keepout, a.texture_mm)
    print(f"  {len(dets)} restorations detected in photo")
    refs = json.loads(Path(a.shade_refs).read_text()) if a.shade_refs else None
    rows, _, learned = run_matching(dets, lib, refs, ok_iou=a.ok_iou, ok_margin=a.ok_margin)
    if learned:
        (out / "shade_refs_learned.json").write_text(json.dumps(learned, indent=1))
    annotate(img, dets, rows, out / "annotated.jpg")
    write_csv(rows, out / "matches.csv")
    n_ok = sum(r["status"] == "OK" for r in rows)
    print(f"  {n_ok} OK, {sum(r['status'] == 'REVIEW' for r in rows)} REVIEW, "
          f"{sum(r['status'] == 'UNMATCHED' for r in rows)} UNMATCHED -> {out}/")


if __name__ == "__main__":
    main()
