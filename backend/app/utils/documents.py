"""Upload validation and text extraction for resumes (PDF, DOCX, TXT).

The file type is decided by content (magic bytes / structure), not by the client-supplied
Content-Type, and must agree with the file extension.
"""

import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass
from pathlib import PurePath

PDF_MIME = "application/pdf"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
TXT_MIME = "text/plain"

_EXTENSIONS = {".pdf": PDF_MIME, ".docx": DOCX_MIME, ".txt": TXT_MIME}
MAX_PDF_PAGES = 30
MAX_DOCX_UNCOMPRESSED = 50 * 1024 * 1024
MAX_DOCX_RATIO = 100
MIN_TEXT_CHARS = 50


class DocumentError(ValueError):
    """Message is safe to show to the user."""


@dataclass(frozen=True)
class ValidatedFile:
    filename: str
    extension: str
    mime_type: str
    data: bytes


def sanitize_filename(name: str | None) -> str:
    base = PurePath(name or "resume").name
    base = unicodedata.normalize("NFKC", base)
    base = re.sub(r"[^\w.\- ()]", "_", base).strip(" .")
    return (base or "resume")[:200]


def _sniff(data: bytes) -> str | None:
    if data.startswith(b"%PDF-"):
        return PDF_MIME
    if data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                names = set(zf.namelist())
                if "word/document.xml" in names and "[Content_Types].xml" in names:
                    total = sum(i.file_size for i in zf.infolist())
                    if total > MAX_DOCX_UNCOMPRESSED or total > MAX_DOCX_RATIO * max(len(data), 1):
                        raise DocumentError("This DOCX file is too large when uncompressed.")
                    return DOCX_MIME
        except zipfile.BadZipFile:
            return None
        return None
    if b"\x00" in data[:8192]:
        return None
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return TXT_MIME


def validate_upload(filename: str | None, data: bytes, max_bytes: int) -> ValidatedFile:
    if not data:
        raise DocumentError("The file is empty.")
    if len(data) > max_bytes:
        raise DocumentError(f"The file is larger than {max_bytes // (1024 * 1024)} MB.")
    safe_name = sanitize_filename(filename)
    ext = PurePath(safe_name).suffix.lower()
    expected = _EXTENSIONS.get(ext)
    if expected is None:
        raise DocumentError("Unsupported file type. Upload a PDF, DOCX or TXT file.")
    actual = _sniff(data)
    if actual != expected:
        raise DocumentError("The file's contents don't match its extension, or it is damaged.")
    return ValidatedFile(filename=safe_name, extension=ext, mime_type=expected, data=data)


def _normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).replace("\x00", "")
    text = re.sub(r"[ \t\f\v]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _pdf_text(data: bytes) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise DocumentError("Password-protected PDFs are not supported.")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise DocumentError(f"PDFs longer than {MAX_PDF_PAGES} pages are not supported.")
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    except DocumentError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError) as exc:
        raise DocumentError("This PDF could not be read.") from exc


def _docx_text(data: bytes) -> str:
    import docx

    try:
        document = docx.Document(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001 - python-docx raises many types
        raise DocumentError("This DOCX file could not be read.") from exc
    parts = [p.text for p in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            parts.append(" | ".join(cell.text for cell in row.cells))
    return "\n".join(parts)


_URL_SCHEMES = ("http://", "https://")
MAX_LINKS = 20


def _pdf_links(data: bytes) -> list[str]:
    from pypdf import PdfReader

    out: list[str] = []
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        return out
    for page in reader.pages[:MAX_PDF_PAGES]:
        for annot in page.get("/Annots") or []:
            obj = annot.get_object()
            if obj.get("/Subtype") != "/Link":
                continue
            action = obj.get("/A")
            uri = action.get_object().get("/URI") if action is not None else None
            if isinstance(uri, (str, bytes)):
                out.append(uri.decode("utf-8", "ignore") if isinstance(uri, bytes) else uri)
    return out


def _docx_links(data: bytes) -> list[str]:
    import docx

    document = docx.Document(io.BytesIO(data))
    return [
        rel.target_ref
        for rel in document.part.rels.values()
        if rel.is_external and rel.reltype.endswith("/hyperlink")
    ]


def extract_links(file: ValidatedFile) -> list[str]:
    """Web addresses behind the document's hyperlinks (e.g. a "LinkedIn" link's URL).

    Best effort: an unreadable file yields no links. mailto:/tel: links are skipped — the
    email address and phone number are part of the visible text.
    """
    try:
        if file.mime_type == PDF_MIME:
            raw = _pdf_links(file.data)
        elif file.mime_type == DOCX_MIME:
            raw = _docx_links(file.data)
        else:
            return []
    except Exception:  # noqa: BLE001 - parsers raise many types; links are optional
        return []
    links: list[str] = []
    for link in raw:
        link = link.strip()
        if link.lower().startswith(_URL_SCHEMES) and len(link) <= 500 and link not in links:
            links.append(link)
    return links[:MAX_LINKS]


def extract_text(file: ValidatedFile) -> str:
    """The document's text. Hyperlink addresses that aren't visible in the text (a link shown
    as "LinkedIn") are appended in a "Links" section, so they can be copied as written."""
    if file.mime_type == PDF_MIME:
        raw = _pdf_text(file.data)
    elif file.mime_type == DOCX_MIME:
        raw = _docx_text(file.data)
    else:
        raw = file.data.decode("utf-8")
    text = _normalize_text(raw)
    if len(text) < MIN_TEXT_CHARS:
        raise DocumentError(
            "We couldn't find readable text in this file (scanned PDFs aren't supported yet). "
            "Try another format or enter your details manually."
        )
    hidden = [link for link in extract_links(file) if link not in text]
    if hidden:
        text += "\n\nLinks:\n" + "\n".join(hidden)
    return text
