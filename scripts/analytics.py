#!/usr/bin/env python3
"""Pipeline analytics over db/jobs.db.

    python scripts/analytics.py [--min-n N]

Reports the funnel, response rate, time-in-stage, and per-source / per-language
breakdowns.

The one rule that matters here: this script refuses to draw a conclusion from a
sample too small to support one. master.md §9 already records the trap -- four
applications, zero responses, both rejections on German-language postings. That is a
story the numbers cannot yet carry, and a dashboard that renders it as "0% response
rate, German postings underperform" would send Nik chasing a pattern that is noise.
Rates below --min-n are shown as raw counts with an explicit NOT YET MEANINGFUL label.
"""
import argparse
import sqlite3
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "db" / "jobs.db"

# Below this, report counts and refuse percentages.
DEFAULT_MIN_N = 12

FUNNEL = ["wishlist", "applied", "phone_screen", "technical_test",
          "interview_1", "interview_2", "offer"]
CLOSED = ["rejected", "withdrawn"]


def bar(n, total, width=24):
    if not total:
        return "." * width
    f = int(round(width * n / total))
    return "#" * f + "." * (width - f)


def rate(num, den, min_n, unit="%"):
    """A percentage, or an honest refusal to compute one."""
    if den == 0:
        return "n/a (no data)"
    if den < min_n:
        return f"{num}/{den}  — NOT YET MEANINGFUL (n<{min_n})"
    return f"{100.0 * num / den:.1f}{unit}  ({num}/{den})"


def section(t):
    print(f"\n{t}\n{'-' * 72}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-n", type=int, default=DEFAULT_MIN_N,
                    help=f"minimum sample before rates are computed (default {DEFAULT_MIN_N})")
    args = ap.parse_args()
    if not DB.exists():
        raise SystemExit(f"no database at {DB}")

    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row

    apps = con.execute("""SELECT a.*, c.name AS company FROM application a
                          JOIN company c ON c.id = a.company_id""").fetchall()
    total = len(apps)
    print(f"\n{'=' * 72}\n  PIPELINE — {total} application(s)"
          f"   generated {datetime.now().strftime('%Y-%m-%d')}\n{'=' * 72}")

    if total == 0:
        print("\n  Empty pipeline. Nothing to report yet.\n")
        return

    stages = Counter(a["stage"] for a in apps)

    section("Funnel")
    for s in FUNNEL:
        n = stages.get(s, 0)
        if n or s in ("wishlist", "applied"):
            print(f"  {s:<16} {bar(n, total)} {n}")
    for s in CLOSED:
        if stages.get(s):
            print(f"  {s:<16} {bar(stages[s], total)} {stages[s]}")

    section("Outcomes")
    sent = sum(1 for a in apps if a["stage"] != "wishlist")
    resp = sum(1 for a in apps if a["response_received"])
    rej = stages.get("rejected", 0)
    interviews = sum(stages.get(s, 0) for s in
                     ("phone_screen", "technical_test", "interview_1", "interview_2", "offer"))
    print(f"  applications sent    {sent}")
    print(f"  responses            {rate(resp, sent, args.min_n)}")
    print(f"  reached interview    {rate(interviews, sent, args.min_n)}")
    print(f"  rejections           {rate(rej, sent, args.min_n)}")

    section("By source")
    by_src = {}
    for a in apps:
        k = a["source"] or "(unrecorded)"
        d = by_src.setdefault(k, {"n": 0, "resp": 0})
        d["n"] += 1
        d["resp"] += 1 if a["response_received"] else 0
    for k, d in sorted(by_src.items(), key=lambda x: -x[1]["n"]):
        print(f"  {k:<20} {d['n']:>3} sent   response: {rate(d['resp'], d['n'], args.min_n)}")

    section("By posting language")
    print("  master.md §9 flags a suspected link between German-language postings and")
    print("  rejections. This is where that gets tested — once n is large enough.")
    by_lang = {}
    for a in apps:
        k = a["jd_language"] or "(unrecorded)"
        d = by_lang.setdefault(k, {"n": 0, "resp": 0, "rej": 0})
        d["n"] += 1
        d["resp"] += 1 if a["response_received"] else 0
        d["rej"] += 1 if a["stage"] == "rejected" else 0
    for k, d in sorted(by_lang.items(), key=lambda x: -x[1]["n"]):
        print(f"  {k:<20} {d['n']:>3} sent   response: {rate(d['resp'], d['n'], args.min_n)}")

    section("Time in stage")
    ev = con.execute("""SELECT application_id, occurred_at, from_stage, to_stage
                        FROM event WHERE kind='stage_change'
                        ORDER BY application_id, occurred_at""").fetchall()
    if not ev:
        print("  No stage_change events logged yet — nothing to measure.")
        print("  Every stage move needs a row in `event`, or this stays empty.")
    else:
        dur = {}
        prev = {}
        for e in ev:
            aid = e["application_id"]
            if aid in prev:
                p_at, p_stage = prev[aid]
                try:
                    days = (datetime.fromisoformat(e["occurred_at"])
                            - datetime.fromisoformat(p_at)).days
                    dur.setdefault(p_stage, []).append(days)
                except ValueError:
                    pass
            prev[aid] = (e["occurred_at"], e["to_stage"])
        for s, ds in sorted(dur.items()):
            print(f"  {str(s):<16} median {sorted(ds)[len(ds) // 2]:>3}d   n={len(ds)}")

    section("Follow-ups due")
    today = datetime.now().strftime("%Y-%m-%d")
    fu = con.execute("""SELECT f.due_on, f.reason, c.name AS company, a.job_title
                        FROM follow_up f
                        JOIN application a ON a.id = f.application_id
                        JOIN company c ON c.id = a.company_id
                        WHERE f.done = 0 ORDER BY f.due_on""").fetchall()
    if not fu:
        print("  none scheduled")
    for f in fu:
        flag = "OVERDUE" if f["due_on"] < today else "due"
        print(f"  {f['due_on']}  {flag:<8} {f['company']} — {f['reason']}")

    section("Documents")
    for r in con.execute("""SELECT kind, COUNT(*) n,
                                   SUM(CASE WHEN audit_passed=1 THEN 1 ELSE 0 END) passed
                            FROM document GROUP BY kind"""):
        print(f"  {r['kind']:<16} {r['n']:>3}   audit recorded pass: {r['passed'] or 0}")

    if total < args.min_n:
        print(f"\n{'=' * 72}")
        print(f"  n = {total}. Rates are withheld below n={args.min_n} on purpose.")
        print(f"  At this size the honest read is: keep applying, do not tune strategy")
        print(f"  on these numbers yet.")
        print(f"{'=' * 72}")
    print()


if __name__ == "__main__":
    main()
