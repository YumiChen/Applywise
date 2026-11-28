"""Read a job posting from a link a user pasted.

In order, cheapest and most exact first:

1. Job boards with a public posting API (verified 2026-11-19):
   * Greenhouse: ``boards.greenhouse.io/<board>/jobs/<id>`` (also ``job-boards.greenhouse.io``)
     -> ``boards-api.greenhouse.io/v1/boards/<board>/jobs/<id>``. 404 = no longer posted.
   * SmartRecruiters: ``jobs.smartrecruiters.com/<company>/<id>-<slug>``
     -> ``api.smartrecruiters.com/v1/companies/<company>/postings/<id>``. 404 or
     ``active: false`` = no longer posted.
   * Greenhouse embedded in a company site: ``…?gh_jid=<id>`` on a page that loads
     ``greenhouse.io/embed/job_board/js?for=<board>`` -> the Greenhouse API above.
   * Oracle Recruiting Cloud (verified 2026-11-26):
     ``<tenant>.oraclecloud.com/hcmUI/CandidateExperience/<lang>/sites/<site>/job/<id>``
     -> ``<tenant>.oraclecloud.com/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails``
     (``finder=ById;Id="<id>",siteNumber=<site>``). No items = no longer posted. The API
     doesn't name the company.
   * BambooHR (verified 2026-11-27): ``<company>.bamboohr.com/careers/<id>``
     -> ``<company>.bamboohr.com/careers/<id>/detail``; the company name is the page's
     ``og:site_name``.
   * UKG / UltiPro (verified 2026-11-27):
     ``recruiting.ultipro.*/…/OpportunityDetail?opportunityId=…`` pages carry
     the job as JSON in a script (``US.Opportunity.CandidateOpportunityDetail``). It doesn't
     name the company.
2. The page's schema.org ``JobPosting`` data (JSON-LD). Lever, Ashby, Workday and most careers
   sites publish it. ``validThrough`` in the past = closed.
3. An AI model reads the page text (only when one is configured for ``job_extraction``).

Pages that block automated reading or need a sign-in (LinkedIn, Indeed…) fail with a message
asking the user to enter the details themselves. Nothing here sends personal data anywhere: the
only requests are GETs of the URL the user gave and of the job board's public API.

Safety: the server fetches user-supplied URLs, so every request (and every redirect) must be
http(s) on the default port and resolve to public addresses only.
"""

import asyncio
import html
import ipaddress
import json
import re
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, urljoin, urlsplit

import httpx
from pydantic import BaseModel, Field

from app.services.job_sources.huggingface import normalize_url
from app.services.job_text import sha256_hex, to_plain_text

MAX_BYTES = 3_000_000
MAX_REDIRECTS = 5
MAX_PAGE_TEXT = 20_000
TIMEOUT = httpx.Timeout(15.0, connect=10.0)
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/130.0 Safari/537.36"
)


class LinkReadError(Exception):
    """The link couldn't be read. The message is safe to show to the user."""


class JobClosed(LinkReadError):
    """The posting is gone or says it no longer takes applications."""


@dataclass(frozen=True)
class Posting:
    title: str
    company: str | None
    location: str | None
    country: str | None  # ISO alpha-2 if stated
    description: str | None  # raw (may be HTML)
    posted_at: datetime | None
    method: str  # ats_api | structured_data | ai
    # True when the job board itself said the posting is live.
    confirmed_open: bool = False


class ExtractedPosting(BaseModel):
    """What the AI model returns for a page without structured job data."""

    is_job_posting: bool = Field(description="True only if the page shows one job posting.")
    closed: bool = Field(
        default=False,
        description="True if the page says the job is closed or no longer accepting applications.",
    )
    title: str | None = Field(default=None, description="Job title, exactly as on the page.")
    company: str | None = Field(default=None, description="Hiring company, as on the page.")
    location: str | None = Field(default=None, description="Location as on the page.")
    description: str | None = Field(
        default=None,
        description="The job description text copied from the page (responsibilities, "
        "requirements, benefits). Copy it; never summarize or add anything.",
    )


