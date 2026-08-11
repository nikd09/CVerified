#!/usr/bin/env python3
"""Fact auditor -- blocks generated documents containing unbacked claims.

Runs as a Claude Code PostToolUse hook on Write/Edit under applications/, and
standalone:  python scripts/fact_audit.py applications/<slug>/cv.docx

Checks, in order of severity:
  1. Any numeric claim (percentage, year-count, salary-like figure) that does not
     appear in profile/metrics.yaml.
  2. Any phrase from metrics.yaml:blocked_claims.
  3. Any skill from skill-tiers.yaml:not_claimed.
  4. Any 'developing' skill stated without an honest qualifier.
  5. German level claimed above the level recorded in the ledger.

Exit 0 = clean, 2 = violations found (hook blocks and reports to Claude).
"""
import json
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
METRICS = ROOT / "profile" / "metrics.yaml"
TIERS = ROOT / "profile" / "skill-tiers.yaml"

# Prep documents have to name a forbidden skill in order to warn against claiming it.
# A line carrying this marker is exempt from the SKILL checks (3 and 4) only -- number
# checks and language inflation still apply, because a prep answer Nik rehearses is a
# thing he will say out loud in the room.
NEGATION_MARKER = "do not claim"

# Files that are inputs or private scratch, not documents we send to an employer.
# jd.md is the employer's own text -- auditing it flags their numbers ("30 days annual
# leave") as if Nik had claimed them. notes.md is Nik's working scratch.
SKIP_FILENAMES = {"jd.md", "notes.md"}

QUALIFIERS = ("basic", "grundkenntnis", "familiar", "currently", "in progress",
              "learning", "developing", "exposure", "working toward",
              "in weiterbildung", "erste erfahrung")

# Numbers that are never claims about Nik and should not trigger the auditor.
IGNORE_NUMBER_CONTEXT = re.compile(
    r"(19|20)\d{2}|\bDIN\b|\bISO\b|\bEN\s?\d|\bA2\b|\bC1\b|\bC2\b|\bB1\b|\bB2\b|"
    r"\bVol\.?\s*\d|\bIssue\s*\d|\bv\d|\d{5}\s|\+49", re.I)

NUMBER_PATTERN = re.compile(
    r"\b\d+(?:[.,]\d+)?\s?(?:%|percent|Prozent)|"          # percentages
    r"\b\d+\+?\s*(?:years?|Jahre|yrs)\b|"                  # years of experience
    r"\b\d{1,3}(?:[.,]\d{3})+\b|"                          # 48,000 / 48.000
    r"\bx\s?\d+|\b\d+\s?x\b", re.I)


def aliases(name: str):
    """'Injection moulding / Spritzguss (tooling)' -> ['injection moulding', 'spritzguss'].

    Entries are written with slashes for readability, so each alternative has to be
    matched on its own or a real claim slips through.
    """
    base = str(name).split("(")[0]
    return [a.strip().lower() for a in base.split("/") if len(a.strip()) > 2]


def mentions(alias: str, text: str) -> bool:
    """Word-boundary match, so 'Pro/E' does not fire on the word 'proficient'."""
    return re.search(r"\b" + re.escape(alias) + r"\b", text) is not None


def extract_text(path: Path) -> str:
    if path.suffix.lower() == ".docx":
        import docx
        d = docx.Document(str(path))
        parts = [p.text for p in d.paragraphs]
        for t in d.tables:
            for row in t.rows:
                parts.extend(c.text for c in row.cells)
        return "\n".join(parts)
    return path.read_text(encoding="utf-8", errors="replace")


