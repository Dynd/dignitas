#!/usr/bin/env python3
"""
Tests for the STL day window, the file-name rule and the experimental nesting-report reader.
No network needed.

  1. File names: shade = text before the first space, case = the 7-digit number.
  2. STL folder: only files dated on the chosen day or the day before are listed; old
     subfolders are skipped without being opened.
  3. Reads tests/sample_report.pdf - a real 7-puck report whose pages are pictures - with OCR.
  4. A reports folder with subfolders, a duplicate, an old report and a text-layer report:
     the day window, de-duplication, the read cache, and matching report parts to STL files
     (OCR-style misread, missing file, shade mismatch, a case with two crowns).

    python test_nest_reports.py
"""
import json
import os
import shutil
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import crown_matcher as cm  # noqa: E402
import nest_reports as nr  # noqa: E402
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
    """A report PDF with a real text layer, laid out like the picture reports."""
    stamp_ = when.strftime("%Y-%m-%d_%H_%M_%S")
    lines = [nest_id, f"Shade {shade}", "Height 14.0 mm", f"File {nest_id}_HT_{stamp_}_{shade}-14.NC",
             "Label Order Customer Last Modified"]
    for k, (pid, fname) in enumerate(rows, 1):
        lines.append(f"{k},{shade} {pid} {fname} O-000-0800 PanAm {when:%Y-%m-%d, %H:%M}")
    cm._pdf(path, 210, 297, "".join(cm._txt(15, 20 + 7 * i, 9, ln) for i, ln in enumerate(lines)))


def stamp(path, when):
    os.utime(path, (when.timestamp(), when.timestamp()))


