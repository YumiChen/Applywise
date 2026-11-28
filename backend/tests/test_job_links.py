"""Adding jobs by pasting their links: reading, placing, visibility and safety."""

import json
import uuid
from collections.abc import Callable

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import select, update

from app.config import get_settings
from app.database import get_sessionmaker
from app.models import Job, JobLink, JobPreference
from app.schemas.job_preference import JobCriteria
from app.services import job_link_service
from app.services.job_demand import Demand, UserDemand
from app.services.job_link_reader import (
    ExtractedPosting,
    JobClosed,
    LinkReader,
    LinkReadError,
)
from tests.conftest import LinkQueue, Outbox, login
from tests.job_helpers import J, criteria, import_rows, match, row, setup_user

L = f"{J}/links"
Handler = Callable[[httpx.Request], httpx.Response]

JSON_LD_PAGE = """<html><head><title>Careers</title>
<script type="application/ld+json">{"@context":"https://schema.org","@graph":[
 {"@type":"Organization","name":"Ignore"},
 {"@type":"JobPosting","title":"Staff Platform Engineer","datePosted":"2026-11-15",
  "description":"&lt;p&gt;Build our platform in Python and Kubernetes.&lt;/p&gt;",
  "hiringOrganization":{"@type":"Organization","name":"Globex"},
  "jobLocation":{"@type":"Place","address":{"addressLocality":"Toronto",
   "addressRegion":"ON","addressCountry":"CA"}}}]}</script>
</head><body>Apply now</body></html>"""

GREENHOUSE = {
    "id": 123,
    "title": "Backend Engineer",
    "company_name": "Initrode",
    "location": {"name": "Toronto, Canada"},
    "content": "&lt;p&gt;Python, FastAPI, PostgreSQL. 5+ years.&lt;/p&gt;",
    "first_published": "2026-11-10T04:49:33-05:00",
}


async def public(host: str, port: int) -> list[str]:  # noqa: ARG001
    return ["93.184.216.34"]


def reader(handler: Handler, *, ai=None, resolve=public) -> LinkReader:  # type: ignore[no-untyped-def]
    return LinkReader(
        httpx.AsyncClient(transport=httpx.MockTransport(handler)), ai=ai, resolve=resolve
    )


# -- reader -----------------------------------------------------------------------------------


async def test_reads_greenhouse_through_its_api() -> None:
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        return httpx.Response(200, json=GREENHOUSE)

    p = await reader(handler).read("https://job-boards.greenhouse.io/initrode/jobs/123?src=x")
    assert seen == ["https://boards-api.greenhouse.io/v1/boards/initrode/jobs/123"]
    assert (p.title, p.company, p.location, p.method) == (
        "Backend Engineer", "Initrode", "Toronto, Canada", "ats_api",
    )  # fmt: skip
    assert p.description and p.description.startswith("<p>")
    assert p.confirmed_open


async def test_reads_a_careers_page_that_embeds_greenhouse() -> None:
    """Company sites embedding a Greenhouse board load the job with JavaScript (?gh_jid=)."""
    page = (
        '<html><body><div id="grnhse_app"></div><script '
        'src="https://boards.greenhouse.io/embed/job_board/js?for=initrode"></script></body></html>'
    )
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        if req.url.host == "boards-api.greenhouse.io":
            return httpx.Response(200, json=GREENHOUSE)
        return httpx.Response(200, text=page)

    url = "https://www.initrode.example/careers/?gh_jid=123&gh_src=abc"
    p = await reader(handler).read(url)
    assert seen == [url, "https://boards-api.greenhouse.io/v1/boards/initrode/jobs/123"]
    assert (p.title, p.method) == ("Backend Engineer", "ats_api")

    # Without a job id, the embed is just the company's job list: read the page as usual.
    with pytest.raises(LinkReadError):
        await reader(handler).read("https://www.initrode.example/careers/")


