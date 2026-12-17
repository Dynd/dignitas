#!/usr/bin/env python3
"""
Tests for oqcam_reports.py. No network or Oqcam account needed.

  1. Reads tests/sample_report.pdf - a real 7-puck Oqcam report whose pages are pictures -
     with OCR and checks every puck, shade and part against what is printed on it.
  2. Builds a reports folder with subfolders, a duplicate report, an old report and a
     text-layer report, then checks the date window, de-duplication and the read cache.
  3. Matches report parts to STL files, including an OCR-style misread, a missing file,
     a shade mismatch and a case with two crowns.

    python test_oqcam_reports.py
"""
import json
import os
import shutil
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import crown_matcher as cm  # noqa: E402
import oqcam_reports as orp  # noqa: E402
from synthetic_test import make_mesh, write_stl  # noqa: E402

EXPECTED = {  # printed on tests/sample_report.pdf
    "N-001-5471": ("C3", [("P-006-3102", "C3 1927085.stl")]),
    "N-001-5497": ("A2", [("P-006-3202", "A2 1929615.stl")]),
    "N-001-5498": ("D2", [("P-006-3201", "D2 1928819.stl")]),
    "N-001-5474": ("OM1", [("P-006-3173", "OM1 1 1927722.stl"), ("P-006-3162", "OM1 2 1927722.stl")]),
    "N-001-5473": ("A3", [("P-006-3151", "A3 1926450.stl")]),
    "N-001-5470": ("B2", [("P-006-3181", "B2 1927538.stl")]),
    "N-001-5496": ("B1", [("P-006-3197", "B1 1927412.stl"), ("P-006-3200", "B1 1927368.stl"),
                          ("P-006-3199", "B1 1928255.stl")]),
}


def text_report(path, nest_id, shade, when, rows):
    """A report PDF with a real text layer, laid out like Oqcam's."""
    stamp = when.strftime("%Y-%m-%d_%H_%M_%S")
    lines = [nest_id, f"Shade {shade}", "Height 14.0 mm", f"File {nest_id}_HT_{stamp}_{shade}-14.NC",
             "Label Order Customer Last Modified"]
    for k, (pid, fname) in enumerate(rows, 1):
        lines.append(f"{k},{shade} {pid} {fname} O-000-0800 PanAm {when:%Y-%m-%d, %H:%M}")
    ops = "".join(cm._txt(15, 20 + 7 * i, 9, ln) for i, ln in enumerate(lines))
    cm._pdf(path, 210, 297, ops)


