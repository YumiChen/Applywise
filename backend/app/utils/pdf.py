"""PDF files for employers: the tailored resume and the cover letter.

Rendered with fpdf2's built-in Helvetica, which covers Western European text. Typographic
punctuation is mapped to plain equivalents and any other character outside Latin-1 is replaced
with "?" (a Unicode font would be needed for e.g. CJK names).
"""

import re
import unicodedata
from datetime import date
from typing import Any

from fpdf import FPDF

_PUNCTUATION = str.maketrans(
    {
        0x2018: "'",  # curly quotes
        0x2019: "'",
        0x201C: '"',
        0x201D: '"',
        0x2010: "-",  # hyphens and dashes
        0x2011: "-",
        0x2013: "-",
        0x2014: "-",
        0x2022: "-",  # bullet
        0x2026: "...",
        0x00A0: " ",  # non-breaking / thin spaces
        0x2009: " ",
        0x200B: "",  # zero-width space
    }
)
_BULLET = chr(0xB7)  # middle dot (Latin-1)
_INK = (20, 20, 20)
_MUTED = (90, 90, 90)


def _t(value: Any) -> str:
    text = str(value or "").translate(_PUNCTUATION)
    return text.encode("latin-1", "replace").decode("latin-1").strip()


def safe_filename(*parts: str | None, fallback: str = "Document") -> str:
    """'Jane Doe Resume.pdf' style names, without characters forms or file systems reject."""
    name = unicodedata.normalize("NFKD", " ".join(p for p in parts if p))
    name = re.sub(r"[^A-Za-z0-9 ._-]+", "", name).strip(" .")
    name = re.sub(r"\s+", " ", name)[:80]
    return f"{name or fallback}.pdf"


class _Doc(FPDF):
    def __init__(self) -> None:
        super().__init__(format="Letter", unit="mm")
        self.set_margins(18, 16, 18)
        self.set_auto_page_break(auto=True, margin=16)
        self.set_creator("ApplyWise")
        self.add_page()

    def para(self, text: Any, *, size: float = 10, style: str = "", color=_INK, h: float = 5):
        text = _t(text)
        if not text:
            return
        self.set_font("Helvetica", style, size)
        self.set_text_color(*color)
        self.multi_cell(0, h, text, new_x="LMARGIN", new_y="NEXT")

    def heading(self, text: str) -> None:
        self.ln(3)
        self.set_font("Helvetica", "B", 11)
        self.set_text_color(*_INK)
        self.cell(0, 6, text.upper(), new_x="LMARGIN", new_y="NEXT")
        y = self.get_y()
        self.set_draw_color(160, 160, 160)
        self.line(self.l_margin, y, self.w - self.r_margin, y)
        self.ln(1.5)

    def bullet(self, text: Any) -> None:
        text = _t(text)
        if not text:
            return
        self.set_font("Helvetica", "", 10)
        self.set_text_color(*_INK)
        indent = 4
        self.set_x(self.l_margin + indent)
        self.cell(3, 5, _BULLET)
        self.multi_cell(0, 5, text, new_x="LMARGIN", new_y="NEXT")

    def pdf_bytes(self) -> bytes:
        return bytes(self.output())


def _join(*parts: Any, sep: str = "  |  ") -> str:
    return sep.join(_t(p) for p in parts if _t(p))


def _dates(start: Any, end: Any) -> str:
    return _join(start, end, sep=" - ")


def resume_pdf(content: dict[str, Any]) -> bytes:
    doc = _Doc()
    doc.set_title(_t(content.get("full_name")) or "Resume")
    doc.para(content.get("full_name"), size=18, style="B", h=8)
    doc.para(content.get("headline"), size=11, color=_MUTED, h=6)
    contact = content.get("contact") or {}
    doc.para(
        _join(contact.get("email"), contact.get("phone"), contact.get("location")),
        size=9,
        color=_MUTED,
    )
    doc.para(_join(*(contact.get("links") or [])), size=9, color=_MUTED)

    if content.get("summary"):
        doc.heading("Summary")
        doc.para(content["summary"])
    if content.get("experience"):
        doc.heading("Experience")
        for i, e in enumerate(content["experience"]):
            if i:
                doc.ln(2)
            end = "Present" if e.get("is_current") else e.get("end_date")
            doc.para(_join(e.get("title"), e.get("employer"), sep=" - "), style="B")
            doc.para(
                _join(_dates(e.get("start_date"), end), e.get("location")), size=9, color=_MUTED
            )
            doc.para(e.get("summary"))
            for b in (e.get("responsibilities") or []) + (e.get("achievements") or []):
                doc.bullet(b)
            if e.get("technologies"):
                doc.para("Technologies: " + ", ".join(map(str, e["technologies"])), size=9)
    if content.get("skills") or content.get("technologies"):
        doc.heading("Skills")
        if content.get("skills"):
            doc.para(", ".join(map(str, content["skills"])))
        if content.get("technologies"):
            doc.para(", ".join(map(str, content["technologies"])))
    if content.get("projects"):
        doc.heading("Projects")
        for p in content["projects"]:
            doc.para(_join(p.get("name"), p.get("role"), sep=" - "), style="B")
            doc.para(p.get("url"), size=9, color=_MUTED)
            doc.para(p.get("description"))
            if p.get("technologies"):
                doc.para("Technologies: " + ", ".join(map(str, p["technologies"])), size=9)
    if content.get("education"):
        doc.heading("Education")
        for ed in content["education"]:
            doc.para(_join(ed.get("degree"), ed.get("field_of_study"), sep=", "), style="B")
            doc.para(
                _join(ed.get("institution"), _dates(ed.get("start_date"), ed.get("end_date"))),
                size=9,
                color=_MUTED,
            )
            doc.para(ed.get("grade"))
            for d in ed.get("details") or []:
                doc.bullet(d)
    if content.get("certifications"):
        doc.heading("Certifications")
        for c in content["certifications"]:
            doc.bullet(_join(c.get("name"), c.get("issuer"), c.get("date_obtained"), sep=" - "))
    if content.get("languages"):
        doc.heading("Languages")
        doc.para(
            ", ".join(
                _t(lang.get("language"))
                + (f" ({_t(lang['proficiency'])})" if lang.get("proficiency") else "")
                for lang in content["languages"]
                if lang.get("language")
            )
        )
    return doc.pdf_bytes()


def cover_letter_pdf(text: str, *, name: str | None, contact_line: str | None) -> bytes:
    doc = _Doc()
    doc.set_title(f"Cover letter - {_t(name)}" if name else "Cover letter")
    doc.para(name, size=14, style="B", h=7)
    doc.para(contact_line, size=9, color=_MUTED)
    doc.ln(4)
    doc.para(date.today().strftime("%B %d, %Y").replace(" 0", " "))
    doc.ln(4)
    for block in re.split(r"\n\s*\n", text.strip()):
        doc.para(" ".join(block.split()), size=10.5, h=5.5)
        doc.ln(3)
    return doc.pdf_bytes()