AiExtractor = Callable[[str, str], Awaitable[ExtractedPosting]]
Resolver = Callable[[str, int], Awaitable[list[str]]]


def url_key(url: str) -> str | None:
    """Same stable id as the dataset adapter (sha256 of the normalized URL)."""
    key = normalize_url(url)
    return sha256_hex(key) if key else None


async def _resolve(host: str, port: int) -> list[str]:
    infos = await asyncio.to_thread(socket.getaddrinfo, host, port, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


def _clean(value: Any, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    value = " ".join(html.unescape(value).split())
    return value[:limit] or None


def _date(value: Any) -> datetime | None:
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000, UTC)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _country(value: Any) -> str | None:
    if isinstance(value, dict):
        value = value.get("name") or value.get("identifier")
    if isinstance(value, str) and len(value.strip()) == 2 and value.strip().isalpha():
        return value.strip().upper()
    return None


def _maybe_escaped(text: str | None) -> str | None:
    """Some sources entity-escape their HTML (``&lt;p&gt;``)."""
    if text and "<" not in text and "&lt;" in text:
        return html.unescape(text)
    return text


_GREENHOUSE_EMBED = re.compile(
    r"greenhouse\.io/embed/job_(?:board|app)(?:/js)?\?(?:[^\"'<>\s]*?&(?:amp;)?)?for=([A-Za-z0-9_-]+)"
)


def _greenhouse_embed(url: str, body: str) -> tuple[str, str] | None:
    """(board, job id) of a careers page that embeds a Greenhouse job board, opened on one job.

    Such pages (``…/careers/?gh_jid=<id>``) load the posting with JavaScript, so their HTML has
    no job text; the job is read from Greenhouse's API instead."""
    job_id = (parse_qs(urlsplit(url).query).get("gh_jid") or [""])[0]
    match = _GREENHOUSE_EMBED.search(body)
    if not job_id.isdigit() or not match:
        return None
    return match.group(1), job_id


def _greenhouse_posting(data: dict[str, Any]) -> Posting:
    title = _clean(data.get("title"), 500)
    if not title:
        raise LinkReadError("Greenhouse returned this job without a title.")
    location = data.get("location")
    return Posting(
        title=title,
        company=_clean(data.get("company_name"), 300),
        location=_clean(location.get("name") if isinstance(location, dict) else None, 500),
        country=None,
        description=_maybe_escaped(data.get("content")),
        posted_at=_date(data.get("first_published") or data.get("updated_at")),
        method="ats_api",
        confirmed_open=True,
    )


_BOARD_AFFIXES = ("careers", "career", "jobs", "job", "join", "workat", "lifeat", "hiring")


def _greenhouse_boards(url: str) -> list[str]:
    """Likely Greenhouse board names for a careers site: ``www.pinterestcareers.com`` ->
    ``pinterestcareers``, ``pinterest``."""
    labels = (urlsplit(url).hostname or "").lower().split(".")
    names = [
        label for label in labels[-3:-1] if label not in ("www", "co", "com", "careers", "jobs")
    ]
    out: list[str] = []
    for name in reversed(names):
        variants = [name, name.replace("-", "")]
        for affix in _BOARD_AFFIXES:
            for v in (name.removeprefix(affix), name.removesuffix(affix)):
                variants.append(v.strip("-"))
        for v in variants:
            if len(v) >= 2 and re.fullmatch(r"[a-z0-9-]+", v) and v not in out:
                out.append(v)
    return out[:4]


def _oracle_job(segments: list[str]) -> tuple[str, str] | None:
    """(site, job id) of an Oracle Recruiting Cloud job page: ``…/sites/<site>/job/<id>`` or
    ``…/sites/<site>/requisitions/preview/<id>``."""
    try:
        site = segments[segments.index("sites") + 1]
    except (ValueError, IndexError):
        return None
    job_id = segments[-1]
    if not re.fullmatch(r"[A-Za-z0-9_]+", site) or not job_id.isdigit():
        return None
    if "job" in segments or "preview" in segments:
        return site, job_id
    return None


def _bamboohr_job(url: str) -> tuple[str, str] | None:
    """(host, job id) of a BambooHR careers page: ``<company>.bamboohr.com/careers/<id>``."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    match = re.fullmatch(r"/careers/(\d+)/?", parts.path)
    if not host.endswith(".bamboohr.com") or not match:
        return None
    return host, match.group(1)


_OG_SITE_NAME = re.compile(
    r"<meta[^>]+property=[\"']og:site_name[\"'][^>]+content=[\"']([^\"']+)", re.I
)


def _og_site_name(page: str) -> str | None:
    match = _OG_SITE_NAME.search(page)
    return html.unescape(match.group(1)) if match else None


_UKG_DETAIL = "US.Opportunity.CandidateOpportunityDetail("


def _ukg_posting(page: str) -> Posting | None:
    """The job a UKG (UltiPro) opportunity page carries as JSON, or None for other pages."""
    start = page.find(_UKG_DETAIL)
    if start < 0:
        return None
    try:
        job, _ = json.JSONDecoder(strict=False).raw_decode(page, start + len(_UKG_DETAIL))
    except ValueError:
        return None
    if not isinstance(job, dict):
        return None
    if job.get("OpportunityIsClosed"):
        raise JobClosed("This job is closed: it no longer accepts applications.")
    title = _clean(job.get("Title"), 500)
    if not title:
        return None
    places: list[str] = []
    for loc in job.get("Locations") or []:
        if not isinstance(loc, dict):
            continue
        address = loc.get("Address") if isinstance(loc.get("Address"), dict) else {}
        state = address.get("State") if isinstance(address.get("State"), dict) else {}
        country = address.get("Country") if isinstance(address.get("Country"), dict) else {}
        parts = [
            v
            for v in (
                address.get("City"),
                state.get("Code") or state.get("Name"),
                country.get("Name"),
            )
            if isinstance(v, str) and v.strip()
        ]
        place = ", ".join(parts) or loc.get("LocalizedDescription")
        if isinstance(place, str) and place and place not in places:
            places.append(place)
    return Posting(
        title=title,
        company=None,
        location=_clean("; ".join(places), 500),
        country=None,
        description=_maybe_escaped(job.get("Description")),
        posted_at=_date(job.get("PostedDate")),
        method="structured_data",
        confirmed_open=True,
    )


class LinkReader:
    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        ai: AiExtractor | None = None,
        resolve: Resolver = _resolve,
    ) -> None:
        self.client = client
        self.ai = ai
        self.resolve = resolve

    async def read(self, url: str) -> Posting:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        segments = [s for s in parts.path.split("/") if s]
        if host.endswith("greenhouse.io") and host.startswith(("boards.", "job-boards.")):
            board, job_id = None, None
            if len(segments) >= 3 and segments[1] == "jobs" and segments[2].isdigit():
                board, job_id = segments[0], segments[2]
            else:  # embed form: /embed/job_app?for=<board>&token=<id>
                q = parse_qs(parts.query)
                board = (q.get("for") or [None])[0]
                job_id = (q.get("token") or [None])[0]
            if board and job_id and job_id.isdigit():
                return await self._greenhouse(board, job_id)
        if host.endswith(".oraclecloud.com") and "CandidateExperience" in segments:
            oracle = _oracle_job(segments)
            if oracle:
                return await self._oracle(host, *oracle)
        if host == "jobs.smartrecruiters.com" and len(segments) >= 2:
            match = re.match(r"(\d+)", segments[1])
            if match:
                return await self._smartrecruiters(segments[0], match.group(1))
        return await self._page(url)

    # -- fetching ---------------------------------------------------------------------------

    async def _check(self, url: str) -> None:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise LinkReadError("Only http and https links can be read.")
        if parts.port not in (None, 80, 443):
            raise LinkReadError("This link uses an unusual port and can't be read.")
        try:
            ip_literal = ipaddress.ip_address(parts.hostname)
            addresses = [str(ip_literal)]
        except ValueError:
            try:
                addresses = await self.resolve(
                    parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)
                )
            except OSError:
                raise LinkReadError("This website couldn't be found. Check the link.") from None
        if not addresses or not all(ipaddress.ip_address(a).is_global for a in addresses):
            raise LinkReadError("This link points to a private network address.")

    async def _get(self, url: str, *, accept: str) -> tuple[int, str, str]:
        """GET with checked redirects and a size cap. Returns (status, final url, body)."""
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            await self._check(current)
            try:
                async with self.client.stream(
                    "GET",
                    current,
                    headers={"user-agent": USER_AGENT, "accept": accept},
                    follow_redirects=False,
                    timeout=TIMEOUT,
                ) as res:
                    if res.status_code in (301, 302, 303, 307, 308) and "location" in res.headers:
                        current = urljoin(current, res.headers["location"])
                        continue
                    body = bytearray()
                    async for chunk in res.aiter_bytes():
                        body += chunk
                        if len(body) > MAX_BYTES:
                            raise LinkReadError("This page is too large to read.")
                    return res.status_code, current, body.decode(res.encoding or "utf-8", "replace")
            except httpx.TimeoutException:
                raise LinkReadError("The website took too long to respond. Try again.") from None
            except httpx.HTTPError:
                raise LinkReadError("Couldn't connect to this website. Try again.") from None
        raise LinkReadError("This link redirects too many times.")

    async def _json(self, url: str) -> dict[str, Any] | None:
        status, _, body = await self._get(url, accept="application/json")
        if status in (404, 410):
            return None
        if status != 200:
            raise LinkReadError(f"The job board's API answered with an error ({status}).")
        try:
            data = json.loads(body)
        except ValueError:
            raise LinkReadError("The job board's API returned something unexpected.") from None
        if not isinstance(data, dict):
            raise LinkReadError("The job board's API returned something unexpected.")
        return data

    # -- job board APIs ---------------------------------------------------------------------

    async def _greenhouse(self, board: str, job_id: str) -> Posting:
        data = await self._json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}")
        if data is None:
            raise JobClosed("This job is no longer posted on Greenhouse.")
        return _greenhouse_posting(data)

    async def _greenhouse_guess(self, url: str) -> Posting | None:
        """The Greenhouse job behind a careers-site link with ``gh_jid``, found by guessing the
        board from the site's name, for when the page itself can't be read (e.g. a bot check).
        Greenhouse job ids are unique across boards, so a wrong guess finds nothing rather than
        another job."""
        job_id = (parse_qs(urlsplit(url).query).get("gh_jid") or [""])[0]
        if not job_id.isdigit():
            return None
        for board in _greenhouse_boards(url):
            try:
                data = await self._json(
                    f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}"
                )
            except LinkReadError:
                continue
            if data is not None:
                return _greenhouse_posting(data)
        return None

    async def _smartrecruiters(self, company: str, job_id: str) -> Posting:
        data = await self._json(
            f"https://api.smartrecruiters.com/v1/companies/{company}/postings/{job_id}"
        )
        if data is None or data.get("active") is False:
            raise JobClosed("This job is no longer posted on SmartRecruiters.")
        title = _clean(data.get("name"), 500)
        if not title:
            raise LinkReadError("SmartRecruiters returned this job without a title.")
        loc = data.get("location") if isinstance(data.get("location"), dict) else {}
        sections = ((data.get("jobAd") or {}).get("sections")) or {}
        parts = []
        for key in ("companyDescription", "jobDescription", "qualifications",
                    "additionalInformation"):  # fmt: skip
            section = sections.get(key) or {}
            if section.get("text"):
                heading = html.escape(section.get("title") or "")
                parts.append(f"<h3>{heading}</h3>{section['text']}" if heading else section["text"])
        company_info = data.get("company") if isinstance(data.get("company"), dict) else {}
        location = loc.get("fullLocation") or ", ".join(
            p for p in (loc.get("city"), loc.get("region")) if isinstance(p, str) and p
        )
        if loc.get("remote") and location and "remote" not in location.lower():
            location = f"{location} (Remote)"
        return Posting(
            title=title,
            company=_clean(company_info.get("name"), 300),
            location=_clean(location, 500),
            country=_country(loc.get("country")),
            description="".join(parts) or None,
            posted_at=_date(data.get("releasedDate")),
            method="ats_api",
            confirmed_open=True,
        )

    async def _oracle(self, host: str, site: str, job_id: str) -> Posting:
        data = await self._json(
            f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails"
            f'?expand=all&onlyData=true&finder=ById;Id="{job_id}",siteNumber={site}'
        )
        items = (data or {}).get("items")
        job = items[0] if isinstance(items, list) and items and isinstance(items[0], dict) else None
        if job is None:
            raise JobClosed("This job is no longer posted.")
        ends = _date(job.get("ExternalPostedEndDate"))
        if ends is not None and ends < datetime.now(UTC):
            raise JobClosed("This job's posting has ended.")
        title = _clean(job.get("Title"), 500)
        if not title:
            raise LinkReadError("The job site returned this job without a title.")
        parts = [
            f"<h3>{heading}</h3>{text}" if heading else text
            for heading, key in (
                ("", "ExternalDescriptionStr"),
                ("Responsibilities", "ExternalResponsibilitiesStr"),
                ("Qualifications", "ExternalQualificationsStr"),
                ("About the company", "CorporateDescriptionStr"),
            )
            if isinstance(text := job.get(key), str) and text.strip()
        ]
        location = _clean(job.get("PrimaryLocation"), 450)
        workplace = _clean(job.get("WorkplaceType"), 40)  # Hybrid | Remote | On-site
        if location and workplace and workplace.lower() not in location.lower():
            location = f"{location} ({workplace})"
        return Posting(
            title=title,
            company=None,
            location=location or workplace,
            country=_country(job.get("PrimaryLocationCountry")),
            description="".join(parts) or None,
            posted_at=_date(job.get("ExternalPostedStartDate")),
            method="ats_api",
            confirmed_open=True,
        )

    async def _bamboohr(self, host: str, job_id: str, *, company: str | None) -> Posting:
        data = await self._json(f"https://{host}/careers/{job_id}/detail")
        job = ((data or {}).get("result") or {}).get("jobOpening")
        if not isinstance(job, dict):
            raise JobClosed("This job is no longer posted on BambooHR.")
        if str(job.get("jobOpeningStatus") or "Open").lower() != "open":
            raise JobClosed("This job is no longer open on BambooHR.")
        title = _clean(job.get("jobOpeningName"), 500)
        if not title:
            raise LinkReadError("BambooHR returned this job without a title.")
        place = [job.get("location"), job.get("atsLocation")]
        location = next(
            (
                ", ".join(parts)
                for loc in place
                if isinstance(loc, dict)
                and (
                    parts := [
                        v
                        for k in ("city", "state", "province", "country", "addressCountry")
                        if isinstance(v := loc.get(k), str) and v.strip()
                    ]
                )
            ),
            None,
        )
        return Posting(
            title=title,
            company=_clean(company, 300),
            location=_clean(location, 500),
            country=None,
            description=_maybe_escaped(job.get("description")),
            posted_at=_date(job.get("datePosted")),
            method="ats_api",
            confirmed_open=True,
        )

    # -- any other page ---------------------------------------------------------------------

    async def _page(self, url: str) -> Posting:
        status, final_url, body = await self._get(
            url, accept="text/html,application/xhtml+xml;q=0.9,*/*;q=0.5"
        )
        if status in (404, 410):
            raise JobClosed("This page no longer exists, so the job is probably closed.")
        if status >= 400:
            guessed = await self._greenhouse_guess(url)
            if guessed is not None:
                return guessed
        if status in (401, 403, 429, 999):
            raise LinkReadError(
                "This website doesn't let ApplyWise read its pages (it may need you to sign "
                "in). Enter the job details yourself."
            )
        if status >= 400:
            raise LinkReadError(f"The website answered with an error ({status}).")
        embedded = _greenhouse_embed(final_url, body) or _greenhouse_embed(url, body)
        if embedded is not None:
            return await self._greenhouse(*embedded)
        bamboo = _bamboohr_job(final_url)
        if bamboo is not None:
            return await self._bamboohr(*bamboo, company=_og_site_name(body))
        ukg = _ukg_posting(body)
        if ukg is not None:
            return ukg
        posting = structured_posting(body) or await self._greenhouse_guess(url)
        if posting is not None:
            return posting
        if self.ai is None:
            raise LinkReadError(
                "This page has no structured job details, and AI reading isn't set up. "
                "Enter the job details yourself."
            )
        text = to_plain_text(body)[:MAX_PAGE_TEXT]
        if len(text) < 200:
            raise LinkReadError(
                "This page shows almost no text (it may need a browser or a sign-in). Enter "
                "the job details yourself."
            )
        found = await self.ai(final_url, text)
        if found.closed:
            raise JobClosed("The page says this job is no longer accepting applications.")
        title = _clean(found.title, 500)
        if not found.is_job_posting or not title:
            raise LinkReadError("Couldn't find a job posting on this page.")
        return Posting(
            title=title,
            company=_clean(found.company, 300),
            location=_clean(found.location, 500),
            country=None,
            description=found.description,
            posted_at=None,
            method="ai",
        )


# -- schema.org JobPosting ------------------------------------------------------------------

_LD_JSON = re.compile(
    r"<script[^>]*type\s*=\s*[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", re.I | re.S
)


def _job_postings(node: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if isinstance(node, list):
        for item in node:
            out += _job_postings(item)
    elif isinstance(node, dict):
        types = node.get("@type")
        types = types if isinstance(types, list) else [types]
        if "JobPosting" in types:
            out.append(node)
        if "@graph" in node:
            out += _job_postings(node["@graph"])
    return out


def _ld_location(posting: dict[str, Any]) -> tuple[str | None, str | None]:
    places = posting.get("jobLocation")
    places = places if isinstance(places, list) else [places] if places else []
    names: list[str] = []
    country = None
    for place in places:
        if not isinstance(place, dict):
            continue
        address = place.get("address")
        if isinstance(address, str):
            names.append(address)
            continue
        if not isinstance(address, dict):
            continue
        raw_country = address.get("addressCountry")
        country = country or _country(raw_country)
        country_name = raw_country.get("name") if isinstance(raw_country, dict) else raw_country
        parts = [
            p.strip()
            for p in (address.get("addressLocality"), address.get("addressRegion"), country_name)
            if isinstance(p, str) and p.strip()
        ]
        if parts:
            names.append(", ".join(dict.fromkeys(parts)))
    location = "; ".join(dict.fromkeys(names)) or None
    remote = str(posting.get("jobLocationType") or "").upper() == "TELECOMMUTE"
    if remote:
        location = f"Remote ({location})" if location else "Remote"
    return location, country


def structured_posting(page: str) -> Posting | None:
    """The page's first JobPosting (JSON-LD), or None. Raises JobClosed if it has expired."""
    for block in _LD_JSON.findall(page):
        try:
            data = json.loads(block.strip(), strict=False)
        except ValueError:
            continue
        for posting in _job_postings(data):
            title = _clean(posting.get("title") or posting.get("name"), 500)
            if not title:
                continue
            valid_through = _date(posting.get("validThrough"))
            if valid_through and valid_through < datetime.now(UTC):
                raise JobClosed("The posting says it stopped taking applications.")
            org = posting.get("hiringOrganization")
            company = org.get("name") if isinstance(org, dict) else org
            location, country = _ld_location(posting)
            description = posting.get("description")
            return Posting(
                title=title,
                company=_clean(company, 300),
                location=_clean(location, 500),
                country=country,
                description=_maybe_escaped(description if isinstance(description, str) else None),
                posted_at=_date(posting.get("datePosted")),
                method="structured_data",
            )
    return None