async def test_guesses_the_greenhouse_board_when_the_careers_page_is_blocked() -> None:
    """A bot check hides the page (and its embed), but ?gh_jid= still names the Greenhouse job;
    the board is guessed from the site's name (www.initrodecareers.com -> initrode)."""
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        if req.url.host != "boards-api.greenhouse.io":
            return httpx.Response(403, text="<title>Just a moment...</title>")
        if req.url.path == "/v1/boards/initrode/jobs/123":
            return httpx.Response(200, json=GREENHOUSE)
        return httpx.Response(404)

    url = "https://www.initrodecareers.com/jobs/123/backend-engineer/?gh_jid=123"
    p = await reader(handler).read(url)
    assert seen == [
        url,
        "https://boards-api.greenhouse.io/v1/boards/initrodecareers/jobs/123",
        "https://boards-api.greenhouse.io/v1/boards/initrode/jobs/123",
    ]
    assert (p.title, p.company, p.method) == ("Backend Engineer", "Initrode", "ats_api")

    # No board matches: the page's own error stands.
    with pytest.raises(LinkReadError, match="doesn't let ApplyWise read"):
        await reader(handler).read("https://www.globex.example/jobs/9/?gh_jid=9")


async def test_reads_oracle_recruiting_cloud_through_its_api() -> None:
    """Oracle's candidate site is a JavaScript app; its public API has the job."""
    job = {
        "Id": "22675",
        "Title": "React JS Developer",
        "ExternalDescriptionStr": "<p>Build React apps.</p>",
        "ExternalQualificationsStr": "",
        "CorporateDescriptionStr": "<div>We secure networks.</div>",
        "PrimaryLocation": "Burnaby, BC, Canada",
        "PrimaryLocationCountry": "CA",
        "WorkplaceType": "Hybrid",
        "ExternalPostedStartDate": "2026-10-28T23:32:04+00:00",
        "ExternalPostedEndDate": None,
    }
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.url)
        return httpx.Response(200, json={"items": [job] if "22675" in str(req.url) else []})

    host = "https://edel.fa.us2.oraclecloud.com"
    p = await reader(handler).read(
        f"{host}/hcmUI/CandidateExperience/en/sites/CX_2001/job/22675?utm_medium=jobshare"
    )
    assert seen[0].path == "/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails"
    assert seen[0].params["finder"] == 'ById;Id="22675",siteNumber=CX_2001'
    assert (p.title, p.company, p.location, p.country, p.method) == (
        "React JS Developer", None, "Burnaby, BC, Canada (Hybrid)", "CA", "ats_api",
    )  # fmt: skip
    assert p.description == (
        "<p>Build React apps.</p><h3>About the company</h3><div>We secure networks.</div>"
    )
    assert p.confirmed_open and p.posted_at is not None

    with pytest.raises(JobClosed):  # no longer posted
        await reader(handler).read(f"{host}/hcmUI/CandidateExperience/en/sites/CX_2001/job/1")
    job["ExternalPostedEndDate"] = "2026-01-01T00:00:00+00:00"
    with pytest.raises(JobClosed):  # posting ended
        await reader(handler).read(f"{host}/hcmUI/CandidateExperience/en/sites/CX_2001/job/22675")


async def test_reads_bamboohr_through_its_job_detail() -> None:
    page = (
        '<html><head><meta property="og:site_name" content="Initrode &amp; Co" /></head>'
        '<body><div id="js-careers-root"></div></body></html>'
    )
    detail = {
        "result": {
            "jobOpening": {
                "jobOpeningName": "Full-Stack Developer (hybrid)",
                "jobOpeningStatus": "Open",
                "location": {"city": None, "state": None},
                "atsLocation": {"country": "Canada", "state": "Ontario", "city": "Toronto"},
                "description": "<p>React and Python.</p>",
                "datePosted": "2026-11-24",
            }
        }
    }

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/careers/86/detail":
            return httpx.Response(200, json=detail)
        if req.url.path == "/careers/86":
            return httpx.Response(200, text=page)
        return httpx.Response(404)

    url = "https://initrode.bamboohr.com/careers/86?source=LinkedIn"
    p = await reader(handler).read(url)
    assert (p.title, p.company, p.location, p.description, p.method) == (
        "Full-Stack Developer (hybrid)", "Initrode & Co", "Toronto, Ontario, Canada",
        "<p>React and Python.</p>", "ats_api",
    )  # fmt: skip
    assert p.confirmed_open and p.posted_at is not None

    detail["result"]["jobOpening"]["jobOpeningStatus"] = "Filled"
    with pytest.raises(JobClosed):
        await reader(handler).read(url)


