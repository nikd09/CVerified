#!/usr/bin/env python3
"""Generate an interview prep sheet for one application.

    python scripts/interview_prep.py applications/<slug> [--commit]

Reads  <slug>/requirements.yaml, <slug>/score.json, <slug>/jd.md
       templates/interview-questions.yaml
       profile/metrics.yaml, profile/skill-tiers.yaml
Writes <slug>/interview-prep.md

Three sources are merged:
  1. GAP PROBES      -- one per unmatched must-have. An interviewer reads the same
                        posting; the requirements Nik cannot evidence are exactly the
                        ones that get probed.
  2. METRIC DEFENCE  -- one per metric appearing in this application's CV plan, built
                        from that metric's `caveat:` in metrics.yaml. Those caveats were
                        written as interview warnings; this surfaces them at the moment
                        they are needed.
  3. BANK QUESTIONS  -- from templates/interview-questions.yaml, selected by `when:`.

The output is deliberately NOT scripted answers. It gives the question, why it is
coming, and the ledger material he is allowed to draw on.
"""
import argparse
import json
import re
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
BANK = ROOT / "templates" / "interview-questions.yaml"
DB = ROOT / "db" / "jobs.db"


def load(p: Path):
    return yaml.safe_load(p.read_text(encoding="utf-8"))


def domains_present(app_dir: Path, score: dict) -> set:
    """Lexicon concepts the posting actually asks for, plus derived flags."""
    d = set(score.get("keywords", {}).get("in_posting", []))
    gaps = " ".join(score.get("must_haves", {}).get("gaps", [])).lower()
    flags = set()
    if re.search(r"\bapi\b|atex|\biec\b|standard", gaps):
        flags.add("gap_standards")
    return d, flags


def metrics_used(plan_path: Path, metrics: dict) -> list:
    """Which ledger numbers appear in the CV we are actually sending."""
    if not plan_path.exists():
        return []
    text = plan_path.read_text(encoding="utf-8").lower()
    used = []
    for m in metrics.get("metrics", []):
        if str(m.get("status")) != "confirmed":
            continue
        nums = re.findall(r"\d+(?:[.,]\d+)?", str(m.get("value", "")))
        if any(n in text for n in nums if len(n) > 1):
            used.append(m)
    return used


