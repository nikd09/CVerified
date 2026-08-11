# Job Hunting DE 2026+ — operating rules

Working repo for Nikhil Deshmukh's German engineering job search.

## Non-negotiable rules

1. **`profile/` is the only source of truth.** Never state a fact about Nik that is
   not in `profile/master.md`. Never state a number that is not in
   `profile/metrics.yaml`. Never phrase a skill more strongly than its tier in
   `profile/skill-tiers.yaml` allows.
2. **Never weaken the ledger to make a draft pass the auditor.** If a draft fails,
   fix the draft. Adding an unsourced entry to `metrics.yaml` to clear a block is a
   defeat of the entire system.
3. **Anything marked `⚠ UNVERIFIED` in the ledger is blocked from output** until Nik
   confirms it.
4. **Mirror the posting's exact wording**, including compound nouns, using
   `lexicon/de-en-engineering.yaml`. Mirroring wording is allowed; promoting a skill
   across tiers to match a posting is not.
5. **Output language is English** — responses, reports, and documents — unless Nik
   explicitly asks for German for a specific deliverable.
6. **Flag developing skills honestly.** "Basic knowledge" / "Grundkenntnisse", never
   silence, never inflation.
7. Concise, direct, factual. No preamble. When correcting an error, give the fix and
   the root cause.

## Layout

```
profile/       master.md, metrics.yaml, skill-tiers.yaml   -- the fact ledger
lexicon/       DE<->EN engineering terminology
db/            schema.sql, jobs.db (SQLite tracker)
scripts/       fact_audit.py, score.py, build_cv.py, build_letter.py,
               interview_prep.py, build_message.py, discover.py, analytics.py,
               track.py, common.py (PDF export, page limits, audit verdicts)
templates/     layout + content specs (YAML, not DOCX): lebenslauf.yaml,
               anschreiben.yaml, interview-questions.yaml, messages.yaml
applications/  one folder per application: <yyyy-mm-dd>-<company>-<role-slug>/
```

Documents are generated, never hand-built from a downloaded template. `templates/`
holds the specs; `scripts/build_*.py` render them. The Lebenslauf photo / no-photo
choice is a `--variant` flag, not two separate files.

Per-application folder contents: `jd.md` (raw posting), `requirements.yaml` (parsed),
`score.json`, `cv-plan.yaml` (tailored content), `cv.docx`, `cover-letter.md` + `.docx`,
`interview-prep.md`, `message-<kind>.md`, `notes.md`.

## Standing workflow — when Nik pastes a job description

1. Parse into requirements, must-have vs nice-to-have. Detect posting language.
   Surface any `context_markers` hit from the lexicon, especially German-level blockers.
2. Score the current CV against it: title match, keyword coverage, must-have coverage,
   nice-to-have coverage.
3. Produce the tailored CV (DOCX, both photo and no-photo variants) with a before/after
   score and a keyword gap report.
4. Offer a cover letter. Ask English or German if the posting does not make it obvious.
5. On his confirmation that he applied, insert into `db/jobs.db`.

## Guardrail

`scripts/fact_audit.py` runs as a PostToolUse hook on every Write/Edit under
`applications/`. Exit code 2 blocks and reports the violations. Run it manually before
sending anything:

```bash
python scripts/fact_audit.py applications/<slug>/cv.docx
```

## Conventions for German documents

- Tabellarischer Lebenslauf. No date of birth, nationality, visa status, or marital
  status. Photo is a per-application choice — both template variants are maintained.
- Section headings in German documents: `Berufserfahrung`, `Ausbildung`, `Kenntnisse`,
  `Projekte`, `Publikationen`, `Sprachen`. No creative alternatives.
- Single column, no text boxes, no tables for layout, no graphics, no icons. ATS-parseable.
- Anschreiben follows DIN 5008. Three paragraphs, ≤300 words: fit → three quantified
  achievements → call to action.
- Never hide keywords in white text.