async def test_reads_the_job_a_ukg_page_carries() -> None:
    job = {
        "Id": "c75f40a2",
        "Title": "Senior Software Developer - Remote/Hybrid (Canada)",
        "Description": "<p>Build things.</p>",
        "PostedDate": "2026-11-06T13:52:13.178Z",
        "OpportunityIsClosed": False,
        "Locations": [
            {"LocalizedDescription": "Toronto Ontario", "Address": {
                "City": "Toronto", "State": {"Name": "Ontario", "Code": "ON"},
                "Country": {"Name": "Canada", "Code": "CAN"}}},
            {"LocalizedDescription": "Remote", "Address": None},
        ],
    }  # fmt: skip

    def page() -> str:
        return (
            "<html><body><script>var opportunity = new US.Opportunity.CandidateOpportunityDetail("
            f"{json.dumps(job)});</script></body></html>"
        )

    url = (
        "https://recruiting.ultipro.ca/ACME5000/JobBoard/1cffe7b2/OpportunityDetail"
        "?opportunityId=c75f40a2&source=LinkedIn"
    )
    p = await reader(lambda _r: httpx.Response(200, text=page())).read(url)
    assert (p.title, p.company, p.location, p.description) == (
        "Senior Software Developer - Remote/Hybrid (Canada)", None,
        "Toronto, ON, Canada; Remote", "<p>Build things.</p>",
    )  # fmt: skip
    assert p.confirmed_open and p.posted_at is not None

    job["OpportunityIsClosed"] = True
    with pytest.raises(JobClosed):
        await reader(lambda _r: httpx.Response(200, text=page())).read(url)


async def test_smartrecruiters_gone_or_inactive_is_closed() -> None:
    with pytest.raises(JobClosed):
        await reader(lambda _r: httpx.Response(404)).read(
            "https://jobs.smartrecruiters.com/Acme/744000158320111-engineer"
        )
    with pytest.raises(JobClosed):
        await reader(lambda _r: httpx.Response(200, json={"name": "X", "active": False})).read(
            "https://jobs.smartrecruiters.com/Acme/744000158320111-engineer"
        )


async def test_reads_schema_org_job_posting() -> None:
    p = await reader(lambda _r: httpx.Response(200, text=JSON_LD_PAGE)).read(
        "https://careers.globex.example/jobs/42"
    )
    assert (p.title, p.company, p.location, p.country) == (
        "Staff Platform Engineer", "Globex", "Toronto, ON, CA", "CA",
    )  # fmt: skip
    assert p.method == "structured_data" and p.posted_at is not None
    assert p.description == "<p>Build our platform in Python and Kubernetes.</p>"


async def test_expired_posting_and_missing_page_are_closed() -> None:
    expired = JSON_LD_PAGE.replace('"datePosted"', '"validThrough":"2020-01-01","datePosted"')
    with pytest.raises(JobClosed):
        await reader(lambda _r: httpx.Response(200, text=expired)).read("https://a.example/j")
    with pytest.raises(JobClosed):
        await reader(lambda _r: httpx.Response(404)).read("https://a.example/j")


async def test_blocked_pages_and_no_structured_data_without_ai_fail() -> None:
    with pytest.raises(LinkReadError, match="sign in"):
        await reader(lambda _r: httpx.Response(999)).read("https://www.linkedin.com/jobs/view/1")
    with pytest.raises(LinkReadError, match="AI reading isn't set up"):
        await reader(lambda _r: httpx.Response(200, text="<p>hello</p>")).read(
            "https://a.example/j"
        )


