from datetime import UTC, datetime

from app.models import Job
from app.schemas.job_preference import JobCriteria
from app.services.job_features import extract_features
from app.services.job_text import to_plain_text
from app.services.matching import MANDATORY_CAP, CandidateProfile, score_job
from app.services.similarity import tfidf_similarities
from tests.factories import grounded_structured
from tests.job_helpers import criteria


def make_job(**kw) -> Job:  # type: ignore[no-untyped-def]
    title = kw.pop("title", "Senior Backend Engineer")
    location = kw.pop("location", "Toronto, Canada")
    desc = to_plain_text(
        kw.pop(
            "description",
            "We use Python, FastAPI and PostgreSQL. 5+ years of experience. Experience with "
            "Kubernetes. Full-time, hybrid. Salary: $140,000 - $160,000 per year. "
            "Bachelor's degree preferred.",
        )
    )
    f = extract_features(title, location, desc)
    values = {
        "title": title,
        "company": kw.pop("company", "Initech"),
        "location": location,
        "country": kw.pop("country", "CA"),
        "description": desc,
        "work_mode": f.work_mode,
        "employment_type": f.employment_type,
        "seniority": f.seniority,
        "min_years_experience": f.min_years_experience,
        "education_level": f.education_level,
        "salary_min": f.salary_min,
        "salary_max": f.salary_max,
        "currency": f.currency,
        "salary_period": f.salary_period,
        "posted_at": datetime.now(UTC),
    }
    values.update(kw)
    return Job(**values)


def profile(**kw) -> CandidateProfile:  # type: ignore[no-untyped-def]
    return CandidateProfile.build(grounded_structured(), JobCriteria.model_validate(criteria(**kw)))


def test_good_match_scores_high_with_strengths_and_gaps() -> None:
    r = score_job(profile(), make_job(), similarity=0.7)
    assert r.overall_score >= 80, r
    assert r.recommendation.value in ("excellent_match", "strong_match")
    joined = " ".join(r.strengths)
    assert "Python" in joined and "Backend Engineer" in joined
    # Kubernetes is mentioned by the job but not on the resume -> reported as a gap.
    assert any("Kubernetes" in g for g in r.gaps)
    assert set(r.dimension_scores) >= {"skills", "title", "salary", "location", "work_mode"}
    assert r.dimension_scores["salary"]["score"] == 100


def test_unrelated_job_scores_low() -> None:
    job = make_job(
        title="Registered Nurse",
        description="Provide patient care in the ICU. BLS and ACLS required. Night shifts.",
    )
    r = score_job(profile(), job, similarity=0.0)
    assert r.overall_score < 40
    assert r.recommendation.value == "not_recommended"


def test_unknown_dimensions_are_not_guessed() -> None:
    job = make_job(description="Backend Engineer wanted. Python.")
    r = score_job(profile(), job, similarity=0.5)
    for dim in ("salary", "work_mode", "employment_type", "experience"):
        assert r.dimension_scores[dim]["score"] is None
    assert r.dimension_scores["salary"]["detail"] == "Salary isn't stated."


def test_mandatory_violation_caps_score() -> None:
    onsite = make_job(
        description="Python FastAPI PostgreSQL. Full-time on-site role. $150,000 per year."
    )
    flexible = score_job(profile(), onsite, similarity=0.7)
    strict = score_job(profile(mandatory=["work_mode"]), onsite, similarity=0.7)
    assert flexible.overall_score > MANDATORY_CAP
    assert strict.overall_score <= MANDATORY_CAP and strict.mandatory_failed
    assert strict.recommendation.value == "not_recommended"
    assert any("On-site" in m for m in strict.mismatches)
    assert strict.dimension_scores["work_mode"]["must_have_failed"] is True


def test_salary_below_minimum_is_a_mismatch() -> None:
    low = make_job(description="Python. Full-time hybrid. Salary $80,000 - $90,000 per year.")
    r = score_job(profile(), low, similarity=0.5)
    assert r.dimension_scores["salary"]["score"] < 50
    assert any("your minimum is USD 120,000" in m for m in r.mismatches)
    other_currency = make_job(description="Python. Salary €95,000 - €110,000 per year.")
    r2 = score_job(profile(), other_currency, similarity=0.5)
    assert r2.dimension_scores["salary"]["score"] is None  # can't compare currencies


def test_excluded_company_is_hidden_regardless_of_score() -> None:
    r = score_job(profile(excluded_companies=["initech"]), make_job(), similarity=0.9)
    assert r.excluded and r.overall_score == 0
    assert "excluded companies" in r.mismatches[0]


def test_location_relocation_and_remote() -> None:
    abroad = make_job(location="Berlin, Germany", country="DE", description="Python. On-site.")
    stay = score_job(profile(work_modes=[]), abroad, similarity=0.5)
    move = score_job(profile(work_modes=[], willing_to_relocate=True), abroad, similarity=0.5)
    assert stay.dimension_scores["location"]["score"] == 0
    assert move.dimension_scores["location"]["score"] == 50
    # Remote with no hint of where it hires: unknown (left out of the score), flagged to check.
    remote = make_job(
        title="Backend Engineer (Remote)",
        location="Remote",
        country=None,
        description="Python. Fully remote.",
    )
    r = score_job(profile(), remote, similarity=0.5)
    assert r.dimension_scores["location"]["score"] is None
    assert any("which countries" in m for m in r.mismatches)


def _remote(**kw):  # type: ignore[no-untyped-def]
    kw.setdefault("title", "Backend Engineer")
    kw.setdefault("location", "Remote")
    kw.setdefault("country", None)
    kw.setdefault("description", "Python. This is a fully remote role.")
    return make_job(**kw)


