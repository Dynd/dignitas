#!/usr/bin/env python3
"""
oqcam_reports.py - read the nesting report PDFs that Oqcam's auto-download/export saves,
and turn them into the candidate list for one oven run. No Oqcam API involved.

Each report page describes one nest (puck): its ID (N-001-5471), the puck shade, and a
table of the parts milled in it with their part IDs and source filenames. Oqcam's reports
are usually picture-only PDFs (the page is one image), so the text is read with OCR
(Tesseract); PDFs that do carry real text are read directly.

OCR slips are caught by checking every filename read from a report against the STL files
that actually exist: an exact name match is used first, then the closest name with the
same case number.

Parsed reports are cached by file name, size and date, so each PDF is read only once.
"""
from __future__ import annotations

import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

import cv2
import numpy as np

_RES = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
NEST_RE = re.compile(r"\bN\s?-\s?([0-9OoIl]{3})\s?-\s?([0-9OoIl]{4})\b")
PART_RE = re.compile(r"\bP\s?-\s?(\d{3})\s?-\s?(\d{4})\b")
ORDER_RE = re.compile(r"\b[O0]\s?-\s?\d{3}\s?-\s?\d{4}\b")
SHADE_RE = re.compile(r"\bShade\s*[:|]?\s*([A-Za-z0]{1,3}\s?\d(?:\.\d)?)")
HEIGHT_RE = re.compile(r"\bHeight\s*[:|]?\s*(\d{1,2}(?:\.\d)?)\s*mm", re.I)
NC_TIME_RE = re.compile(r"(20\d\d)\s*-\s*(\d\d)\s*-\s*(\d\d)\s*[_ ]+(\d\d)\s*[_ ]+(\d\d)\s*[_ ]+(\d\d)")
MODIFIED_RE = re.compile(r"(20\d\d-\d\d-\d\d),?\s+(\d\d:\d\d)")
CASE_RE = re.compile(r"(?<!\d)(\d{7})(?!\d)")
STEM_RE = re.compile(r"^(?P<shade>[A-Za-z0]{1,3}\d(?:\.\d)?)\s+(?:(?P<unit>\d{1,2})\s+)?(?P<case>\d{7})$")