async def test_ai_reads_pages_without_structured_data() -> None:
    calls = []

    async def ai(url: str, text: str) -> ExtractedPosting:
        calls.append((url, text))
        return ExtractedPosting(
            is_job_posting=True, title="Data Engineer", company="Hooli", description="Build ETL."
        )

    page = "<html><body><h1>Data Engineer</h1>" + "<p>Some words about the role.</p>" * 20
    p = await reader(lambda _r: httpx.Response(200, text=page), ai=ai).read("https://h.example/j")
    assert (p.title, p.company, p.method) == ("Data Engineer", "Hooli", "ai")
    assert calls and "<" not in calls[0][1]  # plain text only

    async def closed(url: str, text: str) -> ExtractedPosting:  # noqa: ARG001
        return ExtractedPosting(is_job_posting=True, closed=True, title="x")

    with pytest.raises(JobClosed):
        await reader(lambda _r: httpx.Response(200, text=page), ai=closed).read(
            "https://h.example/j"
        )


async def test_private_addresses_are_never_fetched() -> None:
    fetched = []

    def handler(req: httpx.Request) -> httpx.Response:
        fetched.append(str(req.url))
        if req.url.host == "public.example":
            return httpx.Response(302, headers={"location": "http://169.254.169.254/latest"})
        return httpx.Response(200, text=JSON_LD_PAGE)

    async def resolve(host: str, port: int) -> list[str]:  # noqa: ARG001
        return {"internal.example": ["10.0.0.5"]}.get(host, ["93.184.216.34"])

    r = reader(handler, resolve=resolve)
    for url in (
        "http://127.0.0.1/admin",
        "http://internal.example/jobs/1",
        "http://[::1]/x",
        "https://public.example/jobs/1",  # redirects to the metadata service
    ):
        with pytest.raises(LinkReadError, match="private network"):
            await r.read(url)
    with pytest.raises(LinkReadError, match="port"):
        await r.read("http://public.example:8080/jobs/1")
    with pytest.raises(LinkReadError, match="http"):
        await r.read("file:///etc/passwd")
    assert fetched == ["https://public.example/jobs/1"]


# -- adding links -----------------------------------------------------------------------------


@pytest.fixture
def pages(monkeypatch: pytest.MonkeyPatch) -> dict[str, httpx.Response]:
    """URL -> response served to the link reader (anything else: 404)."""
    served: dict[str, httpx.Response] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        res = served.get(str(req.url))
        return httpx.Response(res.status_code, content=res.content) if res else httpx.Response(404)

    def factory(_client, _db, _settings, _uid):  # type: ignore[no-untyped-def]
        return reader(handler)

    monkeypatch.setattr(job_link_service, "reader_factory", factory)
    return served


async def read_all(queue: LinkQueue) -> list[str]:
    out = []
    while queue.ids:
        link_id = queue.ids.pop(0)
        async with get_sessionmaker()() as db, httpx.AsyncClient() as client:
            out.append(
                await job_link_service.run_read_link(
                    db, get_settings(), uuid.UUID(link_id), client=client
                )
            )
    return out


async def jobs_in(client: AsyncClient, view: str) -> list[dict]:  # type: ignore[type-arg]
    r = await client.get(J, params={"view": view})
    assert r.status_code == 200, r.text
    return r.json()["items"]


