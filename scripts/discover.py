#!/usr/bin/env python3
"""Job discovery feed — saved queries, fetch, dedupe, insert as wishlist.

    python scripts/discover.py --check
    python scripts/discover.py --add-query "NRW Konstruktion" --was "Konstruktionsingenieur" \
                               --wo "Duesseldorf" --umkreis 50
    python scripts/discover.py --list
    python scripts/discover.py --run [--label "NRW Konstruktion"] [--dry-run]
    python scripts/discover.py --run --from-file tests/fixtures/discover_sample.json

Saved queries live in db/jobs.db:saved_query. Hits are deduped on
application.external_ref (the source's own reference number) and inserted at stage
'wishlist' — discovery never marks anything applied.

  ---------------------------------------------------------------------------
  STATUS OF THE ARBEITSAGENTUR ADAPTER: UNVERIFIED.

  Every endpoint on rest.arbeitsagentur.de returned HTTP 403 from the machine this
  was written on, including the OAuth token endpoint with no credentials attached,
  while www.arbeitsagentur.de served fine. That signature is edge blocking — WAF,
  geo, or TLS fingerprinting of the Python client — not a wrong key.

  The adapter below is written to the documented contract but has NEVER returned a
  live record here. Run `--check` from your own network before trusting it. If it
  403s there too, the feed still works: `--from-file` ingests a saved JSON payload,
  and everything downstream of the fetch is tested and working.
  ---------------------------------------------------------------------------
"""
import argparse
import json
import sqlite3
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "db" / "jobs.db"

API_BASE = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v4/jobs"
API_KEY = "jobboerse-jobsuche"
UA = "Mozilla/5.0 (compatible; jobsys/1.0)"


def con():
    if not DB.exists():
        sys.exit(f"no database at {DB} — create it from db/schema.sql first")
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    return c


# --------------------------------------------------------------------------- fetch

