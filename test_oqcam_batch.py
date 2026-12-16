#!/usr/bin/env python3
"""
Offline test for oqcam_batch.py: runs a mock Oqcam integration API on localhost that
follows the 5.3.0 spec (token exchange, updated_since + paging, the items[] wrapper on
part-models, a transient 503, report 302 -> signed URL) and is seeded with the seven nests
from the 2026-12-16 print report as "yesterday's" milling.
No credentials or network access needed.

    python test_oqcam_batch.py
"""
import json
import shutil
import sys
import tempfile
import threading
import urllib.parse
from datetime import date, datetime, time as dtime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import crown_matcher as cm  # noqa: E402
import oqcam_batch as ob  # noqa: E402
from synthetic_test import make_mesh, write_stl  # noqa: E402

CID, SECRET = "test-client", "s3cr+t/v4l&e="  # punctuation on purpose: must survive form encoding
U = lambda cls, i: f"urn:oqcam:panamdl:us:items:{cls}:{i}"

# nest id -> (material id, puck shade, [(part id, filename)])  -- from the uploaded report
REPORT = {
    "N-001-5471": ("M-000-3910", "C3", [("P-006-3102", "C3 1927085.stl")]),
    "N-001-5497": ("M-000-3905", "A2", [("P-006-3202", "A2 1929615.stl")]),
    "N-001-5498": ("M-000-3685", "D2", [("P-006-3201", "D2 1928819.stl")]),
    "N-001-5474": ("M-000-3434", "OM1", [("P-006-3173", "OM1 1 1927722.stl"), ("P-006-3162", "OM1 2 1927722.stl")]),
    "N-001-5473": ("M-000-3895", "A3", [("P-006-3151", "A3 1926450.stl")]),
    "N-001-5470": ("M-000-3897", "B2", [("P-006-3181", "B2 1927538.stl")]),
    "N-001-5496": ("M-000-3858", "B1", [("P-006-3197", "B1 1927412.stl"), ("P-006-3200", "B1 1927368.stl"),
                                        ("P-006-3199", "B1 1928255.stl")]),
    "N-001-5999": ("M-000-0001", "A1", [("P-006-9999", "A2 1925001.stl")]),  # test-only: shade mismatch
}
MILL_DAY = date(2026, 12, 16)
EARLY = {"N-001-5460": ("M-000-0002", "A1", [("P-006-3000", "A1 1925500.stl")])}  # approved the day before


def ts(day, hour):  # local wall-clock time on `day` -> API-style UTC timestamp
    t = datetime.combine(day, dtime.min).astimezone() + timedelta(hours=hour, minutes=7)
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.123456789Z")


def seed(tmp):
    rng = np.random.default_rng(7)
    design = tmp / "Core Files Alpha" / "Nest"
    (design / "sub").mkdir(parents=True)
    (design / "old").mkdir()
    db = {"nests": [], "parts": {}, "materials": {}, "pm": {}}
    for k in range(230):  # today's work: newer than the window, spans 3 pages
        db["nests"].append({"urn": U("nest", f"t{k}"), "id": f"N-001-{6000 + k}", "approval_status": "approved",
                            "updated": ts(MILL_DAY + timedelta(days=1), 6 + k % 12), "parts": []})
    for k in range(20):  # two days ago: filtered out by updated_since
        db["nests"].append({"urn": U("nest", f"o{k}"), "id": f"N-001-{4000 + k}", "approval_status": "approved",
                            "updated": ts(MILL_DAY - timedelta(days=2), 10), "parts": []})
    for day, group in ((MILL_DAY, REPORT), (MILL_DAY - timedelta(days=1), EARLY)):
        for h, (nest_id, (mat_id, shade, parts)) in enumerate(group.items()):
            nurn = U("nest", nest_id.lower())
            db["materials"][U("material", mat_id)] = {"urn": U("material", mat_id), "id": mat_id, "shade": shade}
            db["parts"][nurn] = []
            for pid, fname in parts:
                tris = make_mesh(rng, "molar")
                pm_urn = U("partmodel", pid.lower())
                vol = round(abs(np.einsum("ij,ij->i", tris[:, 0], np.cross(tris[:, 1], tris[:, 2])).sum()) / 6)
                db["pm"][pm_urn] = {"urn": pm_urn, "name": fname, "original_volume": {"mm3": vol}, "category_name": "Crown"}
                db["parts"][nurn].append({"urn": U("part", pid.lower()), "id": pid, "filename": fname,
                                          "partmodel": {"urn": pm_urn}, "nest_urn": nurn, "stage": {"name": "Sintering"}})
                if fname == "D2 1928819.stl":
                    continue  # not in the folder -> STL NOT FOUND
                if fname == "A3 1926450.stl":
                    tris = tris * 1.05  # edited after milling -> VOLUME MISMATCH
                write_stl(design / "sub" / fname, tris)
                if fname == "B1 1927412.stl":  # same name in another folder, different geometry
                    write_stl(design / "old" / fname, make_mesh(rng, "molar"))
            db["nests"].append({"urn": nurn, "id": nest_id, "approval_status": "approved",
                                "stock_material": U("material", mat_id), "updated": ts(day, 7 + h),
                                "parts": [{"urn": x["urn"]} for x in db["parts"][nurn]],
                                "preferred_stock_shades": [shade]})
    return design, db