async def test_pasted_link_goes_to_review_whatever_its_score(
    client: AsyncClient, outbox: Outbox, link_queue: LinkQueue, pages: dict
) -> None:
    h = await login(client, outbox, "links@example.com")
    await setup_user(client, h, threshold=100)  # nothing in the catalog would ever show
    pages["https://careers.globex.example/jobs/42"] = httpx.Response(200, text=JSON_LD_PAGE)

    r = await client.post(
        L, json={"urls": ["https://careers.globex.example/jobs/42", " "]}, headers=h
    )
    assert r.status_code == 422  # a blank line isn't a link
    r = await client.post(
        L,
        json={
            "urls": [
                "https://careers.globex.example/jobs/42",
                "https://CAREERS.globex.example/jobs/42/",
            ]
        },  # fmt: skip
        headers=h,
    )
    assert r.status_code == 202, r.text
    assert [x["status"] for x in r.json()] == ["reading"]  # same link once
    assert await read_all(link_queue) == ["added"]

    items = await jobs_in(client, "to_review")
    assert [i["title"] for i in items] == ["Staff Platform Engineer"]
    assert items[0]["from_link"] is True and items[0]["match"]["overall_score"] < 100
    assert items[0]["source"] == "Read from a pasted link"
    links = (await client.get(L)).json()
    assert links[0]["status"] == "added" and links[0]["method"] == "structured_data"
    assert links[0]["job_title"] == "Staff Platform Engineer"

    # The job page and selecting it work like any other job.
    job_id = items[0]["id"]
    assert (await client.get(f"{J}/{job_id}")).status_code == 200


async def test_shortlist_mode_and_existing_catalog_job(
    client: AsyncClient, outbox: Outbox, link_queue: LinkQueue, pages: dict
) -> None:
    h = await login(client, outbox, "short@example.com")
    uid = await setup_user(client, h)
    d = Demand((UserDemand.from_criteria(JobCriteria.model_validate(criteria())),))
    await import_rows([row(url="https://jobs.example.com/known")], d)

    r = await client.post(
        L,
        json={"urls": ["https://jobs.example.com/known#apply",
                       "https://job-boards.greenhouse.io/initrode/jobs/123"],
              "mode": "shortlist"},
        headers=h,
    )  # fmt: skip
    assert r.status_code == 202, r.text
    pages["https://boards-api.greenhouse.io/v1/boards/initrode/jobs/123"] = httpx.Response(
        200, content=json.dumps(GREENHOUSE).encode()
    )
    assert await read_all(link_queue) == ["added", "added"]
    shortlisted = await jobs_in(client, "shortlisted")
    assert sorted(i["title"] for i in shortlisted) == [
        "Backend Engineer",
        "Senior Backend Engineer",
    ]
    assert all(i["from_link"] for i in shortlisted)
    assert await jobs_in(client, "to_review") == []
    methods = {x["url"]: x["method"] for x in (await client.get(L)).json()}
    assert methods["https://jobs.example.com/known#apply"] == "catalog"  # no new job
    async with get_sessionmaker()() as db:
        assert (await db.execute(select(Job).where(Job.source == "link"))).scalars().all()
        gh = (await db.execute(select(Job).where(Job.title == "Backend Engineer"))).scalar_one()
        assert gh.availability_status == "open"  # the job board said so

        # A new matching cycle (preferences changed) keeps them.
        await db.execute(
            update(JobPreference)
            .where(JobPreference.user_id == uuid.UUID(uid))
            .values(match_cycle=JobPreference.match_cycle + 1)
        )
        await db.commit()
    assert await jobs_in(client, "shortlisted") == []  # not scored in the new cycle yet
    await match(uid, full=True)
    assert len(await jobs_in(client, "shortlisted")) == 2


async def test_unreadable_link_can_be_completed_by_hand(
    client: AsyncClient, outbox: Outbox, link_queue: LinkQueue, pages: dict
) -> None:
    h = await login(client, outbox, "manual@example.com")
    await setup_user(client, h)
    url = "https://www.linkedin.com/jobs/view/987"
    pages[url] = httpx.Response(999)
    link = (await client.post(L, json={"urls": [url]}, headers=h)).json()[0]
    assert await read_all(link_queue) == ["failed"]
    failed = (await client.get(L)).json()[0]
    assert failed["status"] == "failed" and "Enter the job details" in failed["error"]

    r = await client.post(
        f"{L}/{link['id']}/details",
        json={"title": "Platform Engineer", "company": "Umbrella", "description": "short"},
        headers=h,
    )
    assert r.status_code == 422
    r = await client.post(
        f"{L}/{link['id']}/details",
        json={
            "title": "Platform Engineer",
            "company": "Umbrella",
            "location": "Toronto, Canada",
            "description": "Python and Kubernetes platform work. " * 5,
        },
        headers=h,
    )
    assert r.status_code == 200, r.text
    assert await read_all(link_queue) == ["added"]
    items = await jobs_in(client, "to_review")
    assert [(i["title"], i["source"]) for i in items] == [("Platform Engineer", "Entered by you")]

    # Another user pasting the same link never gets this user's typed details.
    other = await login(client, outbox, "other@example.com")
    await setup_user(client, other)
    await client.post(L, json={"urls": [url]}, headers=other)
    assert await read_all(link_queue) == ["failed"]
    assert await jobs_in(client, "to_review") == []


