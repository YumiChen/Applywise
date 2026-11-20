"""Which listings are worth importing/scoring for a user ("demand").

The dataset adds ~400k listings a day, so the shared catalog keeps only rows that at least one
user's preferences could match: a desired title's role words all appear in the job title (with
common synonyms), or one of the user's required skills is in the title. When a user marks
location as must-have (and won't relocate), the row must also be in their countries/cities, or be
remote and not clearly limited to other countries (see remote_eligibility). This is a cheap
pre-filter; the scoring engine does the real evaluation.
"""

import re
from dataclasses import dataclass

from app.models.job import WorkMode
from app.schemas.job_preference import Criterion, JobCriteria
from app.services.geo import job_in_countries
from app.services.job_text import contains_term, normalize, title_terms
from app.services.remote_eligibility import remote_eligibility

_REMOTE = re.compile(r"\bremote\b", re.I)


@dataclass(frozen=True)
class UserDemand:
    title_sets: tuple[frozenset[str], ...]
    skill_terms: tuple[str, ...]
    countries: tuple[str, ...]
    cities: tuple[str, ...]
    location_required: bool
    remote_ok: bool

    @classmethod
    def from_criteria(cls, criteria: JobCriteria) -> "UserDemand":
        sets = tuple(frozenset(s) for s in (title_terms(t) for t in criteria.desired_titles) if s)
        location_required = criteria.is_mandatory(Criterion.LOCATION) and not (
            criteria.willing_to_relocate
        )
        return cls(
            title_sets=sets,
            skill_terms=tuple(s for s in criteria.required_skills if len(s) >= 2),
            countries=tuple(criteria.countries),
            cities=tuple(normalize(c) for c in criteria.cities),
            location_required=location_required,
            remote_ok=not criteria.work_modes or WorkMode.REMOTE in criteria.work_modes,
        )

    def matches(
        self,
        title: str,
        location: str | None,
        country: str | None,
        description: str | None = None,
        *,
        loose_remote: bool = False,
    ) -> bool:
        """``loose_remote`` keeps every remote listing without reading its description, for a
        cheap first pass that never drops a listing the full check would keep."""
        terms = title_terms(title)
        title_ok = any(s <= terms for s in self.title_sets)
        if not title_ok and self.skill_terms:
            norm_title = normalize(title)
            title_ok = any(contains_term(norm_title, s) for s in self.skill_terms)
        if not title_ok:
            return False
        if not self.location_required:
            return True
        if self.remote_ok and (_REMOTE.search(title) or _REMOTE.search(location or "")):
            if not self.countries or loose_remote:
                return True
            # Remote still needs to be open to someone in the user's countries. Unknown = keep
            # (the scorer flags it); clearly elsewhere = drop.
            allowed = remote_eligibility(title, location, country, description).allows_any(
                self.countries
            )
            return allowed is not False
        if job_in_countries(country, location, list(self.countries)):
            return True
        loc = normalize(location or "")
        return any(contains_term(loc, city) for city in self.cities)


@dataclass(frozen=True)
class Demand:
    users: tuple[UserDemand, ...]

    def matches(
        self,
        title: str,
        location: str | None,
        country: str | None,
        description: str | None = None,
    ) -> bool:
        return any(u.matches(title, location, country, description) for u in self.users)

    def __bool__(self) -> bool:
        return bool(self.users)
