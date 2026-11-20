"""Text helpers for job listings: HTML -> plain text, faithful excerpts, tokens and titles."""

import hashlib
import html
import re
import unicodedata
from html.parser import HTMLParser

_BLOCK_TAGS = {
    "p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6",
    "tr", "table", "section", "article", "header", "footer", "blockquote", "pre",
}  # fmt: skip
_SKIP_TAGS = {"script", "style", "noscript", "template", "head"}
_ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍‎‏⁠﻿"))
_HTML_HINT = re.compile(r"<(p|div|br|li|ul|ol|span|strong|b|em|h[1-6]|table)\b", re.I)


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list) -> None:  # type: ignore[type-arg]
        if tag in _SKIP_TAGS:
            self._skip += 1
        elif tag == "li":
            self.parts.append("\n• ")
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def to_plain_text(raw: str | None, *, max_chars: int = 60_000) -> str | None:
    """Plain text with paragraph breaks preserved. Markup is dropped, never rendered."""
    if not raw:
        return None
    text = raw.translate(_ZERO_WIDTH)
    if _HTML_HINT.search(text):
        parser = _TextExtractor()
        parser.feed(text)
        parser.close()
        text = "".join(parser.parts)
    else:
        text = html.unescape(text)
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ")
    lines = [" ".join(line.split()) for line in text.split("\n")]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return text[:max_chars] or None


def excerpt(text: str | None, limit: int = 320) -> str | None:
    """A faithful leading excerpt cut at a word boundary (no rewriting, no added claims)."""
    if not text:
        return None
    flat = " ".join(text.split())
    if len(flat) <= limit:
        return flat
    cut = flat[:limit]
    space = cut.rfind(" ")
    if space > limit * 0.6:
        cut = cut[:space]
    return cut.rstrip(" ,;:-–—") + "…"


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


_TOKEN = re.compile(r"[a-z0-9][a-z0-9+#]*(?:\.[a-z0-9]+)*")


def tokens(text: str) -> list[str]:
    return _TOKEN.findall(normalize(text))


# Title words that describe level, not role (seniority is scored separately).
_TITLE_NOISE = frozenset(
    "senior sr sr. junior jr jr. lead staff principal head chief associate intern internship "
    "entry level mid i ii iii iv v the a an of and for in at to with m w d f x h all "
    "remote hybrid onsite contract temporary part full time".split()
)
_TITLE_SYNONYMS = {
    "developer": "engineer",
    "dev": "engineer",
    "programmer": "engineer",
    "swe": "engineer",
    "eng": "engineer",
    "back-end": "backend",
    "front-end": "frontend",
    "fullstack": "full-stack",
    "mgr": "manager",
    "admin": "administrator",
    "ml": "machine-learning",
    "ai": "artificial-intelligence",
}


def title_terms(title: str) -> set[str]:
    """Role words of a title, with common synonyms folded ("Sr. Backend Developer" ->
    {"backend", "engineer"})."""
    text = normalize(title)
    text = text.replace("full stack", "full-stack").replace("machine learning", "machine-learning")
    text = text.replace("back end", "backend").replace("front end", "frontend")
    out = set()
    for tok in re.findall(r"[a-z0-9][a-z0-9+#\-]*", text):
        tok = _TITLE_SYNONYMS.get(tok, tok)
        if tok not in _TITLE_NOISE and len(tok) > 1:
            out.add(tok)
    return out


def contains_term(haystack_norm: str, term: str) -> bool:
    """Whole-word, case/accent-insensitive search for a skill or phrase (handles C++, .NET)."""
    t = normalize(term).strip()
    if not t:
        return False
    pattern = r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9+#])"
    return re.search(pattern, haystack_norm) is not None