async def test_closed_links_and_preconditions(
    client: AsyncClient, outbox: Outbox, link_queue: LinkQueue, pages: dict
) -> None:
    h = await login(client, outbox, "closed@example.com")
    r = await client.post(L, json={"urls": ["https://a.example/j"]}, headers=h)
    assert r.status_code == 409 and r.json()["code"] == "not_configured"
    await setup_user(client, h)
    r = await client.post(L, json={"urls": ["not a link"]}, headers=h)
    assert r.status_code == 422 and r.json()["code"] == "invalid_url"
    r = await client.post(
        L, json={"urls": [f"https://a.example/{i}" for i in range(21)]}, headers=h
    )
    assert r.status_code == 422 and r.json()["code"] == "too_many"

    await client.post(L, json={"urls": ["https://gone.example/job"]}, headers=h)  # 404 page
    assert await read_all(link_queue) == ["closed"]
    link = (await client.get(L)).json()[0]
    assert link["status"] == "closed" and link["job_id"] is None
    assert (await client.delete(f"{L}/{link['id']}", headers=h)).status_code == 204
    assert (await client.get(L)).json() == []
    async with get_sessionmaker()() as db:
        assert (await db.execute(select(JobLink))).scalars().all() == []


async def test_job_entered_with_its_application_link_is_never_fetched(
    client: AsyncClient, outbox: Outbox, link_queue: LinkQueue, pages: dict
) -> None:
    h = await login(client, outbox, "typed@example.com")
    await setup_user(client, h)
    url = "https://apply.workable.example/j/ABC123"
    pages[url] = httpx.Response(200, text=JSON_LD_PAGE)  # would be read if it were fetched
    body = {
        "url": url,
        "mode": "shortlist",
        "title": "Platform Engineer",
        "company": "Umbrella",
        "location": "Toronto, Canada",
        "description": "Python and Kubernetes platform work. " * 5,
    }
    assert (
        await client.post(f"{L}/manual", json={**body, "url": "not a link"}, headers=h)
    ).status_code == 422
    assert (
        await client.post(f"{L}/manual", json={**body, "description": "short"}, headers=h)
    ).status_code == 422
    r = await client.post(f"{L}/manual", json=body, headers=h)
    assert r.status_code == 202, r.text
    assert r.json()["status"] == "reading" and r.json()["method"] == "manual"
    assert await read_all(link_queue) == ["added"]

    shortlisted = await jobs_in(client, "shortlisted")
    assert [(i["title"], i["source"], i["from_link"]) for i in shortlisted] == [
        ("Platform Engineer", "Entered by you", True)
    ]
    links = (await client.get(L)).json()
    assert len(links) == 1
    assert links[0]["status"] == "added" and links[0]["method"] == "manual"
    assert links[0]["url"] == url and links[0]["job_title"] == "Platform Engineer"
    detail = (await client.get(f"{J}/{shortlisted[0]['id']}")).json()
    assert detail["job_url"] == url  # where the AI fills in the application

    # Entering it again updates the same link and job instead of adding another.
    r = await client.post(
        f"{L}/manual", json={**body, "title": "Senior Platform Engineer"}, headers=h
    )
    assert r.status_code == 202, r.text
    assert await read_all(link_queue) == ["added"]
    assert len((await client.get(L)).json()) == 1
    assert [i["title"] for i in await jobs_in(client, "shortlisted")] == [
        "Senior Platform Engineer"
    ]
