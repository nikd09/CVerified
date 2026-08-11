#!/usr/bin/env python3
"""Generate a short outbound message for an application.

    python scripts/build_message.py applications/<slug> --kind follow_up
                                    [--lang en|de] [--set key=value ...]
                                    [--schedule] [--commit]
    python scripts/build_message.py --list

Reads  templates/messages.yaml, <slug>/requirements.yaml, db/jobs.db
Writes <slug>/message-<kind>[-de].md

Unfilled placeholders are a hard error, never a guess: a message that goes out with
"{hook}" in it is worse than no message, and a message where the tool invented the hook
is worse still. --set supplies the human-judgement fields.

--schedule adds a row to db/jobs.db:follow_up so the reminder outlives this terminal.
"""
import argparse
import re
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TPL = ROOT / "templates" / "messages.yaml"
DB = ROOT / "db" / "jobs.db"


def load(p: Path):
    return yaml.safe_load(p.read_text(encoding="utf-8"))


def app_row(con, company, title):
    con.row_factory = sqlite3.Row
    return con.execute(
        """SELECT a.*, c.name AS company FROM application a
           JOIN company c ON c.id = a.company_id
           WHERE c.name = ? AND a.job_title = ?
           ORDER BY a.id DESC LIMIT 1""", (company, title)).fetchone()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("app_dir", nargs="?")
    ap.add_argument("--kind")
    ap.add_argument("--lang", choices=["en", "de"], default="en")
    ap.add_argument("--set", action="append", default=[], metavar="key=value")
    ap.add_argument("--schedule", action="store_true")
    ap.add_argument("--commit", action="store_true")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()

    tpl = load(TPL)
    if args.list or not args.app_dir or not args.kind:
        print("\navailable message kinds:")
        for k, v in tpl["messages"].items():
            langs = "en/de" if v.get("body_de") else "en"
            print(f"  {k:<16} {v['label']}  [{langs}]")
        print()
        return 0 if args.list else 2

    if args.kind not in tpl["messages"]:
        sys.exit(f"unknown kind '{args.kind}' — run with --list")
    msg = tpl["messages"][args.kind]

    body_key = f"body_{args.lang}"
    if body_key not in msg:
        sys.exit(f"'{args.kind}' has no {args.lang} variant — available: "
                 f"{[k[5:] for k in msg if k.startswith('body_')]}")

    app_dir = Path(args.app_dir).resolve()
    meta = load(app_dir / "requirements.yaml").get("application", {})

    fields = {
        "name": "Nikhil Deshmukh",
        "title": re.sub(r"\s*\(m/f/d\)\s*", " ", meta.get("title", "")).strip(" —-"),
        "company": meta.get("company", ""),
        "contact": "Sir or Madam",
        "date_applied": "",
    }

    if DB.exists():
        con = sqlite3.connect(DB)
        row = app_row(con, meta.get("company"), meta.get("title"))
        if row:
            fields["date_applied"] = row["date_applied"] or ""
            c = con.execute(
                "SELECT name FROM contact WHERE application_id = ? LIMIT 1",
                (row["id"],)).fetchone()
            if c and c[0]:
                fields["contact"] = c[0]
        con.close()

    for pair in args.set:
        if "=" not in pair:
            sys.exit(f"--set expects key=value, got '{pair}'")
        k, v = pair.split("=", 1)
        fields[k.strip()] = v.strip()

    body = msg[body_key]
    subject = msg.get(f"subject_{args.lang}") or msg.get("subject_en", "")

    needed = set(re.findall(r"\{(\w+)\}", body + subject))
    missing = sorted(n for n in needed if not str(fields.get(n, "")).strip())
    if missing:
        print(f"\nrefusing to render — {len(missing)} placeholder(s) need a human "
              f"decision, and this tool will not invent them:\n", file=sys.stderr)
        for n in missing:
            print(f"    --set {n}=\"...\"", file=sys.stderr)
        print(f"\n  e.g. --set hook=\"the plain-bearing side of the role\"\n",
              file=sys.stderr)
        return 2

    rendered = f"**Subject:** {subject.format(**fields)}\n\n---\n\n" \
               + body.format(**fields).rstrip() + "\n"

    suffix = "-de" if args.lang == "de" else ""
    out = app_dir / f"message-{args.kind}{suffix}.md"
    out.write_text(rendered, encoding="utf-8")

    print(f"\nwrote {out.relative_to(ROOT)}")
    if args.lang == "de":
        print("\n  ! " + " ".join(str(tpl["de_warning"]).split()) + "\n")

    if args.schedule and DB.exists():
        days = msg.get("default_days", 14)
        due = (datetime.now() + timedelta(days=days)).strftime("%Y-%m-%d")
        con = sqlite3.connect(DB)
        row = app_row(con, meta.get("company"), meta.get("title"))
        if row:
            con.execute(
                "INSERT INTO follow_up (application_id, due_on, reason) VALUES (?,?,?)",
                (row["id"], due, f"{args.kind}: {msg['label']}"))
            con.commit()
            print(f"  follow-up scheduled in db/jobs.db for {due} ({days} days)")
        con.close()

    if args.commit and DB.exists():
        con = sqlite3.connect(DB)
        row = app_row(con, meta.get("company"), meta.get("title"))
        if row:
            con.execute(
                """INSERT INTO event (application_id, occurred_at, kind, detail)
                   VALUES (?,?,?,?)""",
                (row["id"], datetime.now().strftime("%Y-%m-%d"), "note",
                 f"drafted {args.kind} message ({args.lang})"))
            con.commit()
            print(f"  logged in db/jobs.db:event")
        con.close()
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