def make_handler(db, log):
    state = {"failed_once": False, "signed_with_auth": 0, "signed_ok": 0, "report_503": False}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, obj, headers=None):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            path = urllib.parse.urlparse(self.path).path
            if path == "/integration/v1/auth/token":
                form = urllib.parse.parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
                ok = form.get("client_id") == [CID] and form.get("client_secret") == [SECRET]
                log.append(("token", ok))
                return self._send(200, {"access_token": "tok", "token_type": "Bearer", "expires_in": 3600}) if ok \
                    else self._send(401, {"code": 401, "message": "Invalid client credentials"})
            self._send(404, {"message": "not found"})

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            if u.path.startswith("/signed/"):  # storage bucket: rejects a second auth mechanism
                if self.headers.get("Authorization"):
                    state["signed_with_auth"] += 1
                    return self._send(400, {"message": "Only one auth mechanism allowed"})
                state["signed_ok"] += 1
                body = b"%PDF-1.4 fake report " + u.path.encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/pdf")
                self.end_headers()
                return self.wfile.write(body)
            if self.headers.get("Authorization") != "Bearer tok":
                return self._send(401, {"code": 401, "message": "unauthorized"})
            q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            p = urllib.parse.unquote(u.path).removeprefix("/integration/v1/")
            log.append(("GET", p, q.get("page")))
            page = lambda items: items[int(q.get("page", 0)) * int(q.get("limit", 25)):][:int(q.get("limit", 25))]
            if p == "nests":
                items = [n for n in db["nests"] if n["approval_status"] == q.get("approval_status", n["approval_status"])]
                since = q.get("updated_since", "7_days")
                if since[:1].isdigit() and "T" in since:  # RFC3339 cutoff, strictly after
                    items = [n for n in items if ob.parse_ts(n["updated"]) > ob.parse_ts(since)]
                items.sort(key=lambda n: n["updated"], reverse=q.get("sort", "+authored").startswith("-"))
                return self._send(200, {"items": page(items)})
            if p.startswith("nests/") and p.endswith("/report"):
                if not state["report_503"]:  # "still being generated" once
                    state["report_503"] = True
                    return self._send(503, {"message": "generating"}, {"Retry-After": "0"})
                host = self.headers["Host"]
                self.send_response(302)
                self.send_header("Location", f"http://{host}/signed/{p[6:-7].split(':')[-1]}.pdf?X-Sig=abc")
                self.end_headers()
                return
            if p.startswith("nests/") and p.endswith("/parts"):
                if not state["failed_once"]:  # one transient failure to exercise retry
                    state["failed_once"] = True
                    return self._send(503, {"message": "busy"}, {"Retry-After": "0"})
                return self._send(200, {"items": page(db["parts"].get(p[6:-6], []))})
            if p.startswith("nests/"):
                n = next((n for n in db["nests"] if n["urn"] == p[6:]), None)
                return self._send(200, n) if n else self._send(404, {"message": "no nest"})
            if p.startswith("materials/"):
                return self._send(200, db["materials"][p[10:]])
            if p.startswith("part-models/"):
                return self._send(200, {"items": [db["pm"][p[12:]]]})
            self._send(404, {"message": "not found"})
    H.state = state
    return H