def main():
    checks = {}
    tmp = Path(tempfile.mkdtemp())
    rng = np.random.default_rng(3)
    today = date.today()
    today -= timedelta(days=(today.weekday() - 2) % 7)  # a Wednesday: the workday window then never spans a weekend
    at = lambda d, h: datetime.combine(d, datetime.min.time()) + timedelta(hours=h)
    try:
        # 1. file names
        names = {"C3 1927085.stl": ("C3", "1927085", 1), "OM1 2 1927722.stl": ("OM1", "1927722", 2),
                 "A3.5 1926450.stl": ("A3.5", "1926450", 1), "HT-A2 1929615.stl": ("HT-A2", "1929615", 1),
                 "BL2 1928819 remake.stl": ("BL2", "1928819", 1), "1927722.stl": ("", "1927722", 1)}
        checks["names: shade before the first space, 7-digit case, unit"] = \
            all(cm.parse_filename(n) == v for n, v in names.items()) and cm.parse_filename("no case.stl") is None

        # 2. STL folder with a long history
        stl = tmp / "Milled Cases"
        (stl / "old_folder").mkdir(parents=True)
        (stl / "this_week").mkdir()
        keep = {"A2 1925001.stl": at(today, 9), "C2 1925002.stl": at(today - timedelta(days=1), 15),
                "this_week/OM1 1 1925003.stl": at(today - timedelta(days=1), 8),
                "this_week/OM1 2 1925003.stl": at(today - timedelta(days=1), 8)}
        skip = {"B1 1924000.stl": at(today - timedelta(days=2), 23), "A1 1923000.stl": at(today - timedelta(days=30), 10),
                "old_folder/A1 1999999.stl": at(today, 10)}  # a folder untouched for months is not entered
        for rel, when in {**keep, **skip}.items():
            write_stl(stl / rel, make_mesh(rng, "molar"))
            stamp(stl / rel, when)
        stamp(stl / "old_folder", at(today - timedelta(days=90), 12))
        stamp(stl / "this_week", at(today - timedelta(days=1), 8))
        got = {str(p.relative_to(stl)).replace("\\", "/") for p in cm.list_stl_files(stl, today)}
        checks["day window: only files from the chosen day and the day before"] = got == set(keep)
        got_prev = {p.name for p in cm.list_stl_files(stl, today - timedelta(days=1))}
        checks["day window: moving the day back one day shifts the window"] = \
            got_prev == {"C2 1925002.stl", "OM1 1 1925003.stl", "OM1 2 1925003.stl", "B1 1924000.stl"}
        lib = cm.build_library(stl, cache_dir=tmp / "sil", files=cm.list_stl_files(stl, today))
        checks["library: one candidate per file, both crowns of case 1925003 kept"] = \
            len(lib) == 4 and sorted(c.unit for c in lib if c.case == "1925003") == [1, 2]

        # 3. the real report (picture-only pages -> OCR)
        tess = nr.find_tesseract()
        if tess:
            nests = nr.read_report(HERE / "tests" / "sample_report.pdf", tess)
            got = {n["nest_id"]: (n["shade"], [(p["part_id"], p["filename"]) for p in n["parts"]]) for n in nests}
            checks["real report: all 7 pucks, shades and 10 parts read exactly"] = got == EXPECTED
            n5474 = next(n for n in nests if n["nest_id"] == "N-001-5474")
            checks["real report: two crowns of case 1927722 kept apart (units 1 and 2)"] = \
                [(p["case"], p["unit"]) for p in n5474["parts"]] == [("1927722", 1), ("1927722", 2)]
            checks["real report: milling time read from the NC file name"] = n5474["nc_time"] == "2026-12-16 13:20:14"
        else:
            print("  (Tesseract not found - skipping the OCR checks on the real report)")

        # 4. a reports folder
        reports = tmp / "reports"
        (reports / "a").mkdir(parents=True)
        (reports / "b").mkdir()
        yday = at(today - timedelta(days=1), 13)
        text_report(reports / "a" / "N-001-6001.pdf", "N-001-6001", "A1", yday,
                    [("P-006-4001", "A2 1925001.stl"),      # shade mismatch with the A1 puck
                     ("P-006-4002", "C2 1925O02.stl")])     # OCR-style slip: letter O in the case number
        text_report(reports / "b" / "N-001-6002.pdf", "N-001-6002", "OM1", yday,
                    [("P-006-4003", "OM1 1 1925003.stl"), ("P-006-4004", "OM1 2 1925003.stl"),  # one case, two crowns
                     ("P-006-4005", "OM1 1925004.stl")])   # no STL from those days
        shutil.copy(reports / "b" / "N-001-6002.pdf", reports / "N-001-6002 copy.pdf")  # duplicate
        for f in (reports / "a" / "N-001-6001.pdf", reports / "b" / "N-001-6002.pdf", reports / "N-001-6002 copy.pdf"):
            stamp(f, yday)  # saved the day before the chosen day
        old = at(today - timedelta(days=10), 10)
        text_report(reports / "N-001-5000.pdf", "N-001-5000", "B1", old, [("P-006-3000", "B1 1923000.stl")])
        stamp(reports / "N-001-5000.pdf", old)
        logs, cache = [], tmp / "cache.json"
        nests = nr.scan_reports(reports, today, cache, log=logs.append)
        checks["reports: subfolders searched, report from 10 days ago left out"] = \
            {n["nest_id"] for n in nests} == {"N-001-6001", "N-001-6002"}
        nests2 = nr.scan_reports(reports, today, cache, log=logs.append)
        checks["reports: second scan reuses the cache (nothing re-read)"] = "(0 newly read" in logs[-1] and len(nests2) == len(nests)

        entries, rows = nr.build_entries(nests, cm.list_stl_files(stl, today), log=logs.append)
        by_part = {r["part_id"]: r for r in rows}
        checks["reports: duplicate report counted once (5 parts)"] = len(rows) == 5
        checks["reports: OCR slip resolved to the real file"] = \
            by_part["P-006-4002"]["filename"] == "C2 1925002.stl" and "read as" in by_part["P-006-4002"]["notes"]
        checks["reports: part without an STL from those days is not a candidate"] = \
            by_part["P-006-4005"]["stl"] == "" and "P-006-4005" not in {e["part_id"] for e in entries}
        checks["reports: shade mismatch flagged"] = "shade mismatch" in by_part["P-006-4001"]["notes"]
        batch = tmp / "batch"
        batch.mkdir()
        (batch / "batch.json").write_text(json.dumps(entries))
        lib = cm.build_library(batch, cache_dir=tmp / "sil")
        checks["reports: 4 candidates, puck shade used, IDs kept"] = \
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
