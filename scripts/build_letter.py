#!/usr/bin/env python3
"""Render a cover letter / Anschreiben to DIN 5008 DOCX.

    python scripts/build_letter.py applications/<slug> [--lang en|de] [--commit]

Reads  templates/anschreiben.yaml   DIN 5008 geometry + constraints
       <slug>/cover-letter[-de].md  YAML frontmatter + three body paragraphs
Writes <slug>/cover-letter[-de].docx

Like build_cv.py this is a renderer, not an author. It also ENFORCES the two limits
CLAUDE.md sets -- three paragraphs, 300 words -- and refuses to render past them,
because a four-paragraph Anschreiben is the single most common way these go wrong.
"""
import argparse
import re
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import yaml
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Mm, Pt

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "templates" / "anschreiben.yaml"
DB = ROOT / "db" / "jobs.db"


def parse_md(path: Path):
    """Split '---\\nyaml\\n---\\nbody' into (frontmatter, [paragraphs])."""
    raw = path.read_text(encoding="utf-8")
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", raw, re.S)
    if not m:
        sys.exit(f"{path.name}: expected YAML frontmatter delimited by ---")
    meta = yaml.safe_load(m.group(1))
    body = [" ".join(p.split()) for p in re.split(r"\n\s*\n", m.group(2).strip()) if p.strip()]
    return meta, body


def blank(doc, n=1, size=11):
    for _ in range(n):
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(0)
        p.add_run("").font.size = Pt(size)


def line(doc, text="", bold=False, align=None, after=0):
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(after)
    if align is not None:
        p.alignment = align
    if text:
        p.add_run(text).bold = bold
    return p


def build(meta, body, spec, lang, out_path):
    doc = Document()
    s = doc.sections[0]
    pg = spec["page"]
    s.left_margin = Mm(pg["margin_left_mm"])
    s.right_margin = Mm(pg["margin_right_mm"])
    s.top_margin = Mm(pg["margin_top_mm"])
    s.bottom_margin = Mm(pg["margin_bottom_mm"])

    st = doc.styles["Normal"]
    st.font.name = pg["font"]
    st.font.size = Pt(pg["font_size_pt"])
    st.paragraph_format.line_spacing = pg["line_spacing"]
    st.paragraph_format.space_after = Pt(0)
    st.paragraph_format.space_before = Pt(0)

    d = spec["din5008"]
    snd = meta["sender"]

    # Sender block, small, above the address field.
    for part in [snd["name"], snd["address"], f"{snd['phone']} · {snd['email']}"]:
        p = line(doc)
        p.add_run(part).font.size = Pt(9)

    # Pad down to the DIN 5008 Anschriftfeld position. The sender block above already
    # consumed part of that distance, so only the remainder is padded.
    used_mm = pg["margin_top_mm"] + 3 * 4.0
    pad_mm = max(0.0, d["anschriftfeld_top_mm"] - used_mm)
    if pad_mm > 0:
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(pad_mm * 72 / 25.4)

    rcp = meta["recipient"]
    for part in [rcp.get("company"), rcp.get("attn"), rcp.get("street"), rcp.get("city")]:
        if part:
            line(doc, part)

    blank(doc, d["lines_after_address"])
    line(doc, meta["date"], align=WD_ALIGN_PARAGRAPH.RIGHT)
    blank(doc, d["lines_after_date"])
    line(doc, meta["subject"], bold=spec["subject"]["bold"])
    blank(doc, d["lines_after_subject"])
    line(doc, meta["salutation"])
    blank(doc, d["lines_after_salutation"])

    for para in body:
        line(doc, para)
        blank(doc, 1)

    line(doc, spec["closings"][lang])
    blank(doc, d["lines_for_signature"])
    line(doc, snd["name"])

    doc.save(str(out_path))
    return out_path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("app_dir")
    ap.add_argument("--lang", choices=["en", "de"], default="en")
    ap.add_argument("--commit", action="store_true")
    ap.add_argument("--no-pdf", action="store_true",
                    help="skip PDF export (German employers expect PDF — default is on)")
    args = ap.parse_args()

    app_dir = Path(args.app_dir).resolve()
    src = app_dir / ("cover-letter-de.md" if args.lang == "de" else "cover-letter.md")
    if not src.exists():
        sys.exit(f"missing {src}")

    spec = yaml.safe_load(SPEC.read_text(encoding="utf-8"))
    meta, body = parse_md(src)

    limits = spec["constraints"]
    words = sum(len(p.split()) for p in body)
    if len(body) > limits["max_body_paragraphs"]:
        sys.exit(f"refusing to render — {len(body)} body paragraphs, limit is "
                 f"{limits['max_body_paragraphs']} (CLAUDE.md). Cut, do not shrink the font.")
    if words > limits["max_words"]:
        sys.exit(f"refusing to render — {words} words, limit is {limits['max_words']} "
                 f"(CLAUDE.md). Cut {words - limits['max_words']} words.")

    out = build(meta, body, spec, args.lang, src.with_suffix(".docx"))
    print(f"\nwrote {out.relative_to(ROOT)}")
    print(f"  {len(body)} paragraphs, {words} words "
          f"(limits: {limits['max_body_paragraphs']} / {limits['max_words']})")
    print(f"  DIN 5008 Form B — Anschriftfeld at "
          f"{spec['din5008']['anschriftfeld_top_mm']} mm, margins "
          f"{spec['page']['margin_left_mm']}/{spec['page']['margin_right_mm']} mm")

    lines, ok, pdf, passed = common.emit(out, "cover_letter", want_pdf=not args.no_pdf)
    for ln in lines:
        print(ln)

    if args.commit:
        aid = common.latest_application_id()
        if aid is not None:
            common.log_document(aid, "cover_letter", args.lang, None,
                                out.relative_to(ROOT), passed)
            if pdf:
                common.log_document(aid, "cover_letter", args.lang, "pdf",
                                    pdf.relative_to(ROOT), passed)
            print(f"  logged in db/jobs.db:document (application {aid}, "
                  f"audit_passed={int(passed)})")
    print()
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main() or 0)
