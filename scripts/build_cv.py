#!/usr/bin/env python3
"""Render an ATS-parseable Lebenslauf / CV to DOCX.

    python scripts/build_cv.py applications/<slug> [--variant no_photo|photo]
                               [--photo path.jpg] [--lang en|de] [--commit]

Reads  templates/lebenslauf.yaml     layout spec (headings, fonts, forbidden fields)
       <slug>/cv-plan.yaml           the tailored content for this application
Writes <slug>/cv[-de][-photo].docx

This script is a RENDERER, not an author. Content comes from cv-plan.yaml, which is
written from profile/ (the fact ledger) and verified by scripts/fact_audit.py. The
renderer's only jobs are layout and refusing to emit fields German convention excludes.

Deliberately absent: tables, text boxes, columns, headers/footers, images beyond the
optional photo, icons, coloured text. Each of those degrades or defeats ATS parsing.
"""
import argparse
import re
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import yaml
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.shared import Cm, Pt

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "templates" / "lebenslauf.yaml"
DB = ROOT / "db" / "jobs.db"


def load(path: Path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def setup(doc, spec):
    s = doc.sections[0]
    m = Cm(spec["page"]["margin_cm"])
    s.top_margin = s.bottom_margin = s.left_margin = s.right_margin = m
    style = doc.styles["Normal"]
    style.font.name = spec["page"]["font"]
    style.font.size = Pt(spec["page"]["font_size_pt"])
    pf = style.paragraph_format
    pf.line_spacing = spec["page"]["line_spacing"]
    pf.space_before = Pt(0)
    pf.space_after = Pt(0)
    return s


def para(doc, text="", size=None, bold=False, italic=False, after=0, before=0,
         align=None):
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(after)
    p.paragraph_format.space_before = Pt(before)
    if align is not None:
        p.alignment = align
    if text:
        r = p.add_run(text)
        r.bold = bold
        r.italic = italic
        if size:
            r.font.size = Pt(size)
    return p


def dated_line(doc, left, right, spec, bold=True):
    """'Title, Employer .......... Apr 2024 - present' as ONE paragraph.

    A right tab stop keeps this a single text run for the parser. The obvious
    alternative -- a two-column table -- is what shreds a CV in most ATS.
    """
    usable = 21.0 - 2 * spec["page"]["margin_cm"]
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.tab_stops.add_tab_stop(Cm(usable), WD_TAB_ALIGNMENT.RIGHT)
    r = p.add_run(left)
    r.bold = bold
    if right:
        p.add_run("\t" + right)
    return p


def heading(doc, text, spec):
    p = para(doc, text.upper(), size=spec["page"]["heading_size_pt"], bold=True,
             before=10, after=3)
    pb = p.paragraph_format
    pb.keep_with_next = True
    return p


def check_forbidden(plan, spec):
    """German Lebenslauf convention excludes these; master.md §1 records the same."""
    banned = set(spec.get("forbidden_fields", []))
    found = [k for k in _walk_keys(plan) if k.lower() in banned]
    if found:
        sys.exit("refusing to render — plan contains fields excluded by German "
                 f"Lebenslauf convention: {', '.join(sorted(set(found)))}")


def _walk_keys(o):
    if isinstance(o, dict):
        for k, v in o.items():
            yield str(k)
            yield from _walk_keys(v)
    elif isinstance(o, list):
        for v in o:
            yield from _walk_keys(v)


def build(plan, spec, lang, variant, photo_path, out_path):
    doc = Document()
    setup(doc, spec)
    H = spec["headings"][lang]
    h = plan["header"]

    if variant == "photo" and photo_path:
        pp = para(doc, align=WD_ALIGN_PARAGRAPH.RIGHT, after=2)
        pp.add_run().add_picture(str(photo_path), width=Cm(spec["photo"]["width_cm"]))

    para(doc, h["name"], size=spec["page"]["name_size_pt"], bold=True, after=2)

    # Contact in the body, one line, plain separators. Never a header/footer: most
    # parsers never read those, and the contact block is the one thing that must survive.
    contact = " | ".join(x for x in [h.get("address"), h.get("phone"),
                                     h.get("email"), h.get("linkedin")] if x)
    para(doc, contact, after=2)
    if plan.get("target_title"):
        para(doc, plan["target_title"], bold=True, before=4, after=0)

    for key in spec["section_order"]:
        block = plan.get("sections", {}).get(key)
        if not block:
            continue

        if key == "profile":
            heading(doc, H[key], spec)
            para(doc, block if isinstance(block, str) else block[0], after=2)
            continue

        heading(doc, H[key], spec)

        for entry in block:
            if isinstance(entry, str):
                para(doc, entry, after=1)
                continue

            left = entry.get("title", "")
            if entry.get("org"):
                left = f"{left} — {entry['org']}" if left else entry["org"]
            dated_line(doc, left, entry.get("dates", ""), spec)

            sub = " · ".join(x for x in [entry.get("location"), entry.get("detail")] if x)
            if sub:
                para(doc, sub, italic=True, after=1)

            for b in entry.get("bullets", []) or []:
                bp = doc.add_paragraph(style="List Bullet")
                bp.paragraph_format.space_after = Pt(0)
                bp.paragraph_format.left_indent = Cm(0.6)
                bp.add_run(b)
            para(doc, after=3)

    doc.save(str(out_path))
    return out_path


def verify_ats(path: Path):
    """Re-open the saved file and assert the structural rules actually hold."""
    d = Document(str(path))
    problems = []
    if d.tables:
        problems.append(f"{len(d.tables)} table(s) present — tables break ATS parsing")
    for s in d.sections:
        if any(p.text.strip() for p in s.header.paragraphs):
            problems.append("text in page header — most parsers never read it")
        if any(p.text.strip() for p in s.footer.paragraphs):
            problems.append("text in page footer — most parsers never read it")
    xml = d.element.xml
    if "w:txbxContent" in xml:
        problems.append("text box present — content is frequently dropped")
    if "<w:cols" in xml and 'w:num="2"' in xml:
        problems.append("multi-column layout — interleaves text on extraction")
    text = "\n".join(p.text for p in d.paragraphs)
    if not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text):
        problems.append("no e-mail address found in body text")
    if not re.search(r"\+?\d[\d ()/-]{7,}", text):
        problems.append("no phone number found in body text")
    return problems, text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("app_dir")
    ap.add_argument("--lang", choices=["en", "de"], default="en")
    ap.add_argument("--variant", choices=["no_photo", "photo"], default=None)
    ap.add_argument("--photo", default=None)
    ap.add_argument("--commit", action="store_true")
    ap.add_argument("--no-pdf", action="store_true",
                    help="skip PDF export (German employers expect PDF — default is on)")
    args = ap.parse_args()

    app_dir = Path(args.app_dir).resolve()
    plan_path = app_dir / "cv-plan.yaml"
    if not plan_path.exists():
        sys.exit(f"missing {plan_path}")

    spec = load(SPEC)
    plan = load(plan_path)
    check_forbidden(plan, spec)

    variant = args.variant or spec["photo"]["default_variant"]
    photo = Path(args.photo) if args.photo else None
    if variant == "photo" and (not photo or not photo.exists()):
        sys.exit("--variant photo needs --photo <file>; none supplied. "
                 "The no_photo variant is the recommended default in any case.")

    name = "cv" + ("-de" if args.lang == "de" else "") + \
           ("-photo" if variant == "photo" else "") + ".docx"
    out = build(plan, spec, args.lang, variant, photo, app_dir / name)

    problems, text = verify_ats(out)
    print(f"\nwrote {out.relative_to(ROOT)}  ({len(text.split())} words, "
          f"{len(text)} chars extractable)")
    if problems:
        print("  ATS CHECK FAILED:")
        for p in problems:
            print("    x " + p)
        return 2
    print("  ATS check: single column, no tables, no text boxes, "
          "contact details in body — OK")

    lines, ok, pdf, passed = common.emit(out, "cv", want_pdf=not args.no_pdf)
    for ln in lines:
        print(ln)

    if args.commit:
        aid = common.latest_application_id()
        if aid is None:
            sys.exit("no application row in db/jobs.db")
        common.log_document(aid, "cv", args.lang, variant,
                            out.relative_to(ROOT), passed)
        if pdf:
            common.log_document(aid, "cv", args.lang, variant + "+pdf",
                                pdf.relative_to(ROOT), passed)
        print(f"  logged in db/jobs.db:document (application {aid}, "
              f"audit_passed={int(passed)})")
    print()
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
