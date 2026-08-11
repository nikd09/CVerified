#!/usr/bin/env python3
"""Deterministic 4-axis fit score for one application.

    python scripts/score.py applications/<slug> [--phase before|after] [--commit]

Reads  <slug>/jd.md          raw posting
       <slug>/requirements.yaml   parsed requirements (kind / matched / evidence_ref)
       profile/*                  the fact ledger
       lexicon/de-en-engineering.yaml

Writes <slug>/score.json, and with --commit a row into db/jobs.db:score.

Axes
  must_have_cov   matched must-haves / all must-haves
  nice_have_cov   matched nice-to-haves / all nice-to-haves
  keyword_match   lexicon terms in the posting that Nik holds at core|working
                  / all lexicon terms in the posting
  title_match     job-title tokens evidenced anywhere in the ledger / all title tokens

The score is advisory. It never edits the ledger, and a matched requirement is only
counted when it carries an evidence_ref -- an unsourced match is treated as a gap.
"""
import argparse
import json
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "db" / "jobs.db"

WEIGHTS = {"must_have_cov": 0.45, "keyword_match": 0.25,
           "title_match": 0.15, "nice_have_cov": 0.15}

# Below this many lexicon terms in a posting, the keyword ratio is noise -- 1 of 1 term
# is not "100% keyword coverage". The axis is then reported but dropped from the total,
# and its weight is shared out over the axes that do have a real denominator.
MIN_KEYWORDS_FOR_CONFIDENCE = 5

# Dropped before title matching: gender markers, seniority noise, connectives.
TITLE_STOPWORDS = {
    "m", "f", "d", "w", "x", "mfd", "mwd", "and", "or", "the", "of", "for", "in",
    "a", "an", "senior", "junior", "lead", "principal", "staff", "gmbh", "ag",
    "engineer", "engineering",  # too generic to discriminate; every target role has it
}


