"""Deterministic job scoring.

Each dimension returns a 0–100 score, or None when the listing (or the user) doesn't give enough
information — unknown dimensions are left out of the weighted average rather than guessed, and
the overall score leans towards neutral when little is known. Must-have ("mandatory")
preferences that a listing clearly violates cap the overall score below "weak". Excluded
companies are never shown.

An optional LLM "decision model" (``LLM_MODEL_MATCH_SCORING``, see match_scoring.py) later adds
an ``ai_fit`` dimension for the top matches, judged from the full job description; the overall
score is then recomputed with :func:`combine` so must-have caps and exclusions still apply.

Inputs are the user's *approved active resume* and *job criteria* only. Application answers,
self-identification and any other protected characteristics are never inputs here.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.models import Job
from app.models.job import Recommendation, WorkMode
from app.schemas.job_preference import Criterion, JobCriteria
from app.services.geo import job_in_countries
from app.services.job_features import (
    EDUCATION_ORDER,
    SENIORITY_ORDER,
    annualize,
    education_level_of,
)
from app.services.job_text import contains_term, normalize, title_terms
from app.services.remote_eligibility import country_label, remote_eligibility
from app.services.resume_validation import render_resume_text
from app.services.skills_lexicon import SKILLS

# Bump when scoring changes: existing matches are then re-scored in place by the scheduler.
SCORING_VERSION = "deterministic@v4"

WEIGHTS: dict[str, float] = {
    "skills": 0.25,
    "title": 0.15,
    "semantic": 0.15,
    "experience": 0.08,
    "seniority": 0.07,
    "location": 0.08,
    "work_mode": 0.08,
    "salary": 0.06,
    "employment_type": 0.04,
    "education": 0.02,
    "industry": 0.02,
    # Only present once the decision model has scored the match (match_scoring.py).
    "ai_fit": 0.40,
}
DIMENSION_LABELS = {
    "skills": "Skills",
    "title": "Job title",
    "semantic": "Overall relevance",
    "experience": "Experience",
    "seniority": "Seniority",
    "location": "Location",
    "work_mode": "Work mode",
    "salary": "Salary",
    "employment_type": "Employment type",
    "education": "Education",
    "industry": "Industry",
    "ai_fit": "Fit with job description (AI)",
}
MANDATORY_CAP = 39
# Below this share of known weight, the score is pulled towards 50.
_CONFIDENT_SHARE = 0.6

RECOMMENDATION_LABELS = {
    Recommendation.EXCELLENT: "Excellent match",
    Recommendation.STRONG: "Strong match",
    Recommendation.POTENTIAL: "Potential match",
    Recommendation.WEAK: "Weak match",
    Recommendation.NOT_RECOMMENDED: "Not recommended",
}


def recommendation_for(score: int, mandatory_failed: bool) -> Recommendation:
    if mandatory_failed or score < 40:
        return Recommendation.NOT_RECOMMENDED
    if score >= 85:
        return Recommendation.EXCELLENT
    if score >= 70:
        return Recommendation.STRONG
    if score >= 55:
        return Recommendation.POTENTIAL
    return Recommendation.WEAK


# --- candidate profile ----------------------------------------------------------------------
_MONTHS = {m: i for i, m in enumerate(
    "jan feb mar apr may jun jul aug sep oct nov dec".split(), start=1
)}  # fmt: skip
_PRESENT = re.compile(r"present|current|now|today|ongoing|heute|actuel", re.I)


def _parse_month(value: str | None, *, is_end: bool, today: date) -> int | None:
    """Months since year 0 for 'Mar 2021', '2021-03', '03/2021', '2021' or 'Present'."""
    if not value:
        return None
    if _PRESENT.search(value):
        return today.year * 12 + today.month
    year_m = re.search(r"(19|20)\d{2}", value)
    if not year_m:
        return None
    year = int(year_m.group(0))
    month = None
    low = value.lower()
    for name, num in _MONTHS.items():
        if name in low:
            month = num
            break
    if month is None:
        num_m = re.search(
            r"\b(0?[1-9]|1[0-2])\s*[/.-]\s*(19|20)\d{2}|(19|20)\d{2}\s*[/.-]\s*(0?[1-9]|1[0-2])\b",
            value,
        )
        if num_m:
            month = int(num_m.group(1) or num_m.group(4))
    if month is None:
        month = 12 if is_end else 1
    return year * 12 + month


def years_of_experience(
    experience: list[dict[str, Any]], today: date | None = None
) -> float | None:
    """Total months across positions, overlaps merged, in years. None if no dates parse."""
    today = today or date.today()
    spans: list[tuple[int, int]] = []
    for e in experience:
        start = _parse_month(e.get("start_date"), is_end=False, today=today)
        end_raw = "present" if e.get("is_current") else e.get("end_date")
        end = _parse_month(end_raw, is_end=True, today=today)
        if start is None or end is None or end < start:
            continue
        spans.append((start, end))
    if not spans:
        return None
    spans.sort()
    total, cur_s, cur_e = 0, *spans[0]
    for s, e in spans[1:]:
        if s <= cur_e:
            cur_e = max(cur_e, e)
        else:
            total += cur_e - cur_s + 1
            cur_s, cur_e = s, e
    total += cur_e - cur_s + 1
    return round(total / 12, 1)


@dataclass
class CandidateProfile:
    criteria: JobCriteria
    skills: dict[str, str]  # normalized -> display (resume + required + preferred)
    resume_skills: set[str]  # normalized, from the resume only
    titles_held: list[str]
    years: float | None
    education_level: str | None
    profile_text: str

    @classmethod
    def build(cls, resume_content: dict[str, Any], criteria: JobCriteria) -> "CandidateProfile":
        content = resume_content or {}
        resume_list: list[str] = list(content.get("skills") or []) + list(
            content.get("technologies") or []
        )
        for e in content.get("experience") or []:
            resume_list += list(e.get("technologies") or [])
        for p in content.get("projects") or []:
            resume_list += list(p.get("technologies") or [])
        skills: dict[str, str] = {}
        for s in resume_list + criteria.required_skills + criteria.preferred_skills:
            key = normalize(s).strip()
            if key and key not in skills:
                skills[key] = s.strip()
        levels = [
            education_level_of(" ".join(filter(None, [ed.get("degree"), ed.get("field_of_study")])))
            for ed in content.get("education") or []
        ]
        levels = [lvl for lvl in levels if lvl]
        text_parts = [
            render_resume_text(content),
            " ".join(criteria.desired_titles),
            " ".join(criteria.required_skills + criteria.preferred_skills),
            " ".join(criteria.industries),
            criteria.other_requirements,
        ]
        return cls(
            criteria=criteria,
            skills=skills,
            resume_skills={normalize(s).strip() for s in resume_list if s.strip()},
            titles_held=[e.get("title") for e in content.get("experience") or [] if e.get("title")],
            years=years_of_experience(content.get("experience") or []),
            education_level=max(levels, key=EDUCATION_ORDER.index) if levels else None,
            profile_text="\n".join(p for p in text_parts if p),
        )


# --- dimension results ----------------------------------------------------------------------
@dataclass
class Dim:
    score: int | None
    detail: str
    strength: str | None = None
    gap: str | None = None
    mismatch: str | None = None
    mandatory_failed: bool = False


@dataclass
class MatchResult:
    overall_score: int
    dimension_scores: dict[str, dict[str, Any]]
    strengths: list[str]
    gaps: list[str]
    mismatches: list[str]
    recommendation: Recommendation
    explanation: str
    excluded: bool = False
    mandatory_failed: bool = False
    scoring_version: str = SCORING_VERSION


def _list(items: list[str], n: int = 5) -> str:
    shown = items[:n]
    more = len(items) - len(shown)
    return ", ".join(shown) + (f" and {more} more" if more > 0 else "")


@dataclass
class JobView:
    """The parts of a Job the scorers use, plus precomputed normalized text."""

    job: Job
    text_norm: str = field(init=False)

    def __post_init__(self) -> None:
        self.text_norm = normalize(f"{self.job.title}\n{self.job.description or ''}")


_LEXICON_NORM = [(normalize(s), s) for s in SKILLS]


def score_skills(p: CandidateProfile, jv: JobView) -> Dim:
    """Overlap between skills the listing mentions and skills on the resume.

    Required/preferred skills are what the user *wants the job to involve*; they're checked
    against the listing but never count as skills the user has.
    """
    # Skills the listing mentions: anything from the user's vocabulary or the common lexicon.
    mentioned = [d for k, d in p.skills.items() if contains_term(jv.text_norm, k)]
    mentioned += [d for k, d in _LEXICON_NORM if contains_term(jv.text_norm, k)]
    job_skills = {normalize(s).strip(): s for s in mentioned}
    required = p.criteria.required_skills
    req_found = [s for s in required if contains_term(jv.text_norm, normalize(s))]
    req_missing = [s for s in required if s not in req_found]
    wanted = [s for s in p.criteria.preferred_skills if contains_term(jv.text_norm, normalize(s))]
    if not job_skills:
        return Dim(None, "The listing doesn't name specific skills.")
    have = [s for k, s in job_skills.items() if k in p.resume_skills]
    missing = [s for k, s in job_skills.items() if k not in p.resume_skills]
    coverage = len(have) / len(job_skills)
    score = 100 * coverage
    if required:
        score = 100 * (0.5 * coverage + 0.5 * len(req_found) / len(required))
    if wanted:
        score = min(100.0, score + 5 * len(wanted))
    dim = Dim(round(score), f"Mentions {len(job_skills)} skills; your resume has {len(have)}.")
    strengths = []
    if have:
        strengths.append(f"Uses skills you have: {_list(have)}")
    wanted_new = [s for s in wanted if normalize(s) not in p.resume_skills]
    if wanted_new:  # preferred skills already listed under "skills you have" aren't repeated
        strengths.append(f"Involves skills you want to use: {_list(wanted_new)}")
    dim.strength = ". ".join(strengths) or None
    if missing:
        dim.gap = f"Mentions skills not on your resume: {_list(missing)}"
    if req_missing:
        dim.mismatch = f"Doesn't mention your required skills: {_list(req_missing)}"
        if (
            p.criteria.is_mandatory(Criterion.REQUIRED_SKILLS)
            and len(req_found) < len(required) / 2
        ):
            dim.mandatory_failed = True
    return dim


def score_title(p: CandidateProfile, jv: JobView) -> Dim:
    job_terms = title_terms(jv.job.title)
    best, best_title = 0.0, None
    for desired in p.criteria.desired_titles:
        d = title_terms(desired)
        if not d:
            continue
        overlap = len(d & job_terms) / len(d)
        if overlap > best:
            best, best_title = overlap, desired
    held = 0.0
    for t in p.titles_held:
        d = title_terms(t)
        if d:
            held = max(held, len(d & job_terms) / len(d))
    score = max(best, 0.8 * held)
    dim = Dim(round(100 * score), "Compared with the titles you're targeting.")
    if best >= 0.8 and best_title:
        dim.strength = f"Title matches “{best_title}”"
    elif held >= 0.8:
        dim.strength = "Similar to a role you've held"
    if score < 0.5:
        dim.mismatch = "Title differs from the roles you're targeting"
        if p.criteria.is_mandatory(Criterion.TITLES):
            dim.mandatory_failed = True
    return dim


def score_experience(p: CandidateProfile, jv: JobView) -> Dim:
    req = jv.job.min_years_experience
    if req is None:
        return Dim(None, "Required experience isn't stated.")
    if p.years is None:
        return Dim(None, f"Asks for {req}+ years; couldn't work out your total from your resume.")
    yrs = f"about {p.years:g} year{'s' if p.years != 1 else ''}"
    if p.years >= req:
        return Dim(
            100,
            f"Asks for {req}+ years; you have {yrs}.",
            strength=f"Experience fits ({req}+ years asked; you have {yrs})",
        )
    deficit = req - p.years
    return Dim(
        max(0, round(100 - 25 * deficit)),
        f"Asks for {req}+ years; you have {yrs}.",
        gap=f"Asks for {req}+ years of experience; your resume shows {yrs}",
    )


def _years_level(years: float | None) -> str | None:
    if years is None:
        return None
    if years < 2:
        return "junior"
    if years < 5:
        return "mid"
    if years < 10:
        return "senior"
    return "lead"


def score_seniority(p: CandidateProfile, jv: JobView) -> Dim:
    level = jv.job.seniority
    if level is None:
        return Dim(None, "Seniority isn't stated in the title.")
    wanted = list(p.criteria.seniority_levels) or (
        [_years_level(p.years)] if p.years is not None else []
    )
    wanted = [w for w in wanted if w]
    if not wanted:
        return Dim(None, f"{level.title()} level; no seniority preference set.")
    idx = SENIORITY_ORDER.index(level)
    dist = min(abs(idx - SENIORITY_ORDER.index(w)) for w in wanted)
    score = {0: 100, 1: 60, 2: 25}.get(dist, 0)
    dim = Dim(score, f"{level.title()} level.")
    if dist == 0:
        dim.strength = f"{level.title()}-level role, as you prefer"
    elif dist >= 1:
        dim.mismatch = f"{level.title()}-level role; you prefer {_list([w for w in wanted])}"
    if (
        p.criteria.is_mandatory(Criterion.SENIORITY)
        and p.criteria.seniority_levels
        and level not in p.criteria.seniority_levels
    ):
        dim.mandatory_failed = True
    return dim


def score_location(p: CandidateProfile, jv: JobView) -> Dim:
    c = p.criteria
    job = jv.job
    if not c.countries and not c.cities:
        return Dim(None, "No location preference set.")
    remote_ok = not c.work_modes or WorkMode.REMOTE in c.work_modes
    if job.work_mode == WorkMode.REMOTE and remote_ok:
        return _score_remote_location(p, jv)
    if not job.location and not job.country:
        return Dim(None, "Location isn't stated.")
    loc = normalize(job.location or "")
    if any(contains_term(loc, normalize(city)) for city in c.cities):
        return Dim(100, f"In {job.location}.", strength=f"Located in {job.location}")
    if c.countries and job_in_countries(job.country, job.location, list(c.countries)):
        place = ", ".join(x for x in (job.location, job.country) if x)
        return Dim(85, f"In {place}.", strength=f"In a country you prefer ({place})")
    where = job.location or job.country or "another location"
    if c.willing_to_relocate:
        return Dim(50, f"In {where}.", mismatch=f"Based in {where}: would mean relocating")
    dim = Dim(0, f"In {where}.", mismatch=f"Based in {where}, outside your preferred locations")
    dim.mandatory_failed = c.is_mandatory(Criterion.LOCATION)
    return dim


def _score_remote_location(p: CandidateProfile, jv: JobView) -> Dim:
    """Remote still has a location: the countries the employer can hire in. Without preferred
    countries (cities only) we can't judge eligibility, so it's left out of the score."""
    c = p.criteria
    job = jv.job
    elig = remote_eligibility(job.title, job.location, job.country, job.description)
    if not c.countries:
        return Dim(None, "Remote role; no preferred countries set to check eligibility against.")
    allowed = elig.allows_any(c.countries)
    if allowed is None:
        return Dim(
            None,
            "Remote, but the listing doesn't say which countries it hires in.",
            mismatch="Remote, but doesn't say which countries it hires in: check you're eligible",
        )
    if allowed and elig.worldwide:
        return Dim(
            100, "Remote, open to candidates anywhere.", strength="Remote and open worldwide"
        )
    where = country_label(elig.countries)
    if allowed:
        yours = country_label(elig.countries & set(c.countries))
        return Dim(
            100, f"Remote, hiring in {where}.", strength=f"Remote role open to people in {yours}"
        )
    if elig.source == "listing_country":
        summary = f"Remote, but the listing is based in {where}."
        mismatch = f"Remote, but based in {where}: likely only hires people there"
    else:
        summary = f"Remote, only for people in {where}."
        mismatch = f"Remote, but only for people in {where}, outside your countries"
    if c.willing_to_relocate:
        return Dim(50, summary, mismatch=f"{mismatch} (would mean relocating)")
    dim = Dim(0, summary, mismatch=mismatch)
    dim.mandatory_failed = c.is_mandatory(Criterion.LOCATION)
    return dim


_MODE_LABEL = {"remote": "Remote", "hybrid": "Hybrid", "onsite": "On-site"}


def score_work_mode(p: CandidateProfile, jv: JobView) -> Dim:
    mode = jv.job.work_mode
    wanted = p.criteria.work_modes
    if mode is None:
        return Dim(None, "Work arrangement isn't stated.")
    if not wanted:
        return Dim(None, f"{_MODE_LABEL[mode]}; no preference set.")
    label = _MODE_LABEL[mode]
    if mode in wanted:
        return Dim(100, f"{label}.", strength=f"{label}, as you prefer")
    partial = {
        ("remote", "hybrid"): 50,
        ("hybrid", "remote"): 40,
        ("hybrid", "onsite"): 50,
        ("onsite", "hybrid"): 40,
    }
    score = max((partial.get((mode, w), 0) for w in wanted), default=0)
    dim = Dim(
        score,
        f"{label}.",
        mismatch=f"{label} role; you prefer {_list([_MODE_LABEL[w] for w in wanted])}",
    )
    dim.mandatory_failed = p.criteria.is_mandatory(Criterion.WORK_MODE)
    return dim


def _money(amount: int, currency: str) -> str:
    return f"{currency} {amount:,}"


def score_salary(p: CandidateProfile, jv: JobView) -> Dim:
    pref = p.criteria.salary
    job = jv.job
    if pref.minimum is None:
        return Dim(None, "No salary preference set.")
    if job.salary_min is None or job.currency is None:
        dim = Dim(None, "Salary isn't stated.")
        if p.criteria.is_mandatory(Criterion.SALARY):
            dim.gap = "Salary isn't stated, so your minimum can't be confirmed"
        return dim
    if job.currency != pref.currency:
        return Dim(None, f"Listed in {job.currency}; your preference is in {pref.currency}.")
    low = annualize(job.salary_min, job.salary_period) or 0
    high = annualize(job.salary_max, job.salary_period) or low
    shown = _money(low, job.currency) + (f"–{high:,}" if high != low else "")
    per = " a year" + (
        " (from an hourly rate)"
        if job.salary_period == "hour"
        else " (from a monthly rate)"
        if job.salary_period == "month"
        else ""
    )
    if low >= pref.minimum:
        return Dim(100, f"{shown}{per}.", strength=f"Pays {shown}{per}, at or above your minimum")
    if high >= pref.minimum:
        return Dim(80, f"{shown}{per}.", strength=f"Pay range ({shown}{per}) includes your minimum")
    ratio = high / pref.minimum if pref.minimum else 1
    dim = Dim(
        max(0, round(100 - (1 - ratio) * 250)),
        f"{shown}{per}.",
        mismatch=(
            f"Pays up to {_money(high, job.currency)}{per}; "
            f"your minimum is {_money(pref.minimum, pref.currency)}"
        ),
    )
    dim.mandatory_failed = p.criteria.is_mandatory(Criterion.SALARY)
    return dim


_ETYPE_LABEL = {
    "full_time": "Full-time",
    "part_time": "Part-time",
    "contract": "Contract",
    "temporary": "Temporary",
    "internship": "Internship",
}


def score_employment_type(p: CandidateProfile, jv: JobView) -> Dim:
    etype = jv.job.employment_type
    wanted = p.criteria.employment_types
    if etype is None:
        return Dim(None, "Employment type isn't stated.")
    label = _ETYPE_LABEL[etype]
    if not wanted:
        return Dim(None, f"{label}; no preference set.")
    if etype in wanted:
        return Dim(100, f"{label}.", strength=f"{label}, as you prefer")
    dim = Dim(
        0,
        f"{label}.",
        mismatch=f"{label} role; you're looking for {_list([_ETYPE_LABEL[w] for w in wanted])}",
    )
    dim.mandatory_failed = p.criteria.is_mandatory(Criterion.EMPLOYMENT_TYPE)
    return dim


_EDU_LABEL = {
    "secondary": "a high-school diploma",
    "associate": "an associate degree",
    "bachelor": "a bachelor's degree",
    "master": "a master's degree",
    "phd": "a PhD",
}


def score_education(p: CandidateProfile, jv: JobView) -> Dim:
    needed = jv.job.education_level
    if needed is None:
        return Dim(None, "No education requirement found.")
    label = _EDU_LABEL[needed]
    if p.education_level is None:
        return Dim(50, f"Mentions {label}.", gap=f"Mentions {label}; none found on your resume")
    if EDUCATION_ORDER.index(p.education_level) >= EDUCATION_ORDER.index(needed):
        return Dim(100, f"Mentions {label}; you have {_EDU_LABEL[p.education_level]}.")
    return Dim(
        30,
        f"Mentions {label}.",
        gap=f"Mentions {label}; your resume shows {_EDU_LABEL[p.education_level]}",
    )


def score_industry(p: CandidateProfile, jv: JobView) -> Dim:
    industries = p.criteria.industries
    if not industries:
        return Dim(None, "No industry preference set.")
    head = normalize(f"{jv.job.company or ''} {jv.job.title} {(jv.job.description or '')[:4000]}")
    found = [i for i in industries if contains_term(head, normalize(i))]
    if found:
        return Dim(
            100, f"Mentions {_list(found)}.", strength=f"In an industry you prefer ({_list(found)})"
        )
    dim = Dim(None, "Couldn't confirm the industry from the listing.")
    if p.criteria.is_mandatory(Criterion.INDUSTRIES):
        dim.gap = "Couldn't confirm the industry is one you require"
    return dim


def _semantic_dim(similarity: float | None) -> Dim:
    if similarity is None:
        return Dim(None, "Not computed.")
    score = round(max(0.0, min(1.0, similarity)) * 100)
    return Dim(score, "How closely the listing's wording matches your resume and goals.")


SCORERS: dict[str, Callable[[CandidateProfile, JobView], Dim]] = {
    "skills": score_skills,
    "title": score_title,
    "experience": score_experience,
    "seniority": score_seniority,
    "location": score_location,
    "work_mode": score_work_mode,
    "salary": score_salary,
    "employment_type": score_employment_type,
    "education": score_education,
    "industry": score_industry,
}


def is_excluded_company(p: CandidateProfile, job: Job) -> bool:
    if not job.company:
        return False
    company = normalize(job.company)
    return any(contains_term(company, normalize(x)) for x in p.criteria.excluded_companies)


def score_job(p: CandidateProfile, job: Job, *, similarity: float | None) -> MatchResult:
    """Score one job. ``similarity`` is a calibrated 0–1 relevance from similarity.py."""
    jv = JobView(job)
    dims = {name: fn(p, jv) for name, fn in SCORERS.items()}
    dims["semantic"] = _semantic_dim(similarity)

    mandatory_failed = any(d.mandatory_failed for d in dims.values())
    excluded = is_excluded_company(p, job)
    known_weight = sum(WEIGHTS[n] for n, d in dims.items() if d.score is not None)
    overall = combine(
        {n: (d.score, WEIGHTS[n]) for n, d in dims.items()},
        mandatory_failed=mandatory_failed,
        excluded=excluded,
    )
    order = [
        "skills",
        "title",
        "experience",
        "location",
        "work_mode",
        "salary",
        "seniority",
        "employment_type",
        "education",
        "industry",
        "semantic",
    ]
    strengths = [dims[n].strength for n in order if dims[n].strength]
    gaps = [dims[n].gap for n in order if dims[n].gap]
    mismatches = [dims[n].mismatch for n in order if dims[n].mismatch]
    if excluded:
        mismatches.insert(0, f"{job.company} is on your excluded companies list")
    recommendation = recommendation_for(overall, mandatory_failed or excluded)
    breakdown = {
        n: {
            "score": d.score,
            "weight": WEIGHTS[n],
            "label": DIMENSION_LABELS[n],
            "detail": d.detail,
            "must_have_failed": d.mandatory_failed,
        }
        for n, d in dims.items()
    }
    return MatchResult(
        overall_score=overall,
        dimension_scores=breakdown,
        strengths=strengths,
        gaps=gaps,
        mismatches=mismatches,
        recommendation=recommendation,
        explanation=summarize(overall, recommendation, strengths, gaps, mismatches, known_weight),
        excluded=excluded,
        mandatory_failed=mandatory_failed,
    )


def combine(
    scores: dict[str, tuple[int | None, float]], *, mandatory_failed: bool, excluded: bool
) -> int:
    """Overall 0–100 score from ``{dimension: (score or None, weight)}``.

    Unknown dimensions are left out; with little known the result leans towards 50. A failed
    must-have caps the score; an excluded company scores 0.
    """
    if excluded:
        return 0
    known = [(s, w) for s, w in scores.values() if s is not None]
    known_weight = sum(w for _, w in known)
    avg = sum(s * w for s, w in known) / known_weight if known_weight else 50.0
    confidence = min(1.0, known_weight / _CONFIDENT_SHARE)
    overall = round(avg * confidence + 50 * (1 - confidence))
    if mandatory_failed:
        overall = min(overall, MANDATORY_CAP)
    return max(0, min(100, overall))


def summarize(
    score: int,
    recommendation: Recommendation,
    strengths: list[str],
    gaps: list[str],
    mismatches: list[str],
    known_weight: float,
) -> str:
    parts = [f"{RECOMMENDATION_LABELS[recommendation]} ({score}/100)."]
    if strengths:
        parts.append(" ".join(s.rstrip(".") + "." for s in strengths[:2]))
    concerns = mismatches[:1] + gaps[:1]
    if concerns:
        parts.append("To consider: " + "; ".join(c[0].lower() + c[1:] for c in concerns) + ".")
    if known_weight < _CONFIDENT_SHARE:
        parts.append("The listing leaves out several details, so this score is less certain.")
    return " ".join(parts)
