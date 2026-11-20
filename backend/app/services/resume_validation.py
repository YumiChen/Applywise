"""Deterministic grounding checks for AI-produced resume content.

Every factual item in structured content (names, employers, titles, institutions, skills, dates,
metrics…) is checked against the source text it was derived from. Anything not found is
returned as a warning so the user can review it before approving. This never relies on an LLM.

The same checker is reused for job-tailored resumes (milestone 4), where the "source" is the
approved master resume.
"""

import re
import unicodedata
from typing import Any

_STOPWORDS = frozenset(
    "a an and at by for from in of on or the to with & - inc ltd llc co corp corporation "
    "company plc gmbh university college school".split()
)
_TOKEN = re.compile(r"[a-z0-9][a-z0-9+#.]*")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_YEAR = re.compile(r"\b(19|20)\d{2}\b")

# Short atomic fields that must appear (as tokens) in the source.
_ATOMIC_FIELDS: dict[str, tuple[str, ...]] = {
    "experience": ("employer", "title", "location"),
    "education": ("institution", "degree", "field_of_study"),
    "certifications": ("name", "issuer", "credential_id"),
    "languages": ("language",),
    "projects": ("name",),
}
_DATE_FIELDS = ("start_date", "end_date", "date_obtained", "expiry_date")
_LIST_FIELDS = ("technologies",)
_PROSE_LISTS = ("responsibilities", "achievements", "details")
_PROSE_FIELDS = ("summary", "description")


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return text.lower()


def _tokens(text: str) -> list[str]:
    return [t.rstrip(".") for t in _TOKEN.findall(_normalize(text))]


class SourceIndex:
    def __init__(self, source_text: str) -> None:
        self.text = _normalize(source_text)
        self.tokens = set(_tokens(source_text))
        self.compact = re.sub(r"[^a-z0-9]", "", self.text)
        self.numbers = {n.replace(",", "") for n in _NUMBER.findall(self.text)}

    def contains_phrase(self, value: str) -> bool:
        """True if all significant tokens of ``value`` occur in the source."""
        toks = [t for t in _tokens(value) if t not in _STOPWORDS]
        if not toks:
            return True
        if all(t in self.tokens for t in toks):
            return True
        # Fallback for punctuation/spacing variants: "Node.js" vs "NodeJS", emails, phones.
        compact = re.sub(r"[^a-z0-9]", "", _normalize(value))
        return bool(compact) and compact in self.compact

    def contains_date(self, value: str) -> bool:
        years = [m.group(0) for m in _YEAR.finditer(value)]
        if years:
            return all(y in self.tokens for y in years)
        return self.contains_phrase(value)

    def unsupported_numbers(self, value: str) -> list[str]:
        return [
            n
            for n in (x.replace(",", "") for x in _NUMBER.findall(_normalize(value)))
            if n not in self.numbers
        ]

    def prose_overlap(self, value: str) -> float:
        toks = [t for t in _tokens(value) if t not in _STOPWORDS and len(t) > 2]
        if not toks:
            return 1.0
        return sum(t in self.tokens for t in toks) / len(toks)


def _warn(path: str, value: str, reason: str) -> dict[str, Any]:
    return {"path": path, "value": value[:300], "reason": reason}


