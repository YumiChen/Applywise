import pytest

from app.utils.documents import (
    DOCX_MIME,
    PDF_MIME,
    TXT_MIME,
    DocumentError,
    extract_text,
    sanitize_filename,
    validate_upload,
)
from tests.factories import (
    SAMPLE_RESUME_LINES,
    SAMPLE_RESUME_TEXT,
    make_docx,
    make_pdf,
    make_zip_bomb_docx,
)

MB = 1024 * 1024


@pytest.mark.parametrize(
    ("name", "data", "mime"),
    [
        ("cv.pdf", make_pdf(SAMPLE_RESUME_LINES), PDF_MIME),
        ("cv.docx", make_docx(SAMPLE_RESUME_LINES), DOCX_MIME),
        ("cv.txt", SAMPLE_RESUME_TEXT.encode(), TXT_MIME),
    ],
)
def test_supported_formats_extract_text(name: str, data: bytes, mime: str) -> None:
    file = validate_upload(name, data, 10 * MB)
    assert file.mime_type == mime
    text = extract_text(file)
    assert "Acme Analytics" in text and "University of Waterloo" in text


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("cv.docx", make_pdf(SAMPLE_RESUME_LINES)),  # PDF disguised as DOCX
        ("cv.pdf", SAMPLE_RESUME_TEXT.encode()),  # text disguised as PDF
        ("cv.txt", b"\x00\x01\x02binary" * 20),  # binary disguised as text
        ("cv.exe", b"MZ" + b"\x00" * 100),
        ("cv", SAMPLE_RESUME_TEXT.encode()),
    ],
)
def test_mismatched_or_unsupported_files_rejected(name: str, data: bytes) -> None:
    with pytest.raises(DocumentError):
        validate_upload(name, data, 10 * MB)


def test_oversize_and_empty_rejected() -> None:
    with pytest.raises(DocumentError, match="larger than"):
        validate_upload("cv.txt", b"a" * (MB + 1), MB)
    with pytest.raises(DocumentError, match="empty"):
        validate_upload("cv.txt", b"", MB)


def test_docx_zip_bomb_rejected() -> None:
    with pytest.raises(DocumentError, match="too large"):
        validate_upload("cv.docx", make_zip_bomb_docx(), 10 * MB)


def test_file_without_text_rejected() -> None:
    file = validate_upload("scan.pdf", make_pdf([]), 10 * MB)
    with pytest.raises(DocumentError, match="readable text"):
        extract_text(file)


def test_filename_sanitized() -> None:
    assert sanitize_filename("../../etc/passwd") == "passwd"
    assert sanitize_filename("my résumé<script>.pdf") == "my résumé_script_.pdf"
    assert sanitize_filename(None) == "resume"
