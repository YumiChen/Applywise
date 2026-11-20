from datetime import UTC, datetime, time

import pytest

from app.services.discovery_schedule import next_run_after
from app.services.job_features import annualize, education_level_of, extract_features
from app.services.job_sources.huggingface import normalize_url, record_from_row
from app.services.job_text import excerpt, title_terms, to_plain_text
from app.services.matching import years_of_experience


def test_html_description_becomes_plain_text_without_markup() -> None:
    raw = (
        "<p>Hello&nbsp;<b>world</b></p><script>alert(1)</script>"
        "<ul><li>One</li><li>Two</li></ul>‎End"
    )
    text = to_plain_text(raw)
    assert text is not None
    assert "<" not in text and "alert" not in text
    assert "Hello world" in text and "• One" in text and "• Two" in text
    assert "‎" not in text


def test_excerpt_is_a_faithful_prefix() -> None:
    text = "Word " * 200
    ex = excerpt(text, 100)
    assert ex is not None and ex.endswith("…") and len(ex) <= 101
    assert text.replace("  ", " ").startswith(ex[:-1].strip())
    assert excerpt("Short text.") == "Short text."
    assert excerpt(None) is None


@pytest.mark.parametrize(
    ("desc", "expected"),
    [
        ("Salary: $120,000 - $150,000 per year", (120000, 150000, "USD", "year")),
        ("Pay: £25 - £30 per hour", (25, 30, "GBP", "hour")),
        ("€55k–€70k annual base", (55000, 70000, "EUR", "year")),
        ("We raised $20 million last year", (None, None, None, None)),
        ("Only 5 days a week", (None, None, None, None)),
    ],
)
def test_salary_extraction(desc: str, expected: tuple) -> None:  # type: ignore[type-arg]
    f = extract_features("Engineer", None, desc)
    assert (f.salary_min, f.salary_max, f.currency, f.salary_period) == expected


def test_work_mode_employment_seniority_years_education() -> None:
    f = extract_features(
        "Senior Data Engineer (Remote)",
        "Anywhere",
        "Full-time position. 5+ years of professional experience. Bachelor's degree required.",
    )
    assert f.work_mode == "remote"
    assert f.employment_type == "full_time"
    assert f.seniority == "senior"
    assert f.min_years_experience == 5
    assert f.education_level == "bachelor"

    g = extract_features("Store Assistant", "Berlin", "Teilzeit. Hybrid working available.")
    assert g.work_mode == "hybrid" and g.employment_type == "part_time" and g.seniority is None
    # Not stated -> None, never guessed.
    h = extract_features("Engineer", None, "We build things.")
    assert (h.work_mode, h.employment_type, h.min_years_experience, h.salary_min) == (
        None,
        None,
        None,
        None,
    )
    assert extract_features("Staff Pharmacist", None, "").seniority is None
    assert extract_features("Staff Software Engineer", None, "").seniority == "lead"


def test_annualize_and_education_levels() -> None:
    assert annualize(50, "hour") == 104000
    assert annualize(5000, "month") == 60000
    assert annualize(90000, "year") == 90000
    assert education_level_of("BSc Computer Science") == "bachelor"
    assert education_level_of("MSc Data Science") == "master"
    assert education_level_of("PhD Physics") == "phd"


def test_title_terms_fold_synonyms_and_levels() -> None:
    assert title_terms("Sr. Back-end Developer") == {"backend", "engineer"}
    assert title_terms("Senior Software Engineer, Backend") >= {"backend", "engineer"}
    assert title_terms("Full Stack Developer (m/w/d)") == {"full-stack", "engineer"}


def test_years_of_experience_merges_overlaps() -> None:
    from datetime import date

    exp = [
        {"start_date": "Jan 2020", "end_date": "Dec 2021"},
        {"start_date": "Jun 2021", "end_date": "Jun 2022"},  # overlaps
        {"start_date": "2015", "end_date": "2016"},
        {"start_date": "garbage", "end_date": "Present"},  # ignored
    ]
    assert years_of_experience(exp, today=date(2026, 1, 1)) == 4.5  # 30 months + 24 months
    assert years_of_experience([]) is None


def test_hf_record_mapping_and_stable_id() -> None:
    r = record_from_row(
        {
            "url": "HTTPS://Jobs.Example.com/apply/123/#top",
            "title": "  Backend   Engineer ",
            "company": "Unknown",
            "location": "Berlin",
            "country": "de",
            "posted_at": datetime(2026, 11, 18, 10, 0),
            "description": "x",
        },
        build="b",
        chunk="jobs_0.parquet",
    )
    assert r is not None
    assert r.title == "Backend Engineer" and r.company is None and r.country == "DE"
    assert r.posted_at is not None and r.posted_at.tzinfo is not None
    same = record_from_row(
        {"url": "https://jobs.example.com/apply/123", "title": "x"}, build="b", chunk="c"
    )
    assert same is not None and same.source_job_id == r.source_job_id
    # Unusable rows are skipped, never given an invented link.
    assert (
        record_from_row({"url": "javascript:alert(1)", "title": "x"}, build="b", chunk="c") is None
    )
    assert record_from_row({"url": None, "title": "x"}, build="b", chunk="c") is None
    assert record_from_row({"url": "https://a.b/c", "title": ""}, build="b", chunk="c") is None
    assert normalize_url("ftp://x/y") is None


def test_next_run_after_respects_timezone_and_dst() -> None:
    now = datetime(2026, 3, 7, 12, 0, tzinfo=UTC)  # 07:00 in New York (EST)
    nxt = next_run_after(now, 24, time(8, 0), "America/New_York")
    assert nxt == datetime(2026, 3, 7, 13, 0, tzinfo=UTC)  # 08:00 EST
    # Across the DST change (Mar 8), still 08:00 local -> 12:00 UTC (EDT).
    after = next_run_after(nxt, 24, time(8, 0), "America/New_York")
    assert after == datetime(2026, 3, 8, 12, 0, tzinfo=UTC)
    six = next_run_after(datetime(2026, 5, 1, 9, 0, tzinfo=UTC), 6, time(8, 0), "UTC")
    assert six == datetime(2026, 5, 1, 14, 0, tzinfo=UTC)


def test_country_resolution_prefers_location_text() -> None:
    from app.services.geo import job_in_countries, resolve_country

    assert resolve_country("US", "Mumbai") == "IN"  # dataset column is sometimes wrong
    assert resolve_country("US", "Lowell, MA") == "US"  # MA = Massachusetts, not Morocco
    assert resolve_country("US", "San Jose, CA") == "US"
    assert resolve_country(None, "Waterloo, ON") == "CA"
    assert resolve_country("ES", "Tres Cantos") == "ES"
    assert resolve_country("DE", "Some Village") == "DE"  # unknown place -> column
    assert resolve_country(None, None) is None
    assert not job_in_countries("US", "Bogotá", ["US", "CA"])
    assert job_in_countries(None, "Remote - Canada", ["CA"])


def test_bare_dollar_follows_country_and_state_names_resolve() -> None:
    from app.services.geo import resolve_country

    desc = "Salary: $100,000 - $120,000 per year"
    assert extract_features("Engineer", "Toronto", desc, "CA").currency == "CAD"
    assert extract_features("Engineer", "Austin", desc, "US").currency == "USD"
    assert extract_features("Engineer", None, desc).currency == "USD"
    assert extract_features("Engineer", None, "CA$90,000 per year", "US").currency == "CAD"
    assert resolve_country(None, "Ashburn, Virginia") == "US"
    assert resolve_country(None, "Kitchener, Ontario") == "CA"