def load_yaml(path: Path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def ledger_corpus() -> str:
    """Positive evidence only, as one lowercase blob.

    master.md §7 (forbidden wording) and §8 (known weaknesses) are cut out. Both
    sections quote the claims Nik may NOT make; grepping them for evidence would let
    a banned phrase count as proof of the very skill it bans.
    """
    master = (ROOT / "profile" / "master.md").read_text(encoding="utf-8")
    cut = re.search(r"^##\s*7\.", master, re.M)
    if cut:
        master = master[: cut.start()]
    parts = [
        master,
        (ROOT / "profile" / "metrics.yaml").read_text(encoding="utf-8"),
    ]
    return "\n".join(parts).lower()


def surfaces_of(term: dict) -> list:
    """Every written form of a lexicon concept, lowercased.

    Fields are authored with slashes for readability ("FEA / FEM",
    "CAD / mechanical design"), so each alternative is split out -- otherwise the
    matcher looks for the literal string "fea / fem" and never fires. Same convention
    as aliases() in fact_audit.py.
    """
    raw = [term.get("en"), term.get("de"), term.get("canonical", "").replace("_", " ")]
    raw += term.get("de_variants") or []
    raw += term.get("en_variants") or []
    out = []
    for field in raw:
        if not field:
            continue
        for piece in str(field).split("/"):
            piece = piece.split("(")[0].strip().lower()
            if len(piece) > 2:
                out.append(piece)
    return sorted(set(out))


def tier_blobs(tiers: dict, *names) -> list:
    out = []
    for tier in names:
        for item in tiers.get(tier, []) or []:
            if isinstance(item, dict):
                out.append(" ".join(str(v) for v in item.values() if v is not None).lower())
            else:
                out.append(str(item).lower())
    return out


def keyword_axis(jd_text: str, lexicon: dict, tiers: dict):
    """Which lexicon concepts does the posting ask for, and does Nik hold them?

    Precedence matters: `not_claimed` is checked first and vetoes everything. Those
    strings appear in the ledger precisely because they are forbidden, so a naive
    substring search over the ledger scores them as held -- the exact inversion of
    what the tier means.
    """
    jd = jd_text.lower()
    corpus = ledger_corpus()
    forbidden = tier_blobs(tiers, "not_claimed")
    claimable = tier_blobs(tiers, "core", "working")

    present, matched, missing, vetoed = [], [], [], []
    for term in lexicon.get("terms", []):
        surfaces = surfaces_of(term)
        if not any(re.search(r"\b" + re.escape(s) + r"\b", jd) for s in surfaces):
            continue

        present.append(term["canonical"])
        if any(s in blob for s in surfaces for blob in forbidden):
            vetoed.append(term["canonical"])
            missing.append(term["canonical"])
            continue
        holds = any(s in blob for s in surfaces for blob in claimable) \
            or any(re.search(r"\b" + re.escape(s) + r"\b", corpus) for s in surfaces)
        (matched if holds else missing).append(term["canonical"])

    score = len(matched) / len(present) if present else 0.0
    return score, present, matched, missing, vetoed


def title_axis(title: str):
    corpus = ledger_corpus()
    tokens = [t for t in re.findall(r"[a-zA-Z]+", title.lower())
              if t not in TITLE_STOPWORDS and len(t) > 2]
    if not tokens:
        return 0.0, [], []
    hit = [t for t in tokens if re.search(r"\b" + re.escape(t) + r"\w*", corpus)]
    miss = [t for t in tokens if t not in hit]
    return len(hit) / len(tokens), hit, miss


def coverage(reqs, kind):
    """A match counts only if it is sourced. Unsourced 'matched: 1' is a gap."""
    subset = [r for r in reqs if r.get("kind") == kind]
    if not subset:
        return None, [], []
    met = [r for r in subset if r.get("matched") == 1 and r.get("evidence_ref")]
    gaps = [r for r in subset if r not in met]
    return len(met) / len(subset), met, gaps


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("app_dir")
    ap.add_argument("--phase", choices=["before", "after"], default="before")
    ap.add_argument("--commit", action="store_true", help="write a row into db/jobs.db")
    args = ap.parse_args()

    app_dir = Path(args.app_dir).resolve()
    reqs_path = app_dir / "requirements.yaml"
    jd_path = app_dir / "jd.md"
    for p in (reqs_path, jd_path):
        if not p.exists():
            sys.exit(f"missing {p}")

    parsed = load_yaml(reqs_path)
    meta = parsed.get("application", {})
    reqs = parsed.get("requirements", []) or []
    lexicon = load_yaml(ROOT / "lexicon" / "de-en-engineering.yaml")
    tiers = load_yaml(ROOT / "profile" / "skill-tiers.yaml")
    jd_text = jd_path.read_text(encoding="utf-8")

    must_cov, must_met, must_gaps = coverage(reqs, "must")
    nice_cov, nice_met, nice_gaps = coverage(reqs, "nice")
    kw, kw_present, kw_matched, kw_missing, kw_vetoed = keyword_axis(jd_text, lexicon, tiers)
    tm, tm_hit, tm_miss = title_axis(meta.get("title", ""))

    axes = {"must_have_cov": must_cov if must_cov is not None else 0.0,
            "nice_have_cov": nice_cov if nice_cov is not None else 0.0,
            "keyword_match": kw, "title_match": tm}

    low_conf = len(kw_present) < MIN_KEYWORDS_FOR_CONFIDENCE
    weights = dict(WEIGHTS)
    if low_conf:
        spare = weights.pop("keyword_match")
        share = spare / len(weights)
        weights = {k: v + share for k, v in weights.items()}
    total = sum(axes[k] * w for k, w in weights.items())

    result = {
        "company": meta.get("company"),
        "title": meta.get("title"),
        "phase": args.phase,
        "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "axes": {k: round(v, 3) for k, v in axes.items()},
        "weights": {k: round(v, 3) for k, v in weights.items()},
        "keyword_confidence": "low" if low_conf else "ok",
        "total": round(total, 3),
        "total_pct": round(total * 100, 1),
        "must_haves": {"met": len(must_met), "of": len(must_met) + len(must_gaps),
                       "gaps": [r["text"] for r in must_gaps]},
        "nice_haves": {"met": len(nice_met), "of": len(nice_met) + len(nice_gaps),
                       "gaps": [r["text"] for r in nice_gaps]},
        "keywords": {"in_posting": kw_present, "held": kw_matched,
                     "missing": kw_missing, "forbidden_by_tier": kw_vetoed},
        "title_tokens": {"evidenced": tm_hit, "unevidenced": tm_miss},
    }

    (app_dir / "score.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    bar = lambda v: "#" * int(round(v * 28)) + "." * (28 - int(round(v * 28)))
    print(f"\n{meta.get('company')} — {meta.get('title')}")
    print(f"{'-' * 72}")
    for k in WEIGHTS:
        if low_conf and k == "keyword_match":
            print(f"  {k:<15} {bar(axes[k])} {axes[k] * 100:5.1f}%   "
                  f"(EXCLUDED — only {len(kw_present)} lexicon term(s) in posting)")
        else:
            print(f"  {k:<15} {bar(axes[k])} {axes[k] * 100:5.1f}%   "
                  f"(weight {weights[k]:.2f})")
    print(f"{'-' * 72}")
    print(f"  {'TOTAL':<15} {bar(total)} {total * 100:5.1f}%   [{args.phase}]\n")
    if kw_vetoed:
        print(f"  !! posting asks for skills in not_claimed: {', '.join(kw_vetoed)}")
        print(f"     these are permanent gaps — never claim them to close a score.\n")

    if must_gaps:
        print(f"  must-have gaps ({len(must_gaps)}):")
        for r in must_gaps:
            print(f"    x {r['text']}")
    if nice_gaps:
        print(f"  nice-to-have gaps ({len(nice_gaps)}):")
        for r in nice_gaps:
            print(f"    - {r['text']}")
    if kw_missing:
        print(f"\n  keywords in posting, not held: {', '.join(kw_missing)}")
    print(f"  keywords held: {', '.join(kw_matched) or '(none)'}")

    if args.commit:
        if not DB.exists():
            sys.exit(f"no database at {DB} -- create it from db/schema.sql first")
        con = sqlite3.connect(DB)
        con.execute("PRAGMA foreign_keys = ON")
        today = datetime.now().strftime("%Y-%m-%d")
        con.execute("INSERT OR IGNORE INTO company (name, location) VALUES (?,?)",
                    (meta.get("company"), meta.get("location")))
        cid = con.execute("SELECT id FROM company WHERE name = ?",
                          (meta.get("company"),)).fetchone()[0]
        con.execute(
            """INSERT OR IGNORE INTO application
               (company_id, job_title, location, jd_language, source, date_added, stage)
               VALUES (?,?,?,?,?,?,'wishlist')""",
            (cid, meta.get("title"), meta.get("location"),
             meta.get("jd_language"), meta.get("source"), today))
        aid = con.execute(
            "SELECT id FROM application WHERE company_id=? AND job_title=? AND date_added=?",
            (cid, meta.get("title"), today)).fetchone()[0]
        con.execute(
            """INSERT OR REPLACE INTO job_description (application_id, raw_text, captured_at)
               VALUES (?,?,?)""", (aid, jd_text, today))
        con.execute("DELETE FROM requirement WHERE application_id = ?", (aid,))
        con.executemany(
            """INSERT INTO requirement
               (application_id, text, kind, category, matched, evidence_ref)
               VALUES (?,?,?,?,?,?)""",
            [(aid, r["text"], r["kind"], r.get("category"),
              r.get("matched"), r.get("evidence_ref")) for r in reqs])
        con.execute(
            """INSERT INTO score (application_id, run_at, phase, title_match,
                                  keyword_match, must_have_cov, nice_have_cov, total,
                                  missing_keywords)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (aid, result["run_at"], args.phase, tm, kw, axes["must_have_cov"],
             axes["nice_have_cov"], total, json.dumps(kw_missing)))
        con.commit()
        con.close()
        print(f"\n  committed to db/jobs.db (application id {aid})")

    print()


if __name__ == "__main__":
    main()
