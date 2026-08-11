#!/usr/bin/env python3
"""Shared helpers: PDF export, page limits, audit verdicts, document logging.

Kept as plain importable functions with no argparse and no printing decisions baked
in, so a unified CLI or an MCP server can call them directly later without a rewrite.
"""
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "db" / "jobs.db"

# German convention: a Lebenslauf runs to two pages. A cover letter is one.
PAGE_LIMITS = {"cv": 2, "cover_letter": 1}


def to_pdf(docx_path: Path):
    """Convert DOCX -> PDF via the installed Word. Returns (pdf_path, error).

    German employers expect PDF for a digital application; DOCX-only output is a real
    gap, not a preference. Word's own converter is used rather than re-rendering the
    document, so the PDF is byte-faithful to what was laid out and the text layer stays
    extractable -- a PDF that an ATS cannot read is worse than the DOCX it replaced.
    """
    try:
        from docx2pdf import convert
    except ImportError:
        return None, "docx2pdf not installed (pip install docx2pdf)"

    pdf = docx_path.with_suffix(".pdf")
    try:
        # docx2pdf writes a tqdm progress bar straight to stdout, which corrupts the
        # tool's own report. Swallow it; errors still surface via the exception.
        import contextlib, io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            convert(str(docx_path), str(pdf))
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"
    if not pdf.exists():
        return None, "conversion produced no file (is Word installed?)"
    return pdf, None


def page_count(pdf_path: Path):
    try:
        from pypdf import PdfReader
        return len(PdfReader(str(pdf_path)).pages)
    except Exception:
        return None


def check_pages(pdf_path: Path, kind: str):
    """Returns (ok, pages, limit). A silent 3-page Lebenslauf is a real failure mode."""
    limit = PAGE_LIMITS.get(kind)
    pages = page_count(pdf_path)
    if pages is None or limit is None:
        return True, pages, limit
    return pages <= limit, pages, limit


def extractable(pdf_path: Path) -> bool:
    """A PDF with no text layer is invisible to an ATS. Verify, do not assume."""
    try:
        from pypdf import PdfReader
        txt = "".join((p.extract_text() or "") for p in PdfReader(str(pdf_path)).pages)
        return len(txt.split()) > 50
    except Exception:
        return False


def audit(path: Path):
    """Run the fact auditor in-process. Returns (passed: bool, violations: list)."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import importlib.util
    spec = importlib.util.spec_from_file_location("fa", ROOT / "scripts" / "fact_audit.py")
    fa = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fa)
    if path.name.lower() in fa.SKIP_FILENAMES:
        return True, []
    v = fa.audit(path)
    return (not v), v


def log_document(application_id, kind, language, variant, path: Path, audit_passed):
    """Record a generated document WITH its audit verdict.

    audit_passed was previously always NULL, so the tracker could not distinguish a
    document that passed from one that was never checked. Those are very different
    things to see on a dashboard.
    """
    if not DB.exists():
        return False
    con = sqlite3.connect(DB)
    # Rebuilding a document replaces its row rather than adding another. Without this,
    # every re-run inflates the document count and the dashboard reports six CVs where
    # one was produced six times.
    con.execute("DELETE FROM document WHERE application_id = ? AND path = ?",
                (application_id, str(path)))
    con.execute(
        """INSERT INTO document (application_id, kind, language, variant, path,
                                 created_at, audit_passed)
           VALUES (?,?,?,?,?,?,?)""",
        (application_id, kind, language, variant, str(path),
         datetime.now().strftime("%Y-%m-%d"),
         None if audit_passed is None else int(bool(audit_passed))))
    con.commit()
    con.close()
    return True


def latest_application_id():
    if not DB.exists():
        return None
    con = sqlite3.connect(DB)
    row = con.execute("SELECT id FROM application ORDER BY id DESC LIMIT 1").fetchone()
    con.close()
    return row[0] if row else None


def emit(docx_path: Path, kind: str, want_pdf: bool):
    """Post-render pipeline shared by build_cv and build_letter.

    Returns a list of report lines and a bool for overall success, so the caller owns
    all printing. Order matters: audit the DOCX first -- there is no point producing a
    PDF of a document that must not be sent.
    """
    lines, ok = [], True

    passed, violations = audit(docx_path)
    lines.append(f"  fact-audit: {'PASS' if passed else 'FAIL'}")
    for v in violations:
        lines.append(f"    x {v}")
        ok = False

    pdf = None
    if want_pdf:
        if not passed:
            lines.append("  PDF skipped — document failed the fact auditor")
        else:
            pdf, err = to_pdf(docx_path)
            if err:
                lines.append(f"  PDF export FAILED: {err}")
                ok = False
            else:
                fits, pages, limit = check_pages(pdf, kind)
                lines.append(f"  wrote {pdf.name}  ({pages} page(s), limit {limit})")
                if not fits:
                    lines.append(f"    x OVER LIMIT — a {kind.replace('_', ' ')} must be "
                                 f"{limit} page(s) or fewer in the German market. Cut content.")
                    ok = False
                if not extractable(pdf):
                    lines.append("    x PDF has no usable text layer — an ATS cannot read it.")
                    ok = False
                else:
                    lines.append("    text layer extractable — ATS can read it")
    return lines, ok, pdf, passed
