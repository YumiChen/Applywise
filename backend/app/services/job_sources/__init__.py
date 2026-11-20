"""Job source adapters.

A source publishes *snapshots* split into *chunks* (files) with a known time range, so imports
can read only what's new. Each source maps its fixed schema directly onto ``SourceRecord``;
adding another provider means adding another adapter, nothing else.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol


@dataclass(frozen=True)
class SourceRecord:
    source_job_id: str  # stable id within the source
    url: str  # posting URL exactly as published (validated http/https)
    title: str
    company: str | None
    location: str | None
    country: str | None  # ISO alpha-2 if the source gives one
    posted_at: datetime | None  # timezone-aware
    description: str | None  # raw (may be HTML)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Chunk:
    name: str
    newest: datetime
    oldest: datetime
    rows: int


@dataclass(frozen=True)
class Snapshot:
    build: str
    built_at: datetime | None
    chunks: list[Chunk]  # newest first


class JobSource(Protocol):
    name: str

    def snapshot(self) -> Snapshot: ...

    def read_chunk(self, snapshot: Snapshot, chunk: Chunk) -> Iterator[SourceRecord]: ...