def main():
    checks = {}
    tmp = Path(tempfile.mkdtemp())
    try:
        # 1. the real report (picture-only pages -> OCR)
        tess = orp.find_tesseract()
        if tess:
            nests = orp.read_report(HERE / "tests" / "sample_report.pdf", tess)
            got = {n["nest_id"]: (n["shade"], [(p["part_id"], p["filename"]) for p in n["parts"]]) for n in nests}
            checks["real report: all 7 pucks, shades and 10 parts read exactly"] = got == EXPECTED
            n5474 = next(n for n in nests if n["nest_id"] == "N-001-5474")
            checks["real report: two crowns of case 1927722 kept apart (units 1 and 2)"] = \
                [(p["case"], p["unit"]) for p in n5474["parts"]] == [("1927722", 1), ("1927722", 2)]
            checks["real report: milling time read from the NC file name"] = n5474["nc_time"] == "2026-12-16 13:20:14"
        else:
            print("  (Tesseract not found - skipping the OCR checks on the real report)")

        # 2. a reports folder
        reports, stls = tmp / "OQCAM REPORTS", tmp / "Nest"
        (reports / "2026-12" / "day1").mkdir(parents=True)
        (reports / "2026-12" / "day2").mkdir(parents=True)
        stls.mkdir()
        now = datetime.now().replace(microsecond=0)
        yday, old = now - timedelta(days=1), now - timedelta(days=10)
        text_report(reports / "2026-12" / "day1" / "N-001-6001.pdf", "N-001-6001", "A1", yday,
                    [("P-006-4001", "A2 1925001.stl"),      # shade mismatch with the A1 puck
                     ("P-006-4002", "C2 1925O02.stl")])     # OCR-style slip: letter O in the case number
        text_report(reports / "2026-12" / "day2" / "N-001-6002.pdf", "N-001-6002", "OM1", yday,
                    [("P-006-4003", "OM1 1 1925003.stl"), ("P-006-4004", "OM1 2 1925003.stl"),  # one case, two crowns
                     ("P-006-4005", "OM1 1925004.stl")])   # no STL in the folder
        shutil.copy(reports / "2026-12" / "day2" / "N-001-6002.pdf", reports / "N-001-6002 (copy).pdf")  # duplicate
        text_report(reports / "N-001-5000.pdf", "N-001-5000", "B1", old, [("P-006-3000", "B1 1924000.stl")])
        os.utime(reports / "N-001-5000.pdf", (old.timestamp(), old.timestamp()))
        (reports / "notes.txt").write_text("not a report")
        import numpy as np
        rng = np.random.default_rng(3)
        for name in ("A2 1925001.stl", "C2 1925002.stl", "OM1 1 1925003.stl", "OM1 2 1925003.stl", "B1 1924000.stl",
                     "A1 1999999.stl"):  # last one: designed today, not milled -> must not become a candidate
            write_stl(stls / name, make_mesh(rng, "molar"))

        logs = []
        cache = tmp / "cache.json"
        nests = orp.scan_reports(reports, 3, cache, log=logs.append)
        ids = sorted(n["nest_id"] for n in nests)
        checks["folder: subfolders searched, old report left out by the 3-day window"] = \
            set(ids) == {"N-001-6001", "N-001-6002"} and "N-001-5000" not in ids
        t0 = time.time()
        nests2 = orp.scan_reports(reports, 3, cache, log=logs.append)
        checks["folder: second scan reuses the cache (nothing re-read)"] = \
            "(0 newly read" in logs[-1] and len(nests2) == len(nests)
        checks["folder: window 0 includes every report"] = \
            "N-001-5000" in {n["nest_id"] for n in orp.scan_reports(reports, 0, cache, log=logs.append)}

        entries, rows = orp.build_entries(nests, [stls], log=logs.append)
        by_part = {r["part_id"]: r for r in rows}
        checks["match: duplicate report counted once (5 parts)"] = len(rows) == 5
        checks["match: OCR slip resolved to the real file"] = \
            by_part["P-006-4002"]["filename"] == "C2 1925002.stl" and "read as" in by_part["P-006-4002"]["notes"]
        checks["match: missing STL reported, not a candidate"] = \
            by_part["P-006-4005"]["stl"] == "" and "P-006-4005" not in {e["part_id"] for e in entries}
        checks["match: shade mismatch flagged"] = "shade mismatch" in by_part["P-006-4001"]["notes"]
        checks["match: case 1925003 gives two candidates"] = \
            sorted(e["unit"] for e in entries if e["case"] == "1925003") == [1, 2]
        checks["match: unmilled STL in the folder is not a candidate"] = all("1999999" not in e["filename"] for e in entries)

        batch = tmp / "batch"
        batch.mkdir()
        (batch / "batch.json").write_text(json.dumps(entries))
        lib = cm.build_library(batch, cache_dir=tmp / "sil")
        checks["library: 4 candidates, puck shade used, IDs kept"] = \
            len(lib) == 4 and any(c.part_id == "P-006-4001" and c.shade == "A1" and c.nest_id == "N-001-6001" for c in lib)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print()
    for name, ok in checks.items():
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
    print(f"\n{sum(checks.values())}/{len(checks)} checks passed")
    sys.exit(0 if all(checks.values()) else 1)


if __name__ == "__main__":
    main()