# ---------------------------------------------------------------- OCR engine
def find_tesseract():
    """Bundled copy first (packaged program), then an installed Tesseract."""
    exe = "tesseract.exe" if os.name == "nt" else "tesseract"
    for c in (_RES / "tesseract" / exe, Path(sys.executable).parent / "tesseract" / exe):
        if c.is_file():
            return c
    found = shutil.which("tesseract")
    if found:
        return Path(found)
    for c in (r"C:\Program Files\Tesseract-OCR\tesseract.exe", r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"):
        if Path(c).is_file():
            return Path(c)
    return None


def ocr_image(img, tess):
    """Text of one report page image. 2x upscaling makes the small table text reliable."""
    g = img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    if max(g.shape) < 2600:
        g = cv2.resize(g, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    fd, png = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    try:
        cv2.imwrite(png, g)
        cmd = [str(tess), png, "stdout", "--psm", "4", "-l", "eng"]
        tessdata = Path(tess).parent / "tessdata"
        if tessdata.is_dir():
            cmd[2:2] = ["--tessdata-dir", str(tessdata)]
        r = subprocess.run(cmd, capture_output=True, timeout=120,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode != 0:
            raise RuntimeError(r.stderr.decode("utf-8", "replace").strip()[:200] or "Tesseract failed")
        return r.stdout.decode("utf-8", "replace")
    finally:
        try:
            os.remove(png)
        except OSError:
            pass


# ---------------------------------------------------------------- parsing
def _fix_shade(s):
    s = s.replace(" ", "").upper()
    return "O" + s[1:] if s.startswith("0") else s  # OCR reads OM1 as 0M1


def _clean_filename(raw):
    """'OM1 2 1927722:stl' / 'B2 1927538 .stl' -> 'OM1 2 1927722.stl' (best effort)."""
    t = re.sub(r"\s*[.:,;]\s*s\s*t\s*[l1I|]\b.*$", ".stl", raw.strip())
    t = re.sub(r"\s+", " ", t).strip(" |;:")
    if not t.lower().endswith(".stl"):
        m = CASE_RE.search(t)
        t = (t[:m.end()] if m else t) + ".stl"
    parts = t[:-4].split(" ")
    if parts and re.fullmatch(r"[A-Za-z0]{1,3}\d(\.\d)?", parts[0]):
        parts[0] = _fix_shade(parts[0])
    return " ".join(parts) + ".stl"


def parse_page_text(text):
    """One report page -> {nest_id, shade, height_mm, nc_time, parts[...]} (fields may be missing)."""
    flat = re.sub(r"\s*\n\s*", " ", text)
    page = {"nest_id": "", "shade": "", "height_mm": None, "nc_time": "", "parts": []}
    m = NEST_RE.search(text)
    if m:
        fix = lambda s: s.replace("O", "0").replace("o", "0").replace("I", "1").replace("l", "1")
        page["nest_id"] = f"N-{fix(m.group(1))}-{fix(m.group(2))}"
    m = SHADE_RE.search(text)
    if m:
        page["shade"] = _fix_shade(m.group(1))
    m = HEIGHT_RE.search(text)
    if m:
        page["height_mm"] = float(m.group(1))
    m = NC_TIME_RE.search(flat)
    if m:
        y, mo, d, hh, mm, ss = m.groups()
        page["nc_time"] = f"{y}-{mo}-{d} {hh}:{mm}:{ss}"
    for line in text.splitlines():
        pm = PART_RE.search(line)
        if not pm:
            continue
        rest = line[pm.end():]
        om = ORDER_RE.search(rest)
        raw = rest[:om.start()] if om else rest
        fname = _clean_filename(raw)
        mod = MODIFIED_RE.search(rest)
        stem = fname[:-4]
        sm = STEM_RE.match(stem)
        case = sm.group("case") if sm else (CASE_RE.search(stem).group(1) if CASE_RE.search(stem) else "")
        page["parts"].append({
            "part_id": f"P-{pm.group(1)}-{pm.group(2)}", "filename": fname, "case": case,
            "unit": int(sm.group("unit")) if sm and sm.group("unit") else 1,
            "shade_file": _fix_shade(sm.group("shade")) if sm else "",
            "modified": f"{mod.group(1)} {mod.group(2)}" if mod else ""})
    return page


def read_report(path, tess=None):
    """All nests in one report PDF. Pages without their own nest ID continue the previous nest."""
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    nests = []
    for page in reader.pages:
        text = ""
        try:
            text = page.extract_text() or ""
        except Exception:
            text = ""
        if not PART_RE.search(text) and not NEST_RE.search(text):
            imgs = []
            try:
                imgs = sorted(page.images, key=lambda im: len(im.data), reverse=True)
            except Exception:
                pass
            if not imgs:
                continue
            if tess is None:
                raise RuntimeError("This report is a picture and needs OCR, but Tesseract was not found.")
            arr = cv2.imdecode(np.frombuffer(imgs[0].data, np.uint8), cv2.IMREAD_GRAYSCALE)
            if arr is None:
                continue
            text = ocr_image(arr, tess)
        p = parse_page_text(text)
        if not p["nest_id"] and nests and p["parts"]:
            nests[-1]["parts"] += p["parts"]
        elif p["nest_id"] or p["parts"]:
            nests.append(p)
    return nests


# ---------------------------------------------------------------- folder scan
def scan_reports(folder, days, cache_file=None, progress=None, log=print):
    """Read every report PDF under `folder` (subfolders included) from the last `days` days
    (0 = all). Returns a list of nests, each tagged with its source file."""
    folder = Path(folder)
    if not folder.is_dir():
        raise RuntimeError(f"Reports folder not found: {folder}")
    cache = {}
    if cache_file and Path(cache_file).exists():
        try:
            cache = json.loads(Path(cache_file).read_text())
        except (OSError, ValueError):
            cache = {}
    cutoff = time.time() - days * 86400 if days else 0
    pdfs = []
    for p in folder.rglob("*"):
        if p.suffix.lower() == ".pdf" and p.is_file():
            try:
                st = p.stat()
            except OSError:
                continue
            if st.st_mtime >= cutoff - 86400:  # one day of slack for files copied late
                pdfs.append((p, st))
    tess = None
    nests, new, failed = [], 0, 0
    for k, (p, st) in enumerate(sorted(pdfs, key=lambda x: x[1].st_mtime)):
        if progress:
            progress(k, len(pdfs))
        key = f"{p}|{st.st_size}|{int(st.st_mtime)}"
        if key not in cache:
            if tess is None:
                tess = find_tesseract() or False
            try:
                cache[key] = read_report(p, tess or None)
                new += 1
            except Exception as e:
                failed += 1
                log(f"Could not read report {p.name}: {e}")
                continue
        for n in cache[key]:
            n = dict(n, source=str(p), file_time=datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"))
            when = n.get("nc_time") or n["file_time"]
            if days and when:
                try:
                    if datetime.fromisoformat(when[:16]) < datetime.now() - timedelta(days=days):
                        continue
                except ValueError:
                    pass
            nests.append(n)
    if cache_file:
        live = {f"{p}|{st.st_size}|{int(st.st_mtime)}" for p, st in pdfs}
        keep = {k: v for k, v in cache.items() if k in live or not Path(k.split("|")[0]).exists()}
        try:
            Path(cache_file).parent.mkdir(parents=True, exist_ok=True)
            Path(cache_file).write_text(json.dumps(keep))
        except OSError:
            pass
    log(f"{len(pdfs)} report PDFs in range ({new} newly read{f', {failed} unreadable' if failed else ''}), "
        f"{len(nests)} pucks")
    return nests


# ---------------------------------------------------------------- report parts -> STL files
_LOOKALIKE = str.maketrans({"O": "0", "o": "0", "D": "0", "Q": "0", "l": "1", "I": "1", "i": "1", "|": "1",
                            "S": "5", "s": "5", "B": "8", "Z": "2", "z": "2", "G": "6", "g": "9"})


def _case_from_text(text):
    """7-digit case number from an OCR'd name where some digits came out as look-alike letters."""
    for tok in re.findall(r"[0-9A-Za-z|]{7}", text):
        fixed = tok.translate(_LOOKALIKE)
        if fixed.isdigit() and any(c.isdigit() for c in tok):
            return fixed
    return ""


def index_stls(roots):
    idx = {}
    for root in roots:
        for p in Path(root).rglob("*"):
            if p.suffix.lower() == ".stl" and p.is_file():
                idx.setdefault(re.sub(r"\s+", " ", p.name.lower()), []).append(p)
    return idx


def build_entries(nests, stl_roots, log=print):
    """Match every part in the reports to an STL file. Returns (entries, summary_rows).
    entries feed crown_matcher.build_library via batch.json; one entry per milled part."""
    idx = index_stls(stl_roots)
    by_case = {}
    for name in idx:
        m = CASE_RE.search(name)
        if m:
            by_case.setdefault(m.group(1), []).append(name)
    seen, entries, rows = set(), [], []
    for n in sorted(nests, key=lambda n: n.get("nc_time") or n.get("file_time") or "", reverse=True):
        for part in n["parts"]:
            if part["part_id"] in seen:  # same part in a re-exported report
                continue
            seen.add(part["part_id"])
            want = re.sub(r"\s+", " ", part["filename"].lower())
            hit, how = (want, "exact") if want in idx else (None, "")
            if not hit:
                # OCR slip: settle the case number first (letters that look like digits are mapped),
                # then take the closest file name among that case's files. A clean 7-digit case
                # number with no file is treated as missing, never swapped for a similar number.
                case = part["case"] or _case_from_text(part["filename"])
                pool = by_case.get(case, [])
                close = difflib.get_close_matches(want, pool, n=1, cutoff=0.6) if pool else []
                if close:
                    hit, how = close[0], "closest name"
            note = []
            path = None
            if hit:
                path = max(idx[hit], key=lambda q: q.stat().st_mtime)
                if len(idx[hit]) > 1:
                    note.append("same file name in several folders, newest used")
                if how != "exact":
                    note.append(f"report read as '{part['filename']}'")
            name = path.name if path else part["filename"]
            m = STEM_RE.match(re.sub(r"\s+", " ", Path(name).stem))
            shade_file = _fix_shade(m.group("shade")) if m else part["shade_file"]
            case = m.group("case") if m else part["case"]
            unit = int(m.group("unit")) if m and m.group("unit") else part["unit"]
            if shade_file and n.get("shade") and shade_file != n["shade"]:
                note.append(f"shade mismatch: file {shade_file}, puck {n['shade']}")
            row = dict(nest_id=n.get("nest_id", ""), part_id=part["part_id"], filename=name, case=case, unit=unit,
                       shade_puck=n.get("shade", ""), shade_file=shade_file, milled=n.get("nc_time", ""),
                       report=Path(n.get("source", "")).name, stl=str(path) if path else "",
                       notes="; ".join(note))
            rows.append(row)
            if path and case:
                entries.append(row)
    missing = sum(1 for r in rows if not r["stl"])
    log(f"{len(rows)} parts in the reports, {len(entries)} with an STL file"
        + (f", {missing} without (already moved or not exported)" if missing else ""))
    return entries, rows
