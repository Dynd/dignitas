#!/usr/bin/env python3
"""
Live-mode test with real camera pictures (no camera needed).

Put pictures from the live camera in a folder, each named after its case number, e.g.
"1927396 (1).jpg" and "1927396 (2).jpg" for the two sides of the same crown. The test plays
them as a live session: empty surface -> first side -> turned over -> taken away -> next crown,
and reports which case live mode gave each crown and whether it was confirmed automatically.

    python test_live.py <folder with STL files> <folder with camera pictures> [--marker-outline 38]
"""
import argparse
import collections
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import crown_matcher as cm  # noqa: E402
import live  # noqa: E402


class SequenceSource:
    """Plays pictures as if from the camera: [(frame, seconds), ...]."""

    def __init__(self, seq):
        self.seq, self.t0, self.done = seq, time.time(), False
        self.size = (seq[0][0].shape[1], seq[0][0].shape[0])

    def read(self):
        t, acc = time.time() - self.t0, 0.0
        for fr, dur in self.seq:
            acc += dur
            if t < acc:
                time.sleep(0.03)
                return fr
        self.done = True
        time.sleep(0.03)
        return self.seq[-1][0]

    def close(self):
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stl_dir")
    ap.add_argument("pictures")
    ap.add_argument("--marker-outline", type=float, default=38.0, help="printed marker across its dashed outline, mm")
    a = ap.parse_args()
    lib = cm.build_library(a.stl_dir, cache_dir=Path(tempfile.gettempdir()) / "cm_live_cache",
                           files=sorted(Path(a.stl_dir).glob("*.stl")))
    pics = sorted(p for p in Path(a.pictures).iterdir() if p.suffix.lower() in live.IMAGE_EXT)
    imgs = {p.name: cm.imread(p) for p in pics}
    by_case = collections.OrderedDict()
    for name in sorted(imgs):
        by_case.setdefault(name.split(" ")[0].split(".")[0], []).append(name)
    # the empty surface: per-pixel median of all pictures (crowns lie in different places)
    sample = list(imgs.values())[::max(1, len(imgs) // 15)][:15]  # a median of up to 15 pictures is plenty (and fits in memory)
    empty = cv2.cvtColor(np.median(np.stack([cv2.cvtColor(i, cv2.COLOR_BGR2LAB) for i in sample]), axis=0)
                         .astype(np.uint8), cv2.COLOR_LAB2BGR)
    seq = [(empty, 2.0)]
    for case, names in by_case.items():
        for n in names[:2]:
            seq.append((imgs[n], 1.6))  # first side, then turned over
        seq.append((empty, 1.2))        # taken away
    files = {c.case for c in lib}
    sess = live.LiveSession(tempfile.mkdtemp(), marker_mm=a.marker_outline * 30 / 38, log=lambda m: None)
    sess.set_pool(lib)
    sess.src = SequenceSource(seq)
    sess.running = True
    threading.Thread(target=sess._grab_loop, daemon=True).start()
    threading.Thread(target=sess._work_loop, daemon=True).start()
    while not sess.src.done:
        time.sleep(0.3)
    time.sleep(1.5)
    sess.running = False
    crowns = [e for e in sess.entries if e.get("case") or e["decision"] != "nofile"]
    right_auto = sum(1 for e in sess.entries if e["decision"] == "auto" and e.get("case") in by_case)
    wrong_auto = sum(1 for e in sess.entries if e["decision"] == "auto" and e.get("case") not in by_case)
    for e in sess.entries:
        print(f"  crown {e['id']:2d}: {e.get('case') or '-':8s} {str(e['decision']):9s} views {len(e.get('views', []))}  "
              f"difference {e.get('diff')}  lead {e.get('margin')}")
    with_file = [c for c in by_case if c in files]
    found = {e.get("case") for e in sess.entries}
    print(f"\n{len(by_case)} crowns ({len(with_file)} with an STL file) | top answer right for {sum(c in found for c in with_file)} | "
          f"confirmed automatically: {right_auto} right, {wrong_auto} wrong | size correction learned: {sess.scale_corr:.3f}")


if __name__ == "__main__":
    main()
