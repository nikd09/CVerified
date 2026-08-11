#!/usr/bin/env python3
"""Move applications through the pipeline and log the events behind it.

    python scripts/track.py --list
    python scripts/track.py 1 --stage applied
    python scripts/track.py 1 --response
    python scripts/track.py 1 --note "recruiter called, asked about start date"
    python scripts/track.py 1 --interview phone --at 2026-09-03 \
                              --questions "load cases in the gear FEA; start date"

Until this existed nothing wrote to the `event` table, so time-in-stage analytics had
no data and the only way to move an application was hand-written SQL. Every stage
change here writes BOTH the new stage and an event row -- the stage is the current
state, the event log is how long it took to get there, and the second is the part that
tells Nik whether a company has gone quiet.

Interview answers are stored because interview.questions_asked feeds the next round's
prep sheet. A question asked once tends to be asked again.
"""
import argparse
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "db" / "jobs.db"

STAGES = ["wishlist", "applied", "phone_screen", "technical_test",
          "interview_1", "interview_2", "offer", "rejected", "withdrawn", "waiting"]

# Reaching any of these means the employer replied. Setting response_received here
# rather than relying on Nik to remember keeps the analytics honest.
IMPLIES_RESPONSE = {"phone_screen", "technical_test", "interview_1", "interview_2",
                    "offer", "rejected"}


def con():
    if not DB.exists():
        sys.exit(f"no database at {DB}")
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    return c


def cmd_list(c):
    rows = c.execute("""SELECT a.id, a.job_title, a.stage, a.date_added, a.date_applied,
                               a.response_received, c.name AS company
                        FROM application a JOIN company c ON c.id = a.company_id
                        ORDER BY a.id""").fetchall()
    if not rows:
        print("\nno applications yet\n")
        return
    print()
    for r in rows:
        resp = "replied" if r["response_received"] else "-"
        print(f"  [{r['id']:>3}] {r['stage']:<15} {resp:<8} "
              f"{r['company'][:28]:<28} {r['job_title'][:38]}")
    print()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("app_id", nargs="?", type=int)
    p.add_argument("--list", action="store_true")
    p.add_argument("--stage", choices=STAGES)
    p.add_argument("--response", action="store_true",
                   help="mark that the employer replied")
    p.add_argument("--note")
    p.add_argument("--interview", metavar="KIND",
                   help="phone | video | onsite | technical | hr")
    p.add_argument("--at", help="ISO date for the interview")
    p.add_argument("--questions", help="questions asked — feeds the next prep sheet")
    p.add_argument("--outcome")
    a = p.parse_args()

    c = con()
    if a.list or a.app_id is None:
        cmd_list(c)
        return 0

    row = c.execute("""SELECT a.*, c.name AS company FROM application a
                       JOIN company c ON c.id = a.company_id WHERE a.id = ?""",
                    (a.app_id,)).fetchone()
    if not row:
        sys.exit(f"no application with id {a.app_id}")
    today = datetime.now().strftime("%Y-%m-%d")
    did = []

    if a.stage:
        old = row["stage"]
        if old == a.stage:
            print(f"  already at '{a.stage}' — no change, no event logged")
        else:
            c.execute("UPDATE application SET stage = ? WHERE id = ?", (a.stage, a.app_id))
            c.execute("""INSERT INTO event (application_id, occurred_at, kind,
                                            from_stage, to_stage)
                         VALUES (?,?,?,?,?)""",
                      (a.app_id, today, "stage_change", old, a.stage))
            did.append(f"stage {old} -> {a.stage}")
            # First move out of wishlist is the application date.
            if old == "wishlist" and not row["date_applied"]:
                c.execute("UPDATE application SET date_applied = ? WHERE id = ?",
                          (today, a.app_id))
                did.append(f"date_applied set to {today}")
            if a.stage in IMPLIES_RESPONSE and not row["response_received"]:
                c.execute("UPDATE application SET response_received = 1 WHERE id = ?",
                          (a.app_id,))
                did.append("response_received set (stage implies a reply)")

    if a.response and not row["response_received"]:
        c.execute("UPDATE application SET response_received = 1 WHERE id = ?", (a.app_id,))
        c.execute("""INSERT INTO event (application_id, occurred_at, kind, detail)
                     VALUES (?,?,?,?)""",
                  (a.app_id, today, "note", "response received"))
        did.append("response_received set")

    if a.note:
        c.execute("""INSERT INTO event (application_id, occurred_at, kind, detail)
                     VALUES (?,?,?,?)""", (a.app_id, today, "note", a.note))
        did.append("note logged")

    if a.interview:
        c.execute("""INSERT INTO interview (application_id, scheduled_at, kind,
                                            questions_asked, outcome)
                     VALUES (?,?,?,?,?)""",
                  (a.app_id, a.at or today, a.interview, a.questions, a.outcome))
        c.execute("""INSERT INTO event (application_id, occurred_at, kind, detail)
                     VALUES (?,?,?,?)""",
                  (a.app_id, a.at or today, "interview", f"{a.interview} interview"))
        did.append(f"{a.interview} interview recorded")
        if a.questions:
            did.append("questions stored — they will surface in the next prep sheet")

    c.commit()
    print(f"\n  [{a.app_id}] {row['company']} — {row['job_title']}")
    for d in did or ["nothing to do — pass --stage, --response, --note or --interview"]:
        print(f"    {d}")
    print()
    c.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