def audit(path: Path):
    metrics = yaml.safe_load(METRICS.read_text())
    tiers = yaml.safe_load(TIERS.read_text())
    text = extract_text(path)
    lower = text.lower()
    violations = []

    allowed = set()
    for m in metrics.get("metrics", []):
        v = str(m["value"])
        allowed.add(v.lower())
        for token in re.findall(r"\d+(?:[.,]\d+)?", v):
            allowed.add(token)
        for token in re.findall(r"\d+(?:[.,]\d+)?", str(m.get("claim", ""))):
            allowed.add(token)

    # 1. unbacked numbers
    for line in text.splitlines():
        if IGNORE_NUMBER_CONTEXT.search(line):
            continue
        for hit in NUMBER_PATTERN.finditer(line):
            digits = re.sub(r"[^\d.,]", "", hit.group()).strip(".,")
            base = digits.replace(",", "").replace(".", "")
            if digits in allowed or base in allowed:
                continue
            violations.append(
                f"UNBACKED NUMBER  '{hit.group().strip()}'  in: {line.strip()[:110]}")

    # 2. blocked claim shapes
    for phrase in metrics.get("blocked_claims", []):
        stem = re.sub(r"\bx\b|%|€", "", str(phrase)).strip().lower()
        stem = " ".join(stem.split()[:4])
        if stem and stem in lower:
            violations.append(f"BLOCKED CLAIM    matches ledger blocklist: '{phrase}'")

    # Lines that explicitly warn against a skill are not claims of it.
    claim_text = "\n".join(
        ln for ln in lower.splitlines() if NEGATION_MARKER not in ln)

    # 3. skills that may never be claimed
    for skill in tiers.get("not_claimed", []):
        for alias in aliases(skill):
            if mentions(alias, claim_text):
                violations.append(f"FORBIDDEN SKILL  '{skill}' is in not_claimed")
                break

    # 4. developing skills asserted without a qualifier
    #
    # Every word-boundary occurrence is checked, at its own position. Using find() here
    # locates the first *substring*, which for an alias like 'pro' is inside "profile"
    # -- a different part of the document from the real mention, so the wrong window
    # gets inspected. That invents violations and, worse, clears real ones.
    for item in tiers.get("developing", []):
        offenders = []
        for alias in aliases(item.get("name", "")):
            for m in re.finditer(r"\b" + re.escape(alias) + r"\b", claim_text):
                window = claim_text[max(0, m.start() - 120): m.end() + 120]
                if not any(q in window for q in QUALIFIERS):
                    offenders.append(claim_text[max(0, m.start() - 40): m.end() + 40].strip())
        if offenders:
            violations.append(
                f"OVERSTATED       '{item['name']}' is tier=developing and needs an "
                f"honest qualifier nearby -- ...{offenders[0]}...")

    # 5. German level inflation
    for m in re.finditer(
            r"\b(german|deutsch)\b[^.\n]{0,40}\b(b1|b2|c1|c2|fluent|verhandlungssicher)",
            lower):
        # 'A2, working toward B1' is honest; 'German: B1' is not.
        if re.search(r"toward|towards|anstrebend|in weiterbildung|ziel|working on|"
                     r"currently|in progress", m.group()):
            continue
        violations.append(
            f"LANGUAGE INFLATION  German is recorded as A2 in the ledger: "
            f"'{m.group().strip()}'")

    return violations


def main():
    # Hook mode: Claude Code passes JSON on stdin.
    target = None
    if len(sys.argv) > 1:
        target = Path(sys.argv[1])
    elif not sys.stdin.isatty():
        try:
            payload = json.load(sys.stdin)
            target = Path(payload.get("tool_input", {}).get("file_path", ""))
        except Exception:
            pass

    if not target or not target.exists():
        return 0
    if target.suffix.lower() not in (".docx", ".md", ".txt"):
        return 0
    if not {"applications", "outputs", "fixtures"} & set(target.parts):
        return 0
    if target.name.lower() in SKIP_FILENAMES:
        print(f"fact-audit SKIP  {target}  (input/scratch, not outbound)")
        return 0

    violations = audit(target)
    if not violations:
        print(f"fact-audit PASS  {target}")
        return 0

    print(f"fact-audit FAIL  {target}  ({len(violations)} issue(s))", file=sys.stderr)
    for v in violations:
        print("  - " + v, file=sys.stderr)
    print("\nFix the document or add a sourced entry to profile/metrics.yaml. "
          "Do not weaken the ledger to make a draft pass.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