def fetch_arbeitsagentur(params: dict, size=25, page=1):
    """Returns (records, error). Never raises — a dead feed must not kill the run."""
    q = {k: v for k, v in params.items() if v not in (None, "")}
    q.update({"size": size, "page": page})
    url = API_BASE + "?" + urllib.parse.urlencode(q)
    req = urllib.request.Request(url, headers={
        "X-API-Key": API_KEY, "Accept": "application/json", "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r).get("stellenangebote") or [], None
    except urllib.error.HTTPError as e:
        return [], f"HTTP {e.code} from {urllib.parse.urlsplit(url).netloc}"
    except Exception as e:
        return [], f"{type(e).__name__}: {e}"


def normalise(rec: dict) -> dict:
    """Map one Arbeitsagentur record onto our application columns.

    Field names follow their documented schema. Kept in one place so that when the
    payload shape turns out to differ, exactly one function needs editing.
    """
    ort = rec.get("arbeitsort") or {}
    loc = ", ".join(x for x in [ort.get("ort"), ort.get("region")] if x)
    return {
        "external_ref": rec.get("refnr") or rec.get("hashId"),
        "job_title": (rec.get("titel") or rec.get("beruf") or "").strip(),
        "company": (rec.get("arbeitgeber") or "(unnamed employer)").strip(),
        "location": loc or None,
        "date_added": (rec.get("aktuelleVeroeffentlichungsdatum") or "")[:10]
                      or datetime.now().strftime("%Y-%m-%d"),
        "jd_language": "de",   # Arbeitsagentur postings are German unless proven otherwise
        "source": "Arbeitsagentur",
    }


# --------------------------------------------------------------------------- store

def insert(c, row, dry=False):
    """Returns 'new' | 'dup' | 'skip'. Dedupe is on external_ref."""
    if not row["external_ref"] or not row["job_title"]:
        return "skip"
    hit = c.execute("SELECT id FROM application WHERE external_ref = ?",
                    (row["external_ref"],)).fetchone()
    if hit:
        return "dup"
    if dry:
        return "new"
    c.execute("INSERT OR IGNORE INTO company (name, location) VALUES (?,?)",
              (row["company"], row["location"]))
    cid = c.execute("SELECT id FROM company WHERE name = ?", (row["company"],)).fetchone()[0]
    c.execute("""INSERT INTO application (company_id, job_title, location, jd_language,
                                          source, external_ref, date_added, stage)
                 VALUES (?,?,?,?,?,?,?,'wishlist')""",
              (cid, row["job_title"], row["location"], row["jd_language"],
               row["source"], row["external_ref"], row["date_added"]))
    return "new"


# --------------------------------------------------------------------------- cli

def cmd_check():
    print("\nArbeitsagentur connectivity check")
    print("-" * 60)
    recs, err = fetch_arbeitsagentur({"was": "Konstruktionsingenieur",
                                      "wo": "Duesseldorf", "umkreis": 50}, size=1)
    if err:
        print(f"  FAILED: {err}")
        print("\n  The adapter is unverified — see the module docstring. If you get 403")
        print("  here too, use the offline path instead:")
        print("    1. open www.arbeitsagentur.de/jobsuche in a browser")
        print("    2. save the API response JSON")
        print("    3. python scripts/discover.py --run --from-file <that file>")
        print("  Everything after the fetch is tested and works.\n")
        return 1
    print(f"  OK — {len(recs)} record(s) returned. Adapter is live.\n")
    return 0


def cmd_add(a):
    c = con()
    params = json.dumps({"was": a.was, "wo": a.wo, "umkreis": a.umkreis})
    c.execute("INSERT INTO saved_query (label, source, params) VALUES (?,?,?)",
              (a.add_query, "Arbeitsagentur", params))
    c.commit()
    print(f"\nsaved query '{a.add_query}': {params}\n")
    c.close()


def cmd_list():
    c = con()
    rows = c.execute("SELECT * FROM saved_query ORDER BY id").fetchall()
    if not rows:
        print("\nno saved queries — add one with --add-query\n")
    for r in rows:
        flag = "active" if r["active"] else "off"
        print(f"  [{r['id']}] {r['label']:<24} {flag:<7} {r['source']:<16} "
              f"{r['params']}  last_run={r['last_run'] or 'never'}")
    print()
    c.close()


def cmd_run(a):
    c = con()
    if a.from_file:
        payload = json.loads(Path(a.from_file).read_text(encoding="utf-8"))
        batches = [("(file) " + Path(a.from_file).name, None,
                    payload.get("stellenangebote") or payload, None)]
    else:
        qs = c.execute(
            "SELECT * FROM saved_query WHERE active = 1"
            + (" AND label = ?" if a.label else ""),
            (a.label,) if a.label else ()).fetchall()
        if not qs:
            print("\nno active saved queries matched — use --list\n")
            return 1
        batches = []
        for q in qs:
            recs, err = fetch_arbeitsagentur(json.loads(q["params"]))
            batches.append((q["label"], q["id"], recs, err))

    tot = {"new": 0, "dup": 0, "skip": 0}
    failed = 0
    for label, qid, recs, err in batches:
        if err:
            print(f"\n  {label}: FETCH FAILED — {err}")
            failed += 1
            continue
        counts = {"new": 0, "dup": 0, "skip": 0}
        for rec in recs:
            counts[insert(c, normalise(rec), a.dry_run)] += 1
        for k in tot:
            tot[k] += counts[k]
        print(f"\n  {label}: {counts['new']} new, {counts['dup']} already known, "
              f"{counts['skip']} unusable  (of {len(recs)})")
        if qid and not a.dry_run:
            c.execute("UPDATE saved_query SET last_run = ? WHERE id = ?",
                      (datetime.now().strftime("%Y-%m-%d"), qid))

    if not a.dry_run:
        c.commit()
    print(f"\n  total: {tot['new']} new wishlist entries"
          + ("   [DRY RUN — nothing written]" if a.dry_run else ""))
    if failed:
        print(f"  {failed} quer(y/ies) failed to fetch — run --check to diagnose")
    print()
    c.close()
    return 2 if failed and not tot["new"] else 0


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--check", action="store_true")
    p.add_argument("--add-query", metavar="LABEL")
    p.add_argument("--was", default="")
    p.add_argument("--wo", default="")
    p.add_argument("--umkreis", type=int, default=50)
    p.add_argument("--list", action="store_true")
    p.add_argument("--run", action="store_true")
    p.add_argument("--label")
    p.add_argument("--from-file")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()

    if a.check:
        return cmd_check()
    if a.add_query:
        return cmd_add(a)
    if a.list:
        return cmd_list()
    if a.run:
        return cmd_run(a)
    p.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
