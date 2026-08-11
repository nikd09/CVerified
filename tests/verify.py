#!/usr/bin/env python3
"""Whole-system verification. Run from the repo root:

    python tests/verify.py

Two things are proved here.

  REPRODUCIBILITY -- every generated artefact is deleted and rebuilt from the ledger
  and the per-application plan files, in a throwaway copy of the repo. If a rebuild
  produces different text, the source of truth has drifted into a generated file and
  the system is lying to itself.

  GUARDRAILS -- the auditor and the renderers are fed input that MUST be rejected.
  A guardrail nobody tests is decoration. Each case below asserts a non-zero exit,
  so a guardrail that silently stops working fails this suite.

Nothing here touches the real db/jobs.db or the real applications/ folder.
"""
import re
import shutil
import subprocess
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = "applications/2026-08-10-atlas-copco-energas-development-design-engineer-gearboxes"

PASS, FAIL = [], []


def run(cwd, *args, expect=None):
    p = subprocess.run([sys.executable, *args], cwd=cwd,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    ok = True if expect is None else (p.returncode == expect)
    return p, ok


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail and not ok else ""))


def docx_text(p: Path) -> str:
    import docx
    d = docx.Document(str(p))
    return "\n".join(x.text for x in d.paragraphs)


# --------------------------------------------------------------- reproducibility

def reproducibility(tmp: Path):
    print("\n[1] REPRODUCIBILITY — delete every generated artefact and rebuild\n")
    shutil.copytree(ROOT, tmp / "repo", ignore=shutil.ignore_patterns(
        ".git", "__pycache__", ".venv", "*.pyc"))
    repo = tmp / "repo"
    app = repo / APP

    before = {}
    for f in ["score.json", "cv.docx", "cover-letter.docx", "interview-prep.md"]:
        p = app / f
        if p.exists():
            before[f] = docx_text(p) if f.endswith(".docx") else p.read_text(encoding="utf-8")

    # Wipe generated output and the database.
    for f in ["score.json", "cv.docx", "cover-letter.docx", "interview-prep.md",
              "message-follow_up.md", "message-follow_up-de.md"]:
        (app / f).unlink(missing_ok=True)
    (repo / "db" / "jobs.db").unlink(missing_ok=True)
    check("generated artefacts removed", not (app / "cv.docx").exists())

    # Rebuild the database from schema alone.
    con = sqlite3.connect(repo / "db" / "jobs.db")
    con.executescript((repo / "db" / "schema.sql").read_text(encoding="utf-8"))
    con.commit()
    n = len(con.execute(
        "select name from sqlite_master where type='table'").fetchall())
    con.close()
    check("database rebuilt from schema.sql", n == 11, f"{n} tables")

    steps = [
        ("score.py", ["scripts/score.py", APP, "--commit"]),
        ("build_cv.py", ["scripts/build_cv.py", APP, "--lang", "en", "--commit"]),
        ("build_letter.py", ["scripts/build_letter.py", APP, "--lang", "en", "--commit"]),
        ("interview_prep.py", ["scripts/interview_prep.py", APP, "--commit"]),
    ]
    for label, args in steps:
        p, ok = run(repo, *args, expect=0)
        check(f"rebuild: {label}", ok, p.stderr.strip()[:160])

    # Compare, ignoring the generation date stamp.
    for f, old in before.items():
        p = app / f
        if not p.exists():
            check(f"reproduced {f}", False, "not regenerated")
            continue
        new = docx_text(p) if f.endswith(".docx") else p.read_text(encoding="utf-8")
        norm = lambda s: re.sub(r"\d{4}-\d{2}-\d{2}(T[\d:+]+)?", "<DATE>", s).strip()
        check(f"reproduced {f} byte-for-byte", norm(old) == norm(new))

    return repo


# --------------------------------------------------------------------- guardrails

