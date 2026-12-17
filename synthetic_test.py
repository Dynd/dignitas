#!/usr/bin/env python3
"""
End-to-end sanity test with synthetic data (no real STLs needed).

Generates crown- and bridge-like closed meshes with realistic dimensions, names them
like the lab's files ("A2 1929615.stl", "OM1 2 1927722.stl"), drops them onto a
simulated sorting mat in random stable poses / rotations, fakes a slightly tilted
phone photo (perspective, blur, glare gradient, noise, JPEG), then runs the matcher
and scores it against ground truth.

    python synthetic_test.py --n 60 --seed 1
"""
import argparse
import struct
import sys
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import crown_matcher as cm  # noqa: E402

SHADE_BGR = {  # rough sintered-zirconia colours under neutral light
    "OM1": (236, 240, 241), "B1": (214, 228, 236), "A1": (192, 214, 230), "A2": (168, 201, 226),
    "B2": (160, 203, 224), "A3": (146, 186, 221), "C2": (168, 190, 206), "D2": (178, 196, 210),
    "C3": (140, 170, 196), "A3.5": (128, 172, 214),
}
TOOTH_DIMS = {  # (MD, BL, height) ranges in mm
    "molar": ((9.5, 11.8), (9.3, 11.2), (6.5, 8.0)),
    "premolar": ((6.6, 7.6), (7.8, 9.2), (7.0, 8.5)),
    "anterior": ((5.2, 8.8), (5.8, 7.2), (8.5, 10.5)),
}


def uv_sphere(nu=56, nv=28):
    th = np.linspace(0, 2 * np.pi, nu, endpoint=False)
    ph = np.linspace(0, np.pi, nv + 1)[1:-1]
    T, P = np.meshgrid(th, ph)
    verts = [np.stack([T.ravel(), P.ravel()], 1)]
    tris = []
    idx = lambda i, j: i * nu + (j % nu)
    for i in range(nv - 2):
        for j in range(nu):
            tris += [(idx(i, j), idx(i + 1, j), idx(i + 1, j + 1)), (idx(i, j), idx(i + 1, j + 1), idx(i, j + 1))]
    top, bot = len(ph) * nu, len(ph) * nu + 1
    for j in range(nu):
        tris.append((top, idx(0, j + 1), idx(0, j)))
        tris.append((bot, idx(nv - 2, j), idx(nv - 2, j + 1)))
    angles = np.vstack(verts + [[0, 0], [0, np.pi]])
    return angles, np.array(tris)


def make_mesh(rng, kind):
    ang, F = uv_sphere()
    th, ph = ang[:, 0], ang[:, 1]
    r = 1 + 0.06 * rng.standard_normal() * np.cos(2 * th + rng.uniform(0, 6)) * np.sin(ph) \
          + 0.05 * rng.standard_normal() * np.cos(3 * th + rng.uniform(0, 6)) * np.sin(ph) \
          + 0.04 * rng.standard_normal() * np.cos(5 * th + rng.uniform(0, 6)) * np.sin(ph) ** 2
    x, y, z = r * np.cos(th) * np.sin(ph), r * np.sin(th) * np.sin(ph), r * np.cos(ph)
    if kind.startswith("bridge"):
        n = int(kind[-1])
        md, bl, h = rng.uniform(8, 11) * n, rng.uniform(8.5, 10.5), rng.uniform(7, 8.5)
        u = (x + 1) / 2
        waist = 0.6 + 0.4 * np.abs(np.sin(np.pi * n * u)) ** 0.7
        waist[(u < 0.5 / n) | (u > 1 - 0.5 / n)] = 1.0  # only pinch between units
        X, Y, Z = x * md / 2, y * bl / 2 * waist, z * h / 2 * waist
        Y = Y + rng.uniform(-0.012, 0.012) * X ** 2  # slight arch curvature
    else:
        (a0, a1), (b0, b1), (h0, h1) = TOOTH_DIMS[kind]
        X, Y, Z = x * rng.uniform(a0, a1) / 2, y * rng.uniform(b0, b1) / 2, z * rng.uniform(h0, h1) / 2
        if kind == "anterior":  # taper toward the incisal edge
            Y = Y * (1 - 0.45 * (Z / Z.max()).clip(0))
    Z = np.maximum(Z, -0.55 * np.abs(Z).max())  # flat margin plane -> realistic resting facet
    V = np.stack([X, Y, Z], 1)
    return V[F]


