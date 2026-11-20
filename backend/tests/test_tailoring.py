import io

from app.services import tailoring
from app.services.tailoring import TailoredRole, TailoringPlan
from app.utils.documents import extract_links, extract_text, validate_upload
from tests.factories import SAMPLE_RESUME_LINES, grounded_structured, make_docx, make_pdf

MB = 1024 * 1024


def _plan(achievements: list[str]) -> TailoringPlan:
    return TailoringPlan(experience=[TailoredRole(index=0, achievements=achievements)])


def test_dropped_metrics_are_restored_as_achievements() -> None:
    master = grounded_structured()
    content = tailoring.apply_plan(
        master, _plan(["Built FastAPI microservices for 2 million requests a day"])
    )
    assert content["experience"][0]["achievements"] == [
        "Built FastAPI microservices for 2 million requests a day",
        "Led migration of billing services to PostgreSQL, cutting costs by 30%",
    ]


def test_kept_metrics_are_not_duplicated() -> None:
    master = grounded_structured()
    plan = _plan(
        [
            "Cut billing costs by 30% by migrating services to PostgreSQL",
            "Built FastAPI microservices handling 2 million requests per day",
        ]
    )
    content = tailoring.apply_plan(master, plan)
    assert len(content["experience"][0]["achievements"]) == 2


def test_find_addresses_skips_emails() -> None:
    text = "jane@example.com | linkedin.com/in/jane | https://github.com/jane. www.jane.dev"
    assert tailoring.find_addresses(text) == [
        "linkedin.com/in/jane",
        "https://github.com/jane",
        "www.jane.dev",
    ]
    assert tailoring.find_addresses("Node.js, Vue.js and ASP.NET") == []


def test_link_text_is_replaced_by_its_address() -> None:
    addresses = ["https://www.linkedin.com/in/jane", "https://github.com/jane", "https://jane.dev"]
    assert tailoring.resolve_links(["GitHub", "LinkedIn", "Portfolio"], addresses) == [
        "https://github.com/jane",
        "https://www.linkedin.com/in/jane",
        "https://jane.dev",
    ]
    # Addresses are kept; a text link with no address in the resume is kept as written.
    assert tailoring.resolve_links(["github.com/jane", "Blog"], []) == ["github.com/jane", "Blog"]


def test_hyperlink_addresses_are_extracted_from_files() -> None:
    import docx
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from pypdf import PdfReader, PdfWriter
    from pypdf.annotations import Link

    document = docx.Document(io.BytesIO(make_docx(SAMPLE_RESUME_LINES)))
    document.part.relate_to("https://www.linkedin.com/in/jane", RT.HYPERLINK, is_external=True)
    document.part.relate_to("mailto:jane.doe@example.com", RT.HYPERLINK, is_external=True)
    buf = io.BytesIO()
    document.save(buf)

    writer = PdfWriter()
    writer.append(PdfReader(io.BytesIO(make_pdf(SAMPLE_RESUME_LINES))))
    writer.add_annotation(0, Link(rect=(50, 700, 150, 720), url="https://github.com/jane"))
    pdf = io.BytesIO()
    writer.write(pdf)

    for name, data, url in [
        ("cv.docx", buf.getvalue(), "https://www.linkedin.com/in/jane"),
        ("cv.pdf", pdf.getvalue(), "https://github.com/jane"),
    ]:
        file = validate_upload(name, data, 10 * MB)
        assert extract_links(file) == [url]
        assert extract_text(file).endswith(f"Links:\n{url}")