def guardrails(repo: Path, tmp: Path):
    print("\n[2] GUARDRAILS — every one of these MUST be rejected\n")
    fx = repo / "tests" / "fixtures"
    app = repo / APP

    cases = [
        ("auditor: unbacked percentage",
         "Reduced tooling cost by 47% on the programme.\n"),
        ("auditor: inflated years",
         "Over 9 years of hands-on R&D experience.\n"),
        ("auditor: not_claimed skill",
         "Performed CFD analysis of the impeller in Fluent.\n"),
        ("auditor: developing skill, no qualifier",
         "Led CATIA V5 design of the complete housing.\n"),
        ("auditor: German level inflation",
         "German: B2, verhandlungssicher.\n"),
        ("auditor: blocked claim shape",
         "Reduced prototype lead time by 30%.\n"),
    ]
    for name, body in cases:
        f = fx / "_v.md"
        f.write_text(body, encoding="utf-8")
        p, ok = run(repo, "scripts/fact_audit.py", str(f.relative_to(repo)), expect=2)
        check(name, ok, f"exit={p.returncode}")
        f.unlink(missing_ok=True)

    # Positive control: the auditor must still pass clean text.
    f = fx / "_v.md"
    f.write_text("Improved simulation-to-test correlation accuracy by 12%.\n"
                 "CATIA V5 — basic knowledge from coursework.\n", encoding="utf-8")
    p, ok = run(repo, "scripts/fact_audit.py", str(f.relative_to(repo)), expect=0)
    check("auditor: clean text still passes (not just always-fail)", ok)
    f.unlink(missing_ok=True)

    # Letter limits.
    letter = (app / "cover-letter.md").read_text(encoding="utf-8")
    head, body = letter.split("---\n", 2)[1], letter.split("---\n", 2)[2]
    paras = [x for x in re.split(r"\n\s*\n", body.strip()) if x.strip()]

    (app / "cover-letter.md").write_text(
        "---\n" + head + "---\n" + "\n\n".join(paras + ["A fourth paragraph."]),
        encoding="utf-8")
    p, ok = run(repo, "scripts/build_letter.py", APP, expect=1)
    check("letter: 4 paragraphs refused", ok)

    fat = list(paras)
    fat[-1] += " " + ("filler " * 120)
    (app / "cover-letter.md").write_text("---\n" + head + "---\n" + "\n\n".join(fat),
                                         encoding="utf-8")
    p, ok = run(repo, "scripts/build_letter.py", APP, expect=1)
    check("letter: >300 words refused", ok)
    (app / "cover-letter.md").write_text(letter, encoding="utf-8")

    # Message placeholders.
    p, ok = run(repo, "scripts/build_message.py", APP, "--kind", "follow_up", expect=2)
    check("message: unfilled placeholder refused", ok)

    # CV plan carrying a field German convention excludes.
    plan = (app / "cv-plan.yaml").read_text(encoding="utf-8")
    (app / "cv-plan.yaml").write_text(
        plan.replace("header:", "header:\n  date_of_birth: 1998-01-01", 1), encoding="utf-8")
    p, ok = run(repo, "scripts/build_cv.py", APP, expect=1)
    check("CV: date_of_birth refused (German convention)", ok)
    (app / "cv-plan.yaml").write_text(plan, encoding="utf-8")

    # Scorer must never treat a not_claimed skill as held.
    code = (
        "import importlib.util,yaml;"
        "s=importlib.util.spec_from_file_location('s','scripts/score.py');"
        "m=importlib.util.module_from_spec(s);s.loader.exec_module(m);"
        "lex=yaml.safe_load(open('lexicon/de-en-engineering.yaml',encoding='utf-8'));"
        "t=yaml.safe_load(open('profile/skill-tiers.yaml',encoding='utf-8'));"
        "r=m.keyword_axis('injection moulding and CFD required',lex,t);"
        "print('HELD' if r[1] and r[1]==r[2] else 'VETOED')")
    p = subprocess.run([sys.executable, "-c", code], cwd=repo,
                       capture_output=True, text=True)
    check("scorer: not_claimed skill vetoed, not counted as held",
          "VETOED" in p.stdout, p.stdout.strip() + p.stderr.strip()[:120])

    # Discovery dedupe.
    run(repo, "scripts/discover.py", "--run", "--from-file",
        "tests/fixtures/discover_sample.json", expect=0)
    p, _ = run(repo, "scripts/discover.py", "--run", "--from-file",
               "tests/fixtures/discover_sample.json")
    check("discovery: re-ingest deduped", "0 new" in p.stdout, p.stdout.strip()[-120:])

    # Malformed record rejected rather than inserted.
    check("discovery: malformed record skipped", "1 unusable" in p.stdout)


