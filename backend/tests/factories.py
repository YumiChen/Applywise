"""Helpers for building test documents."""

import io
import zipfile

SAMPLE_RESUME_LINES = [
    "Jane Doe",
    "jane.doe@example.com | +1 555 0100 | Toronto, Canada",
    "SUMMARY",
    "Backend engineer with 7 years of experience building Python services.",
    "EXPERIENCE",
    "Senior Software Engineer, Acme Analytics, Toronto",
    "Jan 2020 - Present",
    "- Led migration of billing services to PostgreSQL, cutting costs by 30%",
    "- Built FastAPI microservices handling 2 million requests per day",
    "Software Engineer, Globex Corporation, Ottawa",
    "Jun 2016 - Dec 2019",
    "- Maintained Django applications and Celery pipelines",
    "SKILLS",
    "Python, FastAPI, Django, PostgreSQL, Celery, Docker",
    "EDUCATION",
    "BSc Computer Science, University of Waterloo, 2012 - 2016",
]
SAMPLE_RESUME_TEXT = "\n".join(SAMPLE_RESUME_LINES)


def make_pdf(lines: list[str]) -> bytes:
    """Minimal valid single-page PDF with real extractable text."""

    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    content = (
        "BT /F1 10 Tf 50 760 Td 13 TL " + " ".join(f"({esc(line)}) Tj T*" for line in lines) + " ET"
    )
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(content)} >>\nstream\n{content}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{obj}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return out


def make_docx(lines: list[str]) -> bytes:
    import docx

    document = docx.Document()
    for line in lines:
        document.add_paragraph(line)
    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()


def make_zip_bomb_docx() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("word/document.xml", b"\0" * (60 * 1024 * 1024))
    return buf.getvalue()


def grounded_structured() -> dict:
    """What a faithful extraction of SAMPLE_RESUME_TEXT looks like."""
    return {
        "full_name": "Jane Doe",
        "contact": {
            "email": "jane.doe@example.com",
            "phone": "+1 555 0100",
            "location": "Toronto, Canada",
            "links": [],
        },
        "summary": "Backend engineer with 7 years of experience building Python services.",
        "experience": [
            {
                "employer": "Acme Analytics",
                "title": "Senior Software Engineer",
                "location": "Toronto",
                "start_date": "Jan 2020",
                "end_date": None,
                "is_current": True,
                "responsibilities": [],
                "achievements": [
                    "Led migration of billing services to PostgreSQL, cutting costs by 30%",
                    "Built FastAPI microservices handling 2 million requests per day",
                ],
                "technologies": ["PostgreSQL", "FastAPI"],
            },
            {
                "employer": "Globex Corporation",
                "title": "Software Engineer",
                "location": "Ottawa",
                "start_date": "Jun 2016",
                "end_date": "Dec 2019",
                "responsibilities": ["Maintained Django applications and Celery pipelines"],
            },
        ],
        "skills": ["Python", "FastAPI", "Django", "PostgreSQL", "Celery", "Docker"],
        "education": [
            {
                "institution": "University of Waterloo",
                "degree": "BSc",
                "field_of_study": "Computer Science",
                "start_date": "2012",
                "end_date": "2016",
            }
        ],
    }
