"""Generate the synthetic policy corpus used for the demo, tests and evaluation.

The hackathon brief allows only approved public, synthetic or de-identified documents, so every
document is invented and says so. The text lives in policy_content.py; this script renders it as
PDF, DOCX or TXT with the furniture real policies have (cover page, document control, contents,
page headers/footers, appendices and tables), then checks the corpus rules.

Visibility and owner are upload-time settings chosen by a policy admin, so they are written to
manifest.json rather than taken from the document text.

    python scripts/seed_policies.py            # writes data/policies/*
    python scripts/seed_policies.py --out DIR
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import re
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from policy_content import CANARIES, MUST_NOT_APPEAR, NOTICE, POLICIES, Policy  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "data" / "policies"
FIXED_TIMESTAMP = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)   # stable file metadata


# --- Format-neutral layout ------------------------------------------------------------------
# A document is a list of blocks; each writer draws the same blocks in its own format.

def blocks(p: Policy) -> list[tuple]:
    out: list[tuple] = [("title", p.title)]
    meta = [("Document Reference", p.reference), ("Version", p.version), (p.effective_label, p.effective),
            ("Status", p.status), ("Owner", p.owner if p.version else None), ("Supersedes", p.supersedes),
            ("Classification", p.classification)]
    out += [("meta", f"{label}: {value}") for label, value in meta if value]
    out += [("notice", NOTICE), ("pagebreak",)]

    numbered = p.sections + p.appendices
    if p.history or numbered:
        if p.history:
            out += [("h1", "Document Control"), ("h3", "Version History"),
                    ("table", [["Version", "Date", "Summary of changes"], *map(list, p.history)])]
        if p.approvals:
            out += [("h3", "Approval"), ("table", [["Approved by", "Date"], *map(list, p.approvals)])]
        out += [("para", "This document is owned by the " + p.owner + " and is reviewed as described in its "
                         "final section. Printed copies are uncontrolled; always check the policy portal for "
                         "the current version.")]
        entries = [(f"{s.number}. {s.title}", s.number) for s in p.sections]
        entries += [(f"Appendix {s.number}: {s.title}", s.number) for s in p.appendices]
        out += [("h1", "Contents"), ("toc", entries), ("pagebreak",)]

    for s in p.sections:
        out.append(("heading", f"{s.number}. {s.title}", s.number))
        out += [("clause", f"{s.number}.{i}", c) for i, c in enumerate(s.clauses, 1)]
        if s.table:
            out.append(("table", s.table))
    for j, s in enumerate(p.appendices):
        if j == 0:
            out.append(("pagebreak",))
        out.append(("heading", f"Appendix {s.number}: {s.title}", s.number))
        out += [("clause", f"{s.number}.{i}", c) for i, c in enumerate(s.clauses, 1)]
        if s.table:
            out.append(("table", s.table))
    for heading, paragraphs in p.prose:
        out.append(("plainheading", heading))
        out += [("para", text) for text in paragraphs]
    return out


# --- TXT -----------------------------------------------------------------------------------

def _hard_wrap(text: str, width: int = 92, indent: str = "    ") -> list[str]:
    """Plain-text exports usually wrap long lines; continuation lines are indented."""
    lines, current = [], ""
    for word in text.split():
        if current and len(current) + 1 + len(word) > width:
            lines.append(current)
            current = indent + word
        else:
            current = f"{current} {word}" if current else word
    return lines + [current] if current else lines


def write_txt(p: Policy, path: Path) -> None:
    lines: list[str] = []
    for b in blocks(p):
        kind = b[0]
        if kind in {"title", "meta", "notice"}:
            lines.append(b[1])
        elif kind == "pagebreak":
            lines += ["", ""]
        elif kind in {"h1", "plainheading"}:
            lines += ["", b[1].upper() if kind == "h1" else b[1], ""]
        elif kind == "h3":
            lines.append(b[1])
        elif kind == "heading":
            lines += ["", b[1]]
        elif kind == "clause":
            lines += _hard_wrap(f"{b[1]} {b[2]}")
        elif kind == "para":
            lines += _hard_wrap(b[1]) + [""]
        elif kind == "table":
            lines += [" | ".join(row) for row in b[1]] + [""]
        elif kind == "toc":
            lines += [label for label, _ in b[1]]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip() + "\n"
    path.write_text(text, encoding="utf-8")


# --- DOCX ----------------------------------------------------------------------------------

def write_docx(p: Policy, path: Path) -> None:
    import docx
    from docx.enum.text import WD_BREAK
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Mm, Pt

    d = docx.Document()
    d.core_properties.title = p.title
    d.core_properties.author = "Synthetic corpus generator"
    d.core_properties.created = FIXED_TIMESTAMP
    d.core_properties.modified = FIXED_TIMESTAMP
    d.core_properties.last_modified_by = "Synthetic corpus generator"
    d.core_properties.revision = 1

    sec = d.sections[0]
    sec.page_width, sec.page_height = Mm(210), Mm(297)
    sec.left_margin = sec.right_margin = sec.top_margin = sec.bottom_margin = Cm(2.54)
    normal = d.styles["Normal"]
    normal.font.name, normal.font.size = "Calibri", Pt(11)
    normal.paragraph_format.space_after = Pt(6)
    normal.paragraph_format.line_spacing = 1.15

    if p.classification:
        sec.header.paragraphs[0].text = f"Classification: {p.classification}"
    footer = sec.footer.paragraphs[0]
    footer.text = f"{p.reference or p.title} | Page "
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    run = OxmlElement("w:r")
    text = OxmlElement("w:t")
    text.text = "1"
    run.append(text)
    field.append(run)
    footer._p.append(field)

    def table(rows: list[list[str]]) -> None:
        t = d.add_table(rows=len(rows), cols=len(rows[0]))
        t.style = "Table Grid"
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                cell = t.cell(r, c)
                cell.text = value
                if r == 0:
                    cell.paragraphs[0].runs[0].bold = True
        d.add_paragraph()

    for b in blocks(p):
        kind = b[0]
        if kind == "title":
            d.add_paragraph(b[1], style="Title")
        elif kind in {"meta", "notice"}:
            d.add_paragraph(b[1])
        elif kind == "pagebreak":
            d.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        elif kind == "h1":
            d.add_heading(b[1], level=1)
        elif kind == "h3":
            d.add_heading(b[1], level=3)
        elif kind in {"heading", "plainheading"}:
            d.add_heading(b[1], level=2)
        elif kind == "clause":
            para = d.add_paragraph(f"{b[1]}\t{b[2]}")
            para.paragraph_format.left_indent = Cm(1.2)
            para.paragraph_format.first_line_indent = Cm(-1.2)
        elif kind == "para":
            d.add_paragraph(b[1])
        elif kind == "table":
            table(b[1])
        elif kind == "toc":
            for label, _ in b[1]:
                d.add_paragraph(label).paragraph_format.space_after = Pt(2)
    d.save(str(path))
    _pin_zip_timestamps(path)


def _pin_zip_timestamps(path: Path) -> None:
    """A .docx is a zip whose entries carry the save time; pin them so regeneration is
    byte-identical (document ids are derived from the file's content hash)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            info = zipfile.ZipInfo(item.filename, date_time=FIXED_TIMESTAMP.timetuple()[:6])
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = item.external_attr
            dst.writestr(info, src.read(item.filename))
    path.write_bytes(buf.getvalue())


# --- PDF -----------------------------------------------------------------------------------

class _PdfLayout:
    W, H = 595, 842                       # A4 in points
    LEFT, RIGHT, TOP, BOTTOM = 72, 523, 80, 760
    BODY, LEAD = 11, 16

    def __init__(self, p: Policy, toc_pages: dict[str, int] | None):
        import pymupdf

        self.fitz = pymupdf
        self.p = p
        self.doc = pymupdf.open()
        self.page = None
        self.y = 0.0
        self.toc_pages = toc_pages or {}
        self.section_pages: dict[str, int] = {}

    # primitives
    def new_page(self) -> None:
        self.page = self.doc.new_page(width=self.W, height=self.H)
        self.y = self.TOP

    def need(self, height: float) -> None:
        if self.page is None or self.y + height > self.BOTTOM:
            self.new_page()

    def wrap(self, text: str, font: str, size: float, width: float) -> list[str]:
        lines, current = [], ""
        for word in text.split():
            trial = f"{current} {word}".strip()
            if current and self.fitz.get_text_length(trial, fontname=font, fontsize=size) > width:
                lines.append(current)
                current = word
            else:
                current = trial
        return lines + [current] if current else lines

    def put(self, x: float, text: str, font: str = "helv", size: float = BODY, color=(0, 0, 0)) -> None:
        self.page.insert_text((x, self.y + size), text, fontname=font, fontsize=size, color=color)

    def text(self, text: str, font: str = "helv", size: float = BODY, lead: float = LEAD,
             indent: float = 0, before: float = 0, after: float = 6, keep: int = 1) -> None:
        lines = self.wrap(text, font, size, self.RIGHT - self.LEFT - indent)
        self.need(before + lead * min(keep, len(lines)))
        self.y += before
        for line in lines:
            self.need(lead)
            self.put(self.LEFT + indent, line, font, size)
            self.y += lead
        self.y += after

    def clause(self, number: str, text: str) -> None:
        indent = 34
        lines = self.wrap(text, "helv", self.BODY, self.RIGHT - self.LEFT - indent)
        self.need(self.LEAD * min(2, len(lines)))
        for i, line in enumerate(lines):
            self.need(self.LEAD)
            if i == 0:
                self.put(self.LEFT, number)
            self.put(self.LEFT + indent, line)
            self.y += self.LEAD
        self.y += 6

    def heading(self, text: str, key: str) -> None:
        self.need(16 + 20 + self.LEAD * 2)          # keep the heading with the first clause
        self.y += 16
        self.put(self.LEFT, text, "hebo", 13)
        self.section_pages[key] = self.doc.page_count
        self.y += 24

    def table(self, rows: list[list[str]]) -> None:
        width = self.RIGHT - self.LEFT
        size, lead, pad = 10, 13, 5
        # Every column fits its bold header; the remaining space follows content length.
        floors = [self.fitz.get_text_length(h, fontname="hebo", fontsize=size) + 2 * pad + 4 for h in rows[0]]
        weights = [min(max(len(r[c]) for r in rows), 45) + 6 for c in range(len(rows[0]))]
        spare = width - sum(floors)
        widths = [f + spare * w / sum(weights) for f, w in zip(floors, weights)]
        for r, row in enumerate(rows):
            font = "hebo" if r == 0 else "helv"
            cells = [self.wrap(v, font, size, w - 2 * pad) for v, w in zip(row, widths)]
            height = max(len(c) for c in cells) * lead + 2 * pad
            self.need(height)
            x = self.LEFT
            for lines, w in zip(cells, widths):
                rect = self.fitz.Rect(x, self.y, x + w, self.y + height)
                self.page.draw_rect(rect, color=(0.55, 0.55, 0.55), fill=(0.92, 0.94, 0.97) if r == 0 else None,
                                    width=0.6)
                for k, line in enumerate(lines):
                    self.page.insert_text((x + pad, self.y + pad + size + k * lead), line, fontname=font,
                                          fontsize=size)
                x += w
            self.y += height
        self.y += 12

    def toc(self, entries: list[tuple[str, str]]) -> None:
        for label, key in entries:
            self.need(self.LEAD)
            page_no = str(self.toc_pages.get(key, 0))
            label_w = self.fitz.get_text_length(label, fontname="helv", fontsize=self.BODY)
            num_w = self.fitz.get_text_length(page_no, fontname="helv", fontsize=self.BODY)
            dot_w = self.fitz.get_text_length(".", fontname="helv", fontsize=self.BODY)
            dots = "." * max(3, int((self.RIGHT - self.LEFT - label_w - num_w - 12) / dot_w))
            self.put(self.LEFT, f"{label} {dots}")
            self.put(self.RIGHT - num_w, page_no)
            self.y += self.LEAD

    # assembly
    def render(self):
        for b in blocks(self.p):
            kind = b[0]
            if kind == "title":
                self.new_page()
                self.y = 230
                self.text(b[1], "hebo", 24, lead=30, after=24)
            elif kind == "meta":
                self.text(b[1], size=12, lead=20, after=0)
            elif kind == "notice":
                self.y = 680
                self.text(b[1], size=9, lead=12)
            elif kind == "pagebreak":
                self.page = None
            elif kind == "h1":
                self.text(b[1], "hebo", 15, lead=20, before=8, after=8, keep=3)
            elif kind == "h3":
                self.text(b[1], "hebo", 11.5, lead=16, before=6, after=4, keep=3)
            elif kind == "heading":
                self.heading(b[1], b[2])
            elif kind == "plainheading":
                self.text(b[1], "hebo", 13, lead=20, before=14, after=6, keep=3)
            elif kind == "clause":
                self.clause(b[1], b[2])
            elif kind == "para":
                self.text(b[1])
            elif kind == "table":
                self.table(b[1])
            elif kind == "toc":
                self.toc(b[1])

        total = self.doc.page_count
        for i, page in enumerate(self.doc, start=1):
            if self.p.classification:
                page.insert_text((self.LEFT, 48), f"Classification: {self.p.classification}", fontname="helv",
                                 fontsize=8, color=(0.4, 0.4, 0.4))
            footer = f"{self.p.reference or self.p.title}   |   {self.p.title}   |   Page {i} of {total}"
            page.insert_text((self.LEFT, self.H - 42), footer, fontname="helv", fontsize=8, color=(0.4, 0.4, 0.4))
        return self


def pdf_layout(p: Policy) -> "_PdfLayout":
    """Two passes: the first finds the page of every section, the second prints the contents
    page with those page numbers."""
    first = _PdfLayout(p, None).render()
    pages = first.section_pages
    first.doc.close()
    return _PdfLayout(p, pages).render()


def write_pdf(p: Policy, path: Path) -> None:
    layout = pdf_layout(p)
    stamp = "D:20260101000000Z"
    layout.doc.set_metadata({"title": p.title, "author": "Synthetic corpus generator",
                             "creationDate": stamp, "modDate": stamp})
    layout.doc.save(str(path), garbage=4, deflate=True, no_new_id=True)
    layout.doc.close()


WRITERS = {".txt": write_txt, ".docx": write_docx, ".pdf": write_pdf}


# --- Checks --------------------------------------------------------------------------------

def read_back(path: Path) -> str:
    """Extract text the way the ingestion step will, to check what a reader actually sees."""
    if path.suffix == ".pdf":
        import pymupdf

        with pymupdf.open(path) as doc:
            return "\n".join(page.get_text() for page in doc)
    if path.suffix == ".docx":
        import docx

        d = docx.Document(str(path))
        parts = [para.text for para in d.paragraphs]
        parts += [" | ".join(c.text for c in row.cells) for t in d.tables for row in t.rows]
        return "\n".join(parts)
    return path.read_text(encoding="utf-8")


def check_corpus(texts: dict[str, str]) -> list[str]:
    problems = []
    for name, text in texts.items():
        low = f" {text.lower()} "
        for word in MUST_NOT_APPEAR:
            if re.search(rf"(?<![a-z]){re.escape(word.strip())}(?![a-z])", low):
                problems.append(f"{name}: contains forbidden word {word.strip()!r}")
    for canary, owner in CANARIES.items():
        found = [n for n, t in texts.items() if canary.lower() in t.lower()]
        if found != [owner]:
            problems.append(f"canary {canary!r} found in {found}, expected only {owner}")
    if "Claims must be submitted within 15 days of trip completion." not in texts.get("travel_policy_v2.pdf", ""):
        problems.append("travel_policy_v2.pdf lost the brief's example sentence")
    return problems


def generate(out_dir: Path = DEFAULT_OUT) -> list[dict]:
    """Write every policy plus manifest.json; return the manifest entries."""
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = []
    for p in POLICIES:
        path = out_dir / p.file
        WRITERS[path.suffix](p, path)
        manifest.append({"file": p.file, "visibility": p.visibility, "owner": p.owner, "purpose": p.purpose})
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="output folder (default: data/policies)")
    args = parser.parse_args()

    entries = generate(args.out)
    texts = {}
    print(f"{'file':34s} {'visibility':13s} {'words':>6s}  printed pages (A4 layout)")
    for e, p in zip(entries, POLICIES):
        path = args.out / e["file"]
        texts[e["file"]] = read_back(path)
        layout = pdf_layout(p)
        pages = layout.doc.page_count
        layout.doc.close()
        print(f"{e['file']:34s} {e['visibility']:13s} {len(texts[e['file']].split()):6d}  {pages}")

    problems = check_corpus(texts)
    print(f"\n{len(entries)} documents + manifest.json written to {args.out}")
    if problems:
        print("CORPUS CHECK FAILED:\n  " + "\n  ".join(problems))
        sys.exit(1)
    print("Corpus checks passed: no forbidden words, canaries only in their own documents, example sentence present.")
