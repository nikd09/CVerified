# Job Hunting DE 2026+

Local job-search system: fact-grounded CV tailoring, cover letters, interview prep,
and application tracking for the German engineering market.

## Setup

```bash
pip install pyyaml python-docx docx2pdf pypdf
python -c "import sqlite3;c=sqlite3.connect('db/jobs.db');c.executescript(open('db/schema.sql',encoding='utf-8').read())"
python scripts/fact_audit.py tests/fixtures/good.md   # expect PASS
python scripts/fact_audit.py tests/fixtures/bad.md    # expect FAIL, 9 issues
```

`db/jobs.db` is the tracker and the single source of pipeline truth. It is gitignored —
rebuild it from `db/schema.sql` at any time. The 2026 Excel tracker it replaced is
retired; its four historical applications are summarised in `profile/master.md` §9.

Open the folder in Claude Code. `CLAUDE.md` carries the operating rules;
`.claude/settings.json` wires the fact-auditor hook.

## Status

- [x] 2.0 Foundation — fact ledger (v1.0, confirmed), SQLite tracker, fact-auditor, lexicon seed
- [x] 2.1 Scoring + JD intake — `scripts/score.py`, deterministic 4-axis score
- [x] 2.2 CV tailoring engine — `scripts/build_cv.py` + `templates/lebenslauf.yaml`
      (EN/DE, photo + no-photo, self-verifying ATS check)
- [x] 2.3 Cover letters — `scripts/build_letter.py` + `templates/anschreiben.yaml`
      (DIN 5008 Form B, EN + DE, 3-paragraph / 300-word limits enforced)
- [x] 2.7 Output quality — PDF export via Word, 2-page Lebenslauf / 1-page Anschreiben
      guards, text-layer check, `scripts/track.py` stage + event logging,
      audit verdicts recorded on every document
- [ ] 2.4 Dashboard (FastAPI + HTMX, localhost:8420)
- [x] 2.5 Interview prep + message generator — `scripts/interview_prep.py`,
      `scripts/build_message.py` (+ question bank, DE/EN message templates)
- [x] 2.6 Discovery feed + analytics — `scripts/discover.py`, `scripts/analytics.py`
      (feed architecture + dedupe tested offline; **Arbeitsagentur adapter UNVERIFIED —
      the API returns 403, run `discover.py --check` from your own network**)

## Ledger status

**CONFIRMED v1.0** as of 2026-08-10. All nine v0.1 open items resolved with Nik.
Downstream phases are unblocked.

Two carried-forward items, neither a blocker:
- `skill-tiers.yaml` — Python tier pending (scripting-for-data vs software engineering).
- Source CV — "Injection moulding / Spritzguss" is `not_claimed` and must be deleted.