def selected(bank, doms, flags):
    out = []
    for q in bank.get("questions", []):
        w = str(q.get("when", "always"))
        if w == "always" or w in flags:
            out.append(q)
        elif w.startswith("domain:") and w.split(":", 1)[1] in doms:
            out.append(q)
        elif w == "degree_incomplete":
            out.append(q)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("app_dir")
    ap.add_argument("--commit", action="store_true")
    args = ap.parse_args()

    app_dir = Path(args.app_dir).resolve()
    reqs_p, score_p = app_dir / "requirements.yaml", app_dir / "score.json"
    for p in (reqs_p, score_p):
        if not p.exists():
            sys.exit(f"missing {p} — run scripts/score.py first")

    parsed = load(reqs_p)
    score = json.loads(score_p.read_text(encoding="utf-8"))
    metrics = load(ROOT / "profile" / "metrics.yaml")
    tiers = load(ROOT / "profile" / "skill-tiers.yaml")
    bank = load(BANK)
    meta = parsed.get("application", {})

    doms, flags = domains_present(app_dir, score)
    used = metrics_used(app_dir / "cv-plan.yaml", metrics)
    picked = selected(bank, doms, flags)

    gap_reqs = [r for r in parsed.get("requirements", [])
                if r.get("kind") == "must" and r.get("matched") != 1]
    nice_gaps = [r for r in parsed.get("requirements", [])
                 if r.get("kind") == "nice" and r.get("matched") != 1]

    L = []
    a = L.append
    a(f"# Interview prep — {meta.get('company')}")
    a(f"\n**Role:** {meta.get('title')}  ")
    # The fit percentage deliberately stays out of this document. It lives in score.json,
    # it is a number about a match rather than about Nik, and walking into a room holding
    # "I am a 59%" helps nobody. The must-have fraction is the part that is actionable.
    a(f"**Must-haves evidenced:** {score['must_haves']['met']} of "
      f"{score['must_haves']['of']}  ")
    a(f"**Generated:** {datetime.now().strftime('%Y-%m-%d')}\n")
    a("> Not a script. Rehearsed paragraphs sound rehearsed. This is the question, why")
    a("> it is coming, and the ledger material you may draw on. Nothing here may be")
    a("> stretched beyond what `profile/` supports — that rule does not relax in a room.\n")

    a("\n## 1. Gap probes — expect every one of these\n")
    a("An interviewer reads the same posting you did. These are the requirements you")
    a("cannot evidence, so these are the questions.\n")
    for r in gap_reqs:
        a(f"\n### ✗ {r['text']}")
        a(f"\n*Category:* {r.get('category', '—')}  ")
        a(f"*Honest position:* {' '.join(str(r.get('note', '')).split())}\n")
        a("**How to handle:** name the gap in one sentence, then move immediately to the")
        a("nearest thing you have actually done. Do not pad, and do not claim adjacency")
        a("you cannot defend under a follow-up question.\n")
    for r in nice_gaps:
        a(f"\n### ~ {r['text']}  *(nice-to-have)*")
        a(f"\n{' '.join(str(r.get('note', '')).split())}\n")

    a("\n## 2. Metric defence — every number on your CV is a question\n")
    if not used:
        a("_No ledger metrics detected in this application's CV plan._\n")
    for m in used:
        a(f"\n### {m['value']} — {m.get('claim', '')}")
        a(f"\n*Source:* {m.get('source', '—')}  ")
        if m.get("tools"):
            a(f"*Tools:* {', '.join(m['tools'])}  ")
        cav = " ".join(str(m.get("caveat", "")).split())
        if cav:
            a(f"\n**Be ready for:** {cav}\n")

    a("\n## 3. Standard questions for this market\n")
    for cat, label in [("hr", "HR and German-market"), ("language", "Language"),
                       ("risk", "Structural risk"), ("technical", "Technical")]:
        qs = [q for q in picked if q.get("category") == cat]
        if not qs:
            continue
        a(f"\n### {label}\n")
        for q in qs:
            a(f"\n**{q.get('en')}**  ")
            if q.get("de"):
                a(f"*DE:* {q['de']}  ")
            a(f"\n*Material:* {' '.join(str(q.get('material', '—')).split())}  ")
            if q.get("trap"):
                a(f"\n*Watch out:* {' '.join(str(q['trap']).split())}\n")

    a("\n## 4. Questions to ask them\n")
    for q in [q for q in picked if q.get("category") == "reverse"]:
        a(f"- {q.get('en')}" + (f"  \n  _{q['note']}_" if q.get("note") else ""))

    a("\n\n## 5. Hard limits — DO NOT CLAIM\n")
    a("Say none of the following, whatever the question, however friendly the room.\n")
    for s in tiers.get("not_claimed", []):
        a(f"- DO NOT CLAIM: {s}")
    a("\nAnd for partial skills, keep the qualifier attached — DO NOT CLAIM more than:\n")
    for item in tiers.get("developing", []) or []:
        ph = " ".join(str(item.get("phrasing", item.get("action", ""))).split())
        a(f"- DO NOT CLAIM beyond `{item.get('name')}` — {ph or 'honest qualifier required'}")

    out = app_dir / "interview-prep.md"
    out.write_text("\n".join(L) + "\n", encoding="utf-8")
    print(f"\nwrote {out.relative_to(ROOT)}")
    print(f"  {len(gap_reqs)} gap probe(s), {len(used)} metric defence(s), "
          f"{len(picked)} bank question(s)")

    # Audit the prep sheet too. It is not sent to an employer, but it is what Nik
    # rehearses from — an unbacked number here becomes an unbacked number said aloud.
    passed, violations = common.audit(out)
    print(f"  fact-audit: {'PASS' if passed else 'FAIL'}")
    for v in violations:
        print(f"    x {v}")

    if args.commit:
        aid = common.latest_application_id()
        if aid is not None:
            common.log_document(aid, "other", "en", "interview_prep",
                                out.relative_to(ROOT), passed)
            print(f"  logged in db/jobs.db:document (application {aid}, "
                  f"audit_passed={int(passed)})")
    print()
    return 0 if passed else 2


if __name__ == "__main__":
    sys.exit(main() or 0)