def test_remote_jobs_score_by_where_they_hire() -> None:
    """User wants Canada (default criteria). Remote isn't automatically 'anywhere'."""
    loc = lambda job, **kw: score_job(profile(**kw), job, similarity=0.5)  # noqa: E731
    # Hires in the user's country.
    ok = loc(_remote(location="Remote - Canada"))
    assert ok.dimension_scores["location"]["score"] == 100
    assert any("Remote role open to people in Canada" in s for s in ok.strengths)
    # Open worldwide.
    assert loc(_remote(location="Remote, Worldwide")).dimension_scores["location"]["score"] == 100
    assert (
        loc(_remote(description="Python. Join us from anywhere in the world.")).dimension_scores[
            "location"
        ]["score"]
        == 100
    )
    # US-only remote: a location mismatch for a Canada-only user.
    us = loc(_remote(location="Remote - United States"))
    assert us.dimension_scores["location"]["score"] == 0
    assert any("only for people in the United States" in m for m in us.mismatches)
    # The description's explicit restriction beats a vague location.
    desc = loc(_remote(description="Python. Candidates must be located in the United States."))
    assert desc.dimension_scores["location"]["score"] == 0
    # Regions expand to their countries.
    eu = loc(_remote(location="Remote (EU)"))
    assert eu.dimension_scores["location"]["score"] == 0
    assert (
        loc(_remote(location="Remote - North America")).dimension_scores["location"]["score"] == 100
    )
    # Only the listing's country to go on.
    base = loc(_remote(country="US"))
    assert base.dimension_scores["location"]["score"] == 0
    assert any("based in the United States" in m for m in base.mismatches)
    # Must-have location: an ineligible remote role fails it.
    must = loc(_remote(location="Remote - United States"), mandatory=["location"])
    assert must.recommendation.value == "not_recommended" and must.overall_score <= 39
    # Willing to relocate: partial, like an on-site job abroad.
    move = loc(_remote(location="Remote - United States"), willing_to_relocate=True)
    assert move.dimension_scores["location"]["score"] == 50


def test_remote_eligibility_parsing() -> None:
    from app.services.remote_eligibility import remote_eligibility as e

    assert e("Engineer", "Remote", None, "You must be authorized to work in the UK.").countries == {
        "GB"
    }
    assert e("Engineer", "Remote", None, "Remote within Canada or the US.").countries == {
        "CA",
        "US",
    }
    assert e("Engineer", "Remote", None, "Work from anywhere in Canada.").countries == {"CA"}
    # "Global"/"Java" in a title aren't hiring statements; company HQ sentences are ignored.
    g = e("Global Payments Java Engineer", "Remote", None, "We are a global company. Remote.")
    assert not g.known
    assert e("Engineer (Remote, Global)", None, None, None).worldwide
    assert not e("Engineer", "Remote", None, "Our customers are worldwide.").worldwide
    assert not e("Engineer", "Remote", None, "Perks: work from anywhere.").worldwide
    # "Anywhere in <country>" in a title or location is a restriction, not worldwide hiring.
    pk = e(
        "Senior Frontend Engineer (Remote, Anywhere in Pakistan, USD Salary)", "Lahore", "PK", None
    )
    assert not pk.worldwide and pk.countries == {"PK"} and pk.allows_any(["CA"]) is False
    assert e("Engineer (Remote within Canada)", None, None, None).countries == {"CA"}
    assert e("Frontend Developer (Remote Worldwide)", "New York", "US", None).worldwide


def test_score_only_depends_on_resume_and_criteria() -> None:
    """No protected characteristics: the engine has no input for them at all."""
    import inspect

    from app.services import matching

    params = set(inspect.signature(matching.score_job).parameters)
    assert params == {"p", "job", "similarity"}
    build = set(inspect.signature(CandidateProfile.build).parameters)
    assert build == {"resume_content", "criteria"}
    assert "self_identification" not in JobCriteria.model_fields
    assert not {"gender", "ethnicity", "race", "disability", "veteran", "age"} & set(
        JobCriteria.model_fields
    )


def test_tfidf_similarity_ranks_relevant_text_higher() -> None:
    prof = "Backend engineer Python FastAPI PostgreSQL microservices"
    sims = tfidf_similarities(
        prof,
        [
            "Backend engineer building Python FastAPI services on PostgreSQL",
            "Pastry chef for a busy bakery, croissants and bread",
        ],
    )
    assert sims[0] > sims[1] and 0 <= sims[1] <= sims[0] <= 1


def test_must_have_location_prefilter_drops_ineligible_remote() -> None:
    from app.services.job_demand import UserDemand

    d = UserDemand.from_criteria(JobCriteria.model_validate(criteria(mandatory=["location"])))
    assert d.matches("Backend Engineer (Remote)", "Remote - Canada", None)
    assert d.matches("Backend Engineer (Remote)", "Remote", None)  # unknown: scorer decides
    assert not d.matches("Backend Engineer (Remote)", "Remote - United States", None)
    assert not d.matches(
        "Backend Engineer", "Remote", None, "<p>You must be based in the United States.</p>"
    )


def test_combine_respects_caps_and_unknowns() -> None:
    from app.services.matching import MANDATORY_CAP, combine

    dims = {
        "skills": (80, 0.25),
        "title": (100, 0.15),
        "ai_fit": (40, 0.40),
        "salary": (None, 0.06),
    }
    assert combine(dims, mandatory_failed=False, excluded=False) == round(
        (80 * 0.25 + 100 * 0.15 + 40 * 0.40) / 0.8
    )
    assert combine(dims, mandatory_failed=True, excluded=False) <= MANDATORY_CAP
    assert combine(dims, mandatory_failed=False, excluded=True) == 0
