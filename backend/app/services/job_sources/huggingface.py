"""Adapter for the Hugging Face dataset ``feder-cr/jobs``.

Schema (verified 2026-11-18, manifest schema 3): the dataset is rebuilt every few hours into
``library/builds/<build>/jobs_<n>.parquet`` (newest first, ~50k rows each) and described by
``library/manifest.json``. Columns: url, title, company, location, country (ISO alpha-2, often
null), posted_at (naive UTC timestamp), description (plain text or HTML). ``titles_only``
chunks have no description and are skipped.

There is no record id column, so the stable id is the SHA-256 of the normalized posting URL
(scheme/host lowercased, fragment and trailing slash removed). URLs are unique per build.
Nothing in the dataset says whether a listing is still open, so imports never claim it is.
"""

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from app.config import Settings
from app.logging import get_logger
from app.services.job_sources import Chunk, Snapshot, SourceRecord
from app.services.job_text import sha256_hex

log = get_logger(__name__)

SOURCE_NAME = "huggingface:feder-cr/jobs"
_PLACEHOLDER_COMPANIES = {"", "unknown", "n/a", "na", "none", "confidential"}


def normalize_url(url: str) -> str | None:
    url = url.strip()
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        return None
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, parts.query, ""))


def _aware(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _clean(value: Any, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    value = " ".join(value.split())
    return value[:limit] or None


def record_from_row(row: dict[str, Any], *, build: str, chunk: str) -> SourceRecord | None:
    """Map one dataset row onto a SourceRecord, or None if it can't be used safely."""
    raw_url = row.get("url")
    title = _clean(row.get("title"), 500)
    if not isinstance(raw_url, str) or not title:
        return None
    key = normalize_url(raw_url)
    if key is None:
        return None  # not an http(s) link: unusable as an id, and never shown as a link
    company = _clean(row.get("company"), 300)
    if company and company.lower() in _PLACEHOLDER_COMPANIES:
        company = None
    country = row.get("country")
    country = country.upper() if isinstance(country, str) and len(country) == 2 else None
    return SourceRecord(
        source_job_id=sha256_hex(key),
        url=raw_url.strip()[:2048],
        title=title,
        company=company,
        location=_clean(row.get("location"), 500),
        country=country if country and country.isalpha() else None,
        posted_at=_aware(row.get("posted_at")),
        description=row.get("description") if isinstance(row.get("description"), str) else None,
        metadata={"build": build, "file": chunk, "country_raw": row.get("country")},
    )


class HuggingFaceJobsSource:
    name = SOURCE_NAME

    def __init__(self, settings: Settings) -> None:
        self.repo = settings.hf_jobs_repo
        self.token = settings.hf_token.get_secret_value() if settings.hf_token else None

    def snapshot(self) -> Snapshot:
        from huggingface_hub import hf_hub_download

        path = hf_hub_download(
            self.repo, "library/manifest.json", repo_type="dataset", token=self.token
        )
        with open(path, encoding="utf-8") as fh:
            manifest = json.load(fh)
        chunks = [
            Chunk(
                name=c["name"],
                newest=_aware(c["newest"]) or datetime.min.replace(tzinfo=UTC),
                oldest=_aware(c["oldest"]) or datetime.min.replace(tzinfo=UTC),
                rows=int(c.get("rows") or 0),
            )
            for c in manifest.get("chunks", [])
            if not c.get("titles_only")
        ]
        chunks.sort(key=lambda c: c.newest, reverse=True)
        return Snapshot(
            build=manifest["build"], built_at=_aware(manifest.get("built_at")), chunks=chunks
        )

    def read_chunk(self, snapshot: Snapshot, chunk: Chunk) -> Iterator[SourceRecord]:
        import datasets

        uri = f"hf://datasets/{self.repo}/library/builds/{snapshot.build}/{chunk.name}"
        ds = datasets.load_dataset(
            "parquet", data_files={"train": [uri]}, split="train", streaming=True, token=self.token
        )
        for row in ds:
            record = record_from_row(row, build=snapshot.build, chunk=chunk.name)
            if record is not None:
                yield record