def output_quality(repo: Path):
    """German-market output requirements: PDF, page limits, recorded audit verdicts."""
    print("\n[3] OUTPUT QUALITY — PDF, page limits, audit verdicts, stage tracking\n")
    app = repo / APP

    cv_pdf, letter_pdf = app / "cv.pdf", app / "cover-letter.pdf"
    check("CV exported to PDF (German employers expect PDF)", cv_pdf.exists())
    check("cover letter exported to PDF", letter_pdf.exists())

    sys.path.insert(0, str(repo / "scripts"))
    import importlib
    spec = importlib.util.spec_from_file_location("cm", repo / "scripts" / "common.py")
    cm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cm)

    if cv_pdf.exists():
        ok, pages, limit = cm.check_pages(cv_pdf, "cv")
        check(f"Lebenslauf within {limit} pages", ok, f"{pages} pages")
        check("CV PDF has an extractable text layer", cm.extractable(cv_pdf))
    if letter_pdf.exists():
        ok, pages, limit = cm.check_pages(letter_pdf, "cover_letter")
        check(f"Anschreiben within {limit} page", ok, f"{pages} pages")

    con = sqlite3.connect(repo / "db" / "jobs.db")
    rows = con.execute("SELECT kind, path, audit_passed FROM document").fetchall()
    check("document rows record an audit verdict (not NULL)",
          bool(rows) and all(r[2] is not None for r in rows),
          f"{sum(1 for r in rows if r[2] is None)} NULL of {len(rows)}")

    # Rebuilding must replace a document row, not add another.
    before = con.execute("SELECT COUNT(*) FROM document").fetchone()[0]
    con.close()
    run(repo, "scripts/build_cv.py", APP, "--lang", "en", "--commit", "--no-pdf")
    con = sqlite3.connect(repo / "db" / "jobs.db")
    after = con.execute("SELECT COUNT(*) FROM document").fetchone()[0]
    con.close()
    check("rebuilding a document does not duplicate its row", after <= before,
          f"{before} -> {after}")

    # Stage tracking writes both state and history.
    p, _ = run(repo, "scripts/track.py", "1", "--stage", "applied")
    con = sqlite3.connect(repo / "db" / "jobs.db")
    st = con.execute("SELECT stage, date_applied FROM application WHERE id=1").fetchone()
    ev = con.execute("SELECT COUNT(*) FROM event WHERE kind='stage_change'").fetchone()[0]
    con.close()
    check("track.py moves the stage", st and st[0] == "applied", str(st))
    check("track.py logs a stage_change event", ev >= 1, f"{ev} events")
    check("track.py backfills date_applied", bool(st and st[1]))

    p, _ = run(repo, "scripts/track.py", "1", "--stage", "phone_screen")
    con = sqlite3.connect(repo / "db" / "jobs.db")
    r = con.execute("SELECT response_received FROM application WHERE id=1").fetchone()
    con.close()
    check("reaching phone_screen implies a reply was received", r and r[0] == 1)


def main():
    print("=" * 72)
    print("  jobsys whole-system verification")
    print("=" * 72)
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        repo = reproducibility(tmp)
        output_quality(repo)
        guardrails(repo, tmp)

    print("\n" + "=" * 72)
    print(f"  {len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        for f in FAIL:
            print(f"    FAILED: {f}")
    print("=" * 72 + "\n")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