def main():
    tmp = Path(tempfile.mkdtemp())
    try:
        design, db = seed(tmp)
        log = []
        handler = make_handler(db, log)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        client = ob.OqcamClient(f"http://127.0.0.1:{srv.server_address[1]}/integration/v1/", CID, SECRET)

        # default mode: everything approved on the milling day, plus one --add and one bad ID
        found, newer = ob.nests_for_date(client, MILL_DAY)
        nests = {n["id"]: n for n in found}
        day_ids = set(nests)
        extra, missing = ob.resolve_nests(client, ["N-001-5460", "N-001-0000"])
        nests.update(extra)
        rows = ob.build_batch(client, nests, [design], tmp / "batch")
        # explicit mode: QR text and URN
        picked, _ = ob.resolve_nests(client, ["https://panamdl.app.oqcam.com/nests/N-001-5496",
                                              U("nest", "n-001-5999")])
        srv.shutdown()

        by_file = {r["filename"]: r for r in rows}
        reports = sorted(x.name for x in (tmp / "batch" / "reports").glob("*.pdf"))
        checks = {
            "token accepted with special-character secret": ("token", True) in log,
            "milling day selects exactly the 8 nests approved that day": day_ids == set(REPORT),
            "newer nests skipped and counted (230)": newer == 230,
            "nest list paged (page 2 requested)": any(e[:2] == ("GET", "nests") and e[2] == "2" for e in log),
            "--add finds a nest approved the day before": "N-001-5460" in nests,
            "unknown nest reported": missing == ["N-001-0000"],
            "QR text + URN resolve": set(picked) == {"N-001-5496", "N-001-5999"},
            "all 12 parts listed": len(rows) == 12,
            "case + unit parsed (OM1 2 1927722)": (by_file["OM1 2 1927722.stl"]["case"], by_file["OM1 2 1927722.stl"]["unit"]) == ("1927722", 2),
            "puck shade from stock material": by_file["C3 1927085.stl"]["shade_puck"] == "C3",
            "stage recorded": by_file["C3 1927085.stl"]["stage"] == "Sintering",
            "missing STL flagged": "STL NOT FOUND" in by_file["D2 1928819.stl"]["notes"],
            "edited STL flagged by volume": "VOLUME MISMATCH" in by_file["A3 1926450.stl"]["notes"],
            "duplicate filename resolved by volume": "sub" in Path(by_file["B1 1927412.stl"]["stl_source"]).parts
                                                     and not by_file["B1 1927412.stl"]["notes"],
            "shade mismatch flagged": "SHADE MISMATCH" in by_file["A2 1925001.stl"]["notes"],
            "transient 503 on parts retried": sum(1 for e in log if e[0] == "GET" and e[1].endswith("/parts")) > len(nests),
            "9 report PDFs saved (after a 503 retry)": len(reports) == 9 and handler.state["report_503"],
            "token NOT sent to the signed report URL": handler.state["signed_with_auth"] == 0 and handler.state["signed_ok"] == 9,
        }
        lib = cm.build_library(tmp / "batch")
        checks["matcher loads batch (11 usable candidates)"] = len(lib) == 11
        checks["matcher uses puck shade + IDs"] = any(c.part_id == "P-006-9999" and c.shade == "A1" for c in lib)
        print()
        for name, ok in checks.items():
            print(f"  {'PASS' if ok else 'FAIL'}  {name}")
        print(f"\n{sum(checks.values())}/{len(checks)} checks passed")
        sys.exit(0 if all(checks.values()) else 1)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