def write_stl(path, tris):
    tris = tris.astype(np.float32)
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-12
    with open(path, "wb") as f:
        f.write(b"synthetic".ljust(80, b" "))
        f.write(struct.pack("<I", len(tris)))
        rec = np.zeros(len(tris), np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]))
        rec["n"], rec["v"] = n, tris
        f.write(rec.tobytes())


def place(canvas, mask, color, cx, cy, rng):
    h, w = mask.shape
    dist = cv2.distanceTransform((mask > 0).astype(np.uint8), cv2.DIST_L2, 5)
    shade = 0.78 + 0.22 * np.clip(dist / (dist.max() + 1e-6), 0, 1) ** 0.5  # darker toward edges
    spec = np.zeros_like(dist)
    sy, sx = rng.integers(0, h), rng.integers(0, w)
    cv2.circle(spec, (int(sx), int(sy)), max(2, w // 10), 1.0, -1)
    spec = cv2.GaussianBlur(spec, (0, 0), 3) * (mask > 0)
    patch = np.array(color, np.float32)[None, None, :] * shade[..., None]
    patch = patch + 60 * spec[..., None] + rng.normal(0, 4, patch.shape)
    y0, x0 = int(cy - h / 2), int(cx - w / 2)
    region = canvas[y0:y0 + h, x0:x0 + w]
    m = (mask > 0)[..., None]
    canvas[y0:y0 + h, x0:x0 + w] = np.where(m, np.clip(patch, 0, 255), region)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=60, help="parts on the mat")
    ap.add_argument("--extra", type=int, default=6, help="extra STLs in the batch that are NOT on the mat")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", default="synthetic_run")
    ap.add_argument("--shade", action="store_true", help="also use shade matching (experimental in the app)")
    ap.add_argument("--auto-board", action="store_true", help="measure the board from the markers (as the app does)")
    a = ap.parse_args()
    rng = np.random.default_rng(a.seed)
    out = Path(a.out)
    stl_dir = out / "stls"
    stl_dir.mkdir(parents=True, exist_ok=True)
    for f in stl_dir.glob("*.stl"):
        f.unlink()

    kinds = rng.choice(["molar"] * 9 + ["premolar"] * 5 + ["anterior"] * 4 + ["bridge2", "bridge3", "bridge4"],
                       a.n + a.extra)
    shades = list(SHADE_BGR)
    parts, used_cases = [], set()
    for k, kind in enumerate(kinds):
        case = str(rng.integers(1925000, 1930000))
        while case in used_cases:
            case = str(rng.integers(1925000, 1930000))
        used_cases.add(case)
        shade = shades[rng.integers(0, len(shades))]
        fname = f"{shade} {case}.stl" if rng.random() > 0.15 else f"{shade} 1 {case}.stl"
        tris = make_mesh(rng, kind)
        write_stl(stl_dir / fname, tris)
        parts.append((fname, shade, case, kind, tris))

    # ---- simulated photo of the mat at camera resolution (~7 px/mm)
    W, H, MK, MG = 420.0, 594.0, 30.0, 12.0
    cam_ppm = 7.0
    canvas = np.full((int(H * cam_ppm), int(W * cam_ppm), 3), 28, np.float32)
    canvas += rng.normal(0, 3, canvas.shape)
    d = cv2.aruco.getPredefinedDictionary(cm.ARUCO_DICT)
    for i, r in cm.mat_marker_corners_mm(W, H, MK, MG).items():
        x0, y0 = (r[0] * cam_ppm).astype(int)
        s, q = int(MK * cam_ppm), int(4 * cam_ppm)
        canvas[y0 - q:y0 + s + q, x0 - q:x0 + s + q] = 245
        canvas[y0:y0 + s, x0:x0 + s] = cv2.aruco.generateImageMarker(d, i, s)[..., None]

    cols, top, bottom, left, right = 6, 60.0, H - 60.0, 35.0, W - 35.0
    rows_n = int(np.ceil(a.n / cols))
    truth = []  # (fname, case, x_mm, y_mm)
    for k in range(a.n):
        fname, shade, case, kind, tris = parts[k]
        poses = cm.stable_poses(tris)
        probs = np.array([p for p, _ in poses])
        R = poses[rng.choice(len(poses), p=probs / probs.sum())][1]
        mask = cm.render_silhouette(tris @ R.T, ppm=cam_ppm)
        ang = rng.uniform(0, 360)
        side = int(np.hypot(*mask.shape)) + 4
        M = cv2.getRotationMatrix2D((mask.shape[1] / 2, mask.shape[0] / 2), ang, 1)
        M[:, 2] += (side / 2 - mask.shape[1] / 2, side / 2 - mask.shape[0] / 2)
        mask = cv2.warpAffine(mask, M, (side, side), flags=cv2.INTER_NEAREST)
        r_, c_ = divmod(k, cols)
        x_mm = left + (c_ + 0.5) * (right - left) / cols + rng.uniform(-6, 6)
        y_mm = top + (r_ + 0.5) * (bottom - top) / rows_n + rng.uniform(-5, 5)
        place(canvas, mask, SHADE_BGR[shade], x_mm * cam_ppm, y_mm * cam_ppm, rng)
        truth.append((fname, case, x_mm, y_mm))

    # glare gradient, slight perspective tilt, blur, JPEG
    hh, ww = canvas.shape[:2]
    gy, gx = np.mgrid[0:hh, 0:ww]
    canvas += 35 * np.exp(-(((gx - 0.8 * ww) / (0.3 * ww)) ** 2 + ((gy - 0.45 * hh) / (0.25 * hh)) ** 2))[..., None]
    src = np.float32([[0, 0], [ww, 0], [ww, hh], [0, hh]])
    dst = src + rng.uniform(-0.03, 0.03, (4, 2)).astype(np.float32) * [ww, hh] + [0.05 * ww, 0.05 * hh]
    Hm = cv2.getPerspectiveTransform(src, dst.astype(np.float32))
    photo = cv2.warpPerspective(np.clip(canvas, 0, 255).astype(np.uint8), Hm, (int(1.1 * ww), int(1.1 * hh)),
                                borderValue=(20, 20, 20))
    photo = cv2.GaussianBlur(photo, (0, 0), 1.0)
    cv2.imwrite(str(out / "photo.jpg"), photo, [cv2.IMWRITE_JPEG_QUALITY, 85])

    # ---- run the matcher
    t0 = time.time()
    lib = cm.build_library(stl_dir)
    t1 = time.time()
    img = cv2.imread(str(out / "photo.jpg"))
    res = cm.analyse(img, lib, board_mm=None if a.auto_board else (W, H), marker=MK, margin=MG,
                     background="auto", use_color=a.shade, log=lambda m: None)
    rect, dets, rows, learned = res["rect"], res["dets"], res["rows"], res["learned"]
    t2 = time.time()
    cm.annotate(rect, dets, rows, out / "annotated.jpg")
    cm.write_csv(rows, out / "matches.csv")

    # ---- score: pair each detection with the nearest ground-truth part
    tr = np.array([[x, y] for _, _, x, y in truth])
    correct = wrong = flagged = flagged_wrong = 0
    for d, r in zip(dets, rows):
        mo = cv2.moments(d.contour)
        c = np.array([mo["m10"] / mo["m00"], mo["m01"] / mo["m00"]]) / cm.PPM
        gt_case = truth[int(np.argmin(np.linalg.norm(tr - c, axis=1)))][1]
        ok = r["case"] == gt_case
        if r["status"] == "OK":
            correct += ok
            wrong += not ok
        else:
            flagged += 1
            flagged_wrong += not ok
    print(f"\nparts on mat: {a.n}   STLs in batch: {len(lib)}   detected: {len(dets)}")
    print(f"auto-accepted (OK): {correct + wrong}   correct: {correct}   WRONG: {wrong}")
    print(f"sent to REVIEW/UNMATCHED: {flagged}   (of which top guess was wrong: {flagged_wrong})")
    print(f"shade colours learned from confident matches: {len(learned)}")
    print(f"time: library {t1 - t0:.1f}s, photo+matching {t2 - t1:.1f}s")


if __name__ == "__main__":
    main()