def find_unsupported_claims(
    content: dict[str, Any], source_text: str, *, prose_threshold: float = 0.6
) -> list[dict[str, Any]]:
    """Return warnings for items in ``content`` that the source text does not support.

    reasons:
      ``not_in_source``      atomic fact (name, employer, skill, …) not found
      ``date_not_in_source`` a year/date not present in the source
      ``number_not_in_source`` a metric/number in prose not present in the source
      ``reworded``           prose with low word overlap — review for accuracy
    """
    idx = SourceIndex(source_text)
    warnings: list[dict[str, Any]] = []

    def atomic(path: str, value: Any) -> None:
        if isinstance(value, str) and value.strip() and not idx.contains_phrase(value):
            warnings.append(_warn(path, value, "not_in_source"))

    def date(path: str, value: Any) -> None:
        if (
            isinstance(value, str)
            and value.strip()
            and value.strip().lower()
            not in {
                "present",
                "current",
                "now",
            }
            and not idx.contains_date(value)
        ):
            warnings.append(_warn(path, value, "date_not_in_source"))

    def prose(path: str, value: Any) -> None:
        if not isinstance(value, str) or not value.strip():
            return
        numbers = idx.unsupported_numbers(value)
        if numbers:
            warnings.append(_warn(path, value, "number_not_in_source"))
        elif idx.prose_overlap(value) < prose_threshold:
            warnings.append(_warn(path, value, "reworded"))

    atomic("full_name", content.get("full_name"))
    atomic("headline", content.get("headline"))
    contact = content.get("contact") or {}
    for key in ("email", "phone", "location"):
        atomic(f"contact.{key}", contact.get(key))
    for i, link in enumerate(contact.get("links") or []):
        atomic(f"contact.links[{i}]", link)
    prose("summary", content.get("summary"))
    for field in ("skills", "technologies"):
        for i, item in enumerate(content.get(field) or []):
            atomic(f"{field}[{i}]", item)

    for section, fields in _ATOMIC_FIELDS.items():
        for i, entry in enumerate(content.get(section) or []):
            if not isinstance(entry, dict):
                continue
            base = f"{section}[{i}]"
            for field in fields:
                atomic(f"{base}.{field}", entry.get(field))
            for field in _DATE_FIELDS:
                date(f"{base}.{field}", entry.get(field))
            for field in _LIST_FIELDS:
                for j, item in enumerate(entry.get(field) or []):
                    atomic(f"{base}.{field}[{j}]", item)
            for field in _PROSE_FIELDS:
                prose(f"{base}.{field}", entry.get(field))
            for field in _PROSE_LISTS:
                for j, item in enumerate(entry.get(field) or []):
                    prose(f"{base}.{field}[{j}]", item)
    return warnings


def render_resume_text(content: dict[str, Any]) -> str:
    """Plain-text rendering of structured content (for matching, grounding, ATS output)."""
    lines: list[str] = []

    def add(*parts: Any, sep: str = " · ") -> None:
        text = sep.join(str(p) for p in parts if p)
        if text:
            lines.append(text)

    add(content.get("full_name"))
    add(content.get("headline"))
    contact = content.get("contact") or {}
    add(
        contact.get("email"),
        contact.get("phone"),
        contact.get("location"),
        *(contact.get("links") or []),
    )
    if content.get("summary"):
        lines += ["", "SUMMARY", content["summary"]]
    if content.get("experience"):
        lines += ["", "EXPERIENCE"]
        for e in content["experience"]:
            end = "Present" if e.get("is_current") else e.get("end_date")
            add(e.get("title"), e.get("employer"), e.get("location"))
            add(e.get("start_date"), end, sep=" – ")
            add(e.get("summary"))
            for b in (e.get("responsibilities") or []) + (e.get("achievements") or []):
                lines.append(f"- {b}")
            if e.get("technologies"):
                lines.append("Technologies: " + ", ".join(e["technologies"]))
    if content.get("skills") or content.get("technologies"):
        lines += ["", "SKILLS"]
        if content.get("skills"):
            lines.append(", ".join(content["skills"]))
        if content.get("technologies"):
            lines.append(", ".join(content["technologies"]))
    if content.get("education"):
        lines += ["", "EDUCATION"]
        for ed in content["education"]:
            add(ed.get("degree"), ed.get("field_of_study"), ed.get("institution"))
            add(ed.get("start_date"), ed.get("end_date"), sep=" – ")
            add(ed.get("grade"))
            for d in ed.get("details") or []:
                lines.append(f"- {d}")
    if content.get("certifications"):
        lines += ["", "CERTIFICATIONS"]
        for c in content["certifications"]:
            add(c.get("name"), c.get("issuer"), c.get("date_obtained"))
    if content.get("languages"):
        lines += ["", "LANGUAGES"]
        lines.append(
            ", ".join(
                f"{lang.get('language')}"
                + (f" ({lang['proficiency']})" if lang.get("proficiency") else "")
                for lang in content["languages"]
                if lang.get("language")
            )
        )
    if content.get("projects"):
        lines += ["", "PROJECTS"]
        for p in content["projects"]:
            add(p.get("name"), p.get("role"), p.get("url"))
            add(p.get("description"))
            if p.get("technologies"):
                lines.append("Technologies: " + ", ".join(p["technologies"]))
    return "\n".join(lines).strip()
