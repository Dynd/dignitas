#!/usr/bin/env python3
r"""
oqcam_batch.py - build the candidate list for one oven run from the Oqcam integration API
(written against spec "Oqcam integration API" 5.3.0).

Default: everything milled YESTERDAY. Crowns coming out of the oven today were milled the
previous day, so with no arguments the script takes every nest approved on the previous
calendar day (local time), saves each nest's PDF print report, lists every part milled
in those pucks, and collects the matching STLs from  Z:\Core Files Alpha\Nest.

From the API, per nest:
  - every part milled in it, with the source filename  -> case number + filename shade
  - the stock material actually used                   -> the puck's real shade
  - each part model's imported volume and category     -> STL verification, crown vs bridge
STLs are found by filename under --stl-root and checked against the volume Oqcam recorded
at import, which catches a re-exported or edited file that kept the same name.

Credentials: an API client ID + secret issued by the Oqcam team (NOT a user login).
Keep them out of the code; set environment variables or a local config file:
    OQCAM_CLIENT_ID, OQCAM_CLIENT_SECRET, optional OQCAM_BASE_URL
    or  oqcam_config.json  {"base_url": ..., "client_id": ..., "client_secret": ...}

Usage
    python oqcam_batch.py                          # yesterday's nests -> batches/<date>
    python oqcam_batch.py --list                   # only show which nests that is
    python oqcam_batch.py --date 2026-12-11        # a specific milling day (e.g. Friday, run on Monday)
    python oqcam_batch.py --exclude N-001-5498     # a puck that is not in this oven run
    python oqcam_batch.py --add N-001-5460         # a puck milled that day but approved earlier
    python oqcam_batch.py --nests N-001-5471 N-001-5474   # exactly these pucks (IDs, URNs or QR text)
    python crown_matcher.py match photo.jpg batches/2026-12-16
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import crown_matcher as cm  # noqa: E402

DEFAULT_BASE = "https://panamdl.app.oqcam.com/integration/v1/"
DEFAULT_STL_ROOT = r"Z:\Core Files Alpha\Nest"
NEST_ID_RE = re.compile(r"\bN-\d{3}-\d{4}\b")
URN_RE = re.compile(r"urn:oqcam:[^\s\"'/?#&]+")


class OqcamError(RuntimeError):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # surface 302s so we can follow them without auth
        return None


_NO_REDIRECT = urllib.request.build_opener(_NoRedirect)


def _api_error(e, method, path):
    try:
        err = json.loads(e.read() or b"{}")
    except ValueError:
        err = {}
    return OqcamError(f"{method} {path} -> HTTP {e.code}: {err.get('message', e.reason)}"
                      f" (request_id {err.get('request_id', '-')})")


class OqcamClient:
    """Minimal client: OAuth2 client-credentials token, retries, pagination."""

    def __init__(self, base_url, client_id, client_secret, timeout=30, max_tries=5):
        self.base = base_url.rstrip("/") + "/"
        self.cid, self.secret = client_id, client_secret
        self.timeout, self.max_tries = timeout, max_tries
        self._tok, self._exp = None, 0.0

    # -- auth: secret goes in the form body; urlencode() escapes + & = % / as the spec requires
    def token(self):
        if self._tok and time.time() < self._exp - 60:
            return self._tok
        r = self._request("POST", "auth/token", auth=False, form={
            "grant_type": "client_credentials", "client_id": self.cid, "client_secret": self.secret})
        self._tok = r["access_token"]
        self._exp = time.time() + float(r.get("expires_in", 300))
        return self._tok

    def _request(self, method, path, params=None, form=None, auth=True):
        url = self.base + path.lstrip("/")
        if params:
            url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        body = urllib.parse.urlencode(form).encode() if form is not None else None
        for attempt in range(1, self.max_tries + 1):
            hdrs = {"Accept": "application/json"}
            if body is not None:
                hdrs["Content-Type"] = "application/x-www-form-urlencoded"
            if auth:
                hdrs["Authorization"] = f"Bearer {self.token()}"
            req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    raw = resp.read()
                    return json.loads(raw) if raw else None
            except urllib.error.HTTPError as e:
                if e.code == 401 and auth and attempt == 1:  # token expired early: refresh once
                    self._tok = None
                    continue
                if e.code in (429, 502, 503, 504) and attempt < self.max_tries:
                    time.sleep(float(e.headers.get("Retry-After") or 2 ** attempt))
                    continue
                raise _api_error(e, method, path) from None
            except urllib.error.URLError as e:
                if attempt < self.max_tries:
                    time.sleep(2 ** attempt)
                    continue
                raise OqcamError(f"{method} {path} -> {e.reason}") from None

    def get(self, path, **params):
        return self._request("GET", path, params=params)

    def download_redirect(self, path):
        """For endpoints that answer 302 -> signed URL (report, thumbnail, job). The signed URL
        is fetched WITHOUT the bearer token; storage services reject a second auth method."""
        url = self.base + path.lstrip("/")
        for attempt in range(1, self.max_tries + 1):
            req = urllib.request.Request(url, headers={"Authorization": f"Bearer {self.token()}"})
            try:
                with _NO_REDIRECT.open(req, timeout=self.timeout) as r:
                    return r.read()
            except urllib.error.HTTPError as e:
                if e.code in (301, 302, 303, 307, 308) and e.headers.get("Location"):
                    with urllib.request.urlopen(urllib.request.Request(e.headers["Location"]),
                                                timeout=self.timeout) as r:
                        return r.read()
                if e.code == 401 and attempt == 1:
                    self._tok = None
                    continue
                if e.code in (429, 502, 503, 504) and attempt < self.max_tries:  # 503 = still generating
                    time.sleep(float(e.headers.get("Retry-After") or 2 ** attempt))
                    continue
                raise _api_error(e, "GET", path) from None

    def paged(self, path, limit=100, **params):
        """Yield items across pages (page numbers start at 0, max 100 per page)."""
        page = 0
        while True:
            items = (self.get(path, limit=limit, page=page, **params) or {}).get("items", [])
            yield from items
            if len(items) < limit:
                return
            page += 1

    @staticmethod
    def q(urn):
        return urllib.parse.quote(urn, safe=":")

    def nest(self, urn):
        return self.get(f"nests/{self.q(urn)}")

    def nest_parts(self, urn):
        return list(self.paged(f"nests/{self.q(urn)}/parts"))

    def material(self, urn):
        return self.get(f"materials/{self.q(urn)}")

    def part_model(self, urn):
        r = self.get(f"part-models/{self.q(urn)}") or {}
        if isinstance(r, dict) and "items" in r:  # spec wraps the single model in items[]
            r = r["items"][0] if r["items"] else {}
        return r


# ---------------------------------------------------------------- nests
def parse_nest_arg(text):
    m = URN_RE.search(text)
    if m:
        return "urn", m.group(0)
    m = NEST_ID_RE.search(text)
    if m:
        return "id", m.group(0)
    raise ValueError(f"no nest ID or URN found in {text!r}")


def resolve_nests(client, args, windows=("7_days", "30_days")):
    """The API cannot filter nests by ID, so list recently updated approved nests
    (newest first) and stop as soon as every requested ID has been seen."""
    found, want = {}, set()
    for a in args:
        kind, val = parse_nest_arg(a)
        if kind == "urn":
            n = client.nest(val)
            found[n.get("id") or val] = n
        else:
            want.add(val)
    for win in windows:
        if not want:
            break
        for n in client.paged("nests", updated_since=win, approval_status="approved", sort="-updated"):
            if n.get("id") in want:
                found[n["id"]] = n
                want.discard(n["id"])
                if not want:
                    break
    return found, sorted(want)


def parse_ts(text):
    """API datetimes -> aware datetime (handles 'Z' and >6 fractional digits)."""
    if not text:
        return None
    t = re.sub(r"(\.\d{6})\d+", r"\1", text.strip().replace("Z", "+00:00"))
    dt = datetime.fromisoformat(t)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def nests_for_date(client, day):
    """Approved nests whose last update falls on `day` (this PC's local time zone).
    Approved nests are locked, so their last update is normally the approval.
    Returns (nests, number of newer nests that were skipped)."""
    start = datetime.combine(day, dtime.min).astimezone()
    end = datetime.combine(day + timedelta(days=1), dtime.min).astimezone()
    since = start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    found, newer = [], 0
    for n in client.paged("nests", approval_status="approved", updated_since=since, sort="-updated"):
        t = parse_ts(n.get("updated"))
        if t is None:
            continue
        if t >= end:
            newer += 1
        elif t >= start:
            found.append(n)
    return found, newer


# ---------------------------------------------------------------- local STLs
def index_stls(roots):
    idx = {}
    for root in roots:
        for p in Path(root).rglob("*"):
            if p.suffix.lower() == ".stl" and p.is_file():
                idx.setdefault(p.name.lower(), []).append(p)
    return idx


def stl_volume(path):
    t = cm.load_stl(path)
    return abs(float(np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum()) / 6.0)


def choose_stl(paths, expected_mm3, rel_tol=0.005):
    """Pick the local file that is the one Oqcam imported. Returns (path, status)."""
    if not paths:
        return None, "STL NOT FOUND"
    if expected_mm3 is None:
        newest = max(paths, key=lambda p: p.stat().st_mtime)
        return newest, "unverified (no volume from Oqcam)" + ("; several files, took newest" if len(paths) > 1 else "")
    scored = sorted(((abs(stl_volume(p) - expected_mm3), p) for p in paths), key=lambda x: x[0])
    diff, best = scored[0]
    if diff <= max(1.0, rel_tol * expected_mm3):
        return best, "ok"
    return best, f"VOLUME MISMATCH ({diff:.0f} mm3 off) - file may have been edited after milling"


# ---------------------------------------------------------------- batch
def build_batch(client, nests, stl_roots, out_dir, save_reports=True):
    """nests: {nest_id: nest dict}. Writes batch.json, batch_summary.csv, stls/, reports/."""
    out_dir = Path(out_dir)
    (out_dir / "stls").mkdir(parents=True, exist_ok=True)
    if save_reports:
        (out_dir / "reports").mkdir(exist_ok=True)
        for nest_id, nest in sorted(nests.items()):
            try:
                (out_dir / "reports" / f"{nest_id}.pdf").write_bytes(
                    client.download_redirect(f"nests/{client.q(nest['urn'])}/report"))
            except (OqcamError, OSError) as e:
                print(f"  ! report for {nest_id} not saved: {e}")
    print(f"indexing STLs under {', '.join(map(str, stl_roots))} ...")
    idx = index_stls(stl_roots)
    mat_cache, pm_cache, used_names, rows = {}, {}, set(), []
    for nest_id, nest in sorted(nests.items()):
        puck_shade = ""
        if nest.get("stock_material"):
            urn = nest["stock_material"]
            mat_cache.setdefault(urn, client.material(urn))
            puck_shade = (mat_cache[urn].get("shade") or "").upper()
        parts = client.nest_parts(nest["urn"])
        print(f"  {nest_id}: {len(parts)} part(s), puck shade {puck_shade or '?'}")
        for part in parts:
            fname = part.get("filename") or ""
            meta = cm.parse_filename(fname)
            shade_file, case, unit = meta if meta else ("", "", 1)
            pm_urn = (part.get("partmodel") or {}).get("urn")
            if pm_urn and pm_urn not in pm_cache:
                pm_cache[pm_urn] = client.part_model(pm_urn)
            pm = pm_cache.get(pm_urn, {})
            vol = (pm.get("original_volume") or {}).get("mm3")
            src, check = choose_stl(idx.get(Path(fname).name.lower(), []), vol)
            notes = [] if check == "ok" else [check]
            if not meta:
                notes.append("NO CASE NUMBER in filename")
            if shade_file and puck_shade and shade_file != puck_shade:
                notes.append(f"SHADE MISMATCH: filename {shade_file}, puck {puck_shade}")
            rel = ""
            if src is not None:
                name, k = Path(fname).name, 2
                while name.lower() in used_names:  # same file milled twice (e.g. remake) -> 2 candidates
                    name = f"{Path(fname).stem} ({k}){Path(fname).suffix}"
                    k += 1
                used_names.add(name.lower())
                shutil.copy2(src, out_dir / "stls" / name)
                rel = f"stls/{name}"
            rows.append(dict(nest_id=nest_id, part_id=part.get("id", ""), part_urn=part.get("urn", ""),
                             filename=fname, case=case, unit=unit, shade_file=shade_file, shade_puck=puck_shade,
                             category=pm.get("category_name", ""), volume_mm3=vol,
                             stage=(part.get("stage") or {}).get("name", ""), stl=rel,
                             stl_source=str(src or ""), notes="; ".join(notes)))
    (out_dir / "batch.json").write_text(json.dumps(rows, indent=1))
    with open(out_dir / "batch_summary.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["nest_id"])
        w.writeheader()
        w.writerows(rows)
    flagged = [r for r in rows if r["notes"]]
    print(f"\n{len(rows)} parts from {len(nests)} nest(s); {sum(bool(r['stl']) for r in rows)} STLs ready; "
          f"{len(flagged)} flagged")
    for r in flagged:
        print(f"  ! {r['nest_id']} {r['part_id']} {r['filename']}: {r['notes']}")
    print(f"-> {out_dir}/batch.json  (run: crown_matcher.py match <photo> {out_dir})")
    return rows


def load_credentials(config_path):
    cfg = {}
    if config_path and Path(config_path).exists():
        cfg = json.loads(Path(config_path).read_text())
    base = os.environ.get("OQCAM_BASE_URL") or cfg.get("base_url") or DEFAULT_BASE
    cid = os.environ.get("OQCAM_CLIENT_ID") or cfg.get("client_id")
    sec = os.environ.get("OQCAM_CLIENT_SECRET") or cfg.get("client_secret")
    if not (cid and sec):
        sys.exit("Missing API credentials: set OQCAM_CLIENT_ID and OQCAM_CLIENT_SECRET "
                 "(issued by the Oqcam team) or create oqcam_config.json")
    return base, cid, sec


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", type=date.fromisoformat, help="milling day YYYY-MM-DD (default: yesterday)")
    ap.add_argument("--nests", nargs="+", help="use exactly these nests instead of a day (IDs, URNs, QR text)")
    ap.add_argument("--add", nargs="+", default=[], help="extra nests to include")
    ap.add_argument("--exclude", nargs="+", default=[], help="nest IDs to leave out")
    ap.add_argument("--list", action="store_true", help="only list the selected nests, build nothing")
    ap.add_argument("--stl-root", action="append", help=f"STL folder, repeatable (default: {DEFAULT_STL_ROOT})")
    ap.add_argument("--out", help="batch folder (default: batches/<milling date>)")
    ap.add_argument("--no-reports", action="store_true", help="do not download the PDF print reports")
    ap.add_argument("--config", default="oqcam_config.json")
    a = ap.parse_args()
    client = OqcamClient(*load_credentials(a.config))
    try:
        if a.nests:
            nests, missing = resolve_nests(client, a.nests)
            label = f"{date.today()}_selected"
        else:
            day = a.date or date.today() - timedelta(days=1)
            found, newer = nests_for_date(client, day)
            nests, missing, label = {n["id"]: n for n in found}, [], str(day)
            print(f"{len(nests)} nest(s) approved on {day}"
                  + (f"  ({newer} approved later were skipped; use --add if any were milled on {day})" if newer else ""))
        if a.add:
            extra, more_missing = resolve_nests(client, a.add)
            nests.update(extra)
            missing += more_missing
        for m in missing:
            print(f"  ! nest {m} not found among approved nests updated in the last 30 days")
        for x in a.exclude:
            if nests.pop(x, None) is None:
                print(f"  ! --exclude {x}: not in the selection")
        if not nests:
            sys.exit("No nests selected.")
        if a.list:
            for nid, n in sorted(nests.items()):
                upd = parse_ts(n.get("updated"))
                shades = ",".join(n.get("preferred_stock_shades") or [])
                print(f"  {nid}  approved {upd.astimezone():%Y-%m-%d %H:%M}" if upd else f"  {nid}",
                      f" {len(n.get('parts') or [])} part(s)  {shades}")
            return
        build_batch(client, nests, a.stl_root or [DEFAULT_STL_ROOT], a.out or f"batches/{label}",
                    save_reports=not a.no_reports)
    except OqcamError as e:
        sys.exit(f"Oqcam API error: {e}")


if __name__ == "__main__":
    main()
