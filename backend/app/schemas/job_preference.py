"""Job preferences: criteria (what the user wants), threshold, and discovery schedule."""

from datetime import datetime, time
from enum import StrEnum
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.models.job import EmploymentType, Seniority, WorkMode

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


def _clean_list(values: list[str], limit: int) -> list[str]:
    """Trim, drop blanks and case-insensitive duplicates, keep order."""
    seen: set[str] = set()
    out: list[str] = []
    for v in values:
        v = " ".join(v.split())
        if v and v.lower() not in seen:
            seen.add(v.lower())
            out.append(v)
    return out[:limit]


class Criterion(StrEnum):
    """Preference groups the user can mark as must-have (mandatory) instead of flexible."""

    TITLES = "titles"
    SENIORITY = "seniority"
    EMPLOYMENT_TYPE = "employment_type"
    INDUSTRIES = "industries"
    LOCATION = "location"
    WORK_MODE = "work_mode"
    SALARY = "salary"
    REQUIRED_SKILLS = "required_skills"


class SalaryPreference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    minimum: int | None = Field(default=None, ge=0, le=100_000_000)
    maximum: int | None = Field(default=None, ge=0, le=100_000_000)
    currency: str = Field(default="USD", pattern=r"^[A-Z]{3}$")
    # Amounts are per year.

    @model_validator(mode="after")
    def _range(self) -> "SalaryPreference":
        if self.minimum is not None and self.maximum is not None and self.maximum < self.minimum:
            raise ValueError("Maximum salary must be at least the minimum.")
        return self


class JobCriteria(BaseModel):
    """What the user is looking for. Contains no protected characteristics by design."""

    model_config = ConfigDict(extra="forbid")

    desired_titles: list[ShortText] = Field(default_factory=list, max_length=15)
    seniority_levels: list[Seniority] = Field(default_factory=list)
    employment_types: list[EmploymentType] = Field(default_factory=list)
    industries: list[ShortText] = Field(default_factory=list, max_length=20)
    countries: list[Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")]] = Field(
        default_factory=list, max_length=30
    )
    cities: list[ShortText] = Field(default_factory=list, max_length=30)
    willing_to_relocate: bool = False
    work_modes: list[WorkMode] = Field(default_factory=list)
    salary: SalaryPreference = Field(default_factory=SalaryPreference)
    required_skills: list[ShortText] = Field(default_factory=list, max_length=40)
    preferred_skills: list[ShortText] = Field(default_factory=list, max_length=60)
    excluded_companies: list[ShortText] = Field(default_factory=list, max_length=100)
    other_requirements: Annotated[
        str, StringConstraints(strip_whitespace=True, max_length=2000)
    ] = ""
    mandatory: list[Criterion] = Field(default_factory=list)

    @field_validator("desired_titles", "industries", "cities", "excluded_companies")
    @classmethod
    def _dedupe(cls, v: list[str]) -> list[str]:
        return _clean_list(v, 100)

    @field_validator("required_skills", "preferred_skills")
    @classmethod
    def _dedupe_skills(cls, v: list[str]) -> list[str]:
        return _clean_list(v, 100)

    @field_validator("countries", "seniority_levels", "employment_types", "work_modes", "mandatory")
    @classmethod
    def _unique(cls, v: list) -> list:  # type: ignore[type-arg]
        return list(dict.fromkeys(v))

    @model_validator(mode="after")
    def _consistency(self) -> "JobCriteria":
        if not self.desired_titles:
            raise ValueError("Add at least one job title you're looking for.")
        lowered = {s.lower() for s in self.required_skills}
        self.preferred_skills = [s for s in self.preferred_skills if s.lower() not in lowered]
        # A must-have needs something to check against.
        needs = {
            Criterion.SENIORITY: self.seniority_levels,
            Criterion.EMPLOYMENT_TYPE: self.employment_types,
            Criterion.INDUSTRIES: self.industries,
            Criterion.LOCATION: self.countries or self.cities,
            Criterion.WORK_MODE: self.work_modes,
            Criterion.SALARY: self.salary.minimum is not None,
            Criterion.REQUIRED_SKILLS: self.required_skills,
        }
        for criterion in self.mandatory:
            if criterion in needs and not needs[criterion]:
                raise ValueError(f"'{criterion.value}' is marked must-have but has no values.")
        return self

    def is_mandatory(self, criterion: Criterion) -> bool:
        return criterion in self.mandatory


class Schedule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interval_hours: int = Field(default=24)
    preferred_time: time = time(8, 0)
    timezone: str = "UTC"

    @field_validator("interval_hours")
    @classmethod
    def _interval(cls, v: int) -> int:
        if v not in (3, 6, 12, 24):
            raise ValueError("Choose every 3, 6, 12 or 24 hours.")
        return v

    @field_validator("preferred_time")
    @classmethod
    def _minute_precision(cls, v: time) -> time:
        return v.replace(second=0, microsecond=0, tzinfo=None)

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Unknown timezone.") from None
        return v


class JobPreferencesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    criteria: JobCriteria
    minimum_match_score: int = Field(ge=0, le=100)
    schedule: Schedule = Field(default_factory=Schedule)
    # Required when changing criteria that were already set (resets the matching workflow).
    confirm_workflow_reset: bool = False


class MatchingStatus(StrEnum):
    NOT_CONFIGURED = "not_configured"  # no preferences yet
    NEEDS_RESUME = "needs_resume"  # no active approved resume
    IN_PROGRESS = "in_progress"  # a (re)scoring cycle is running or queued
    READY = "ready"
    FAILED = "failed"


class JobPreferencesOut(BaseModel):
    configured: bool
    criteria: JobCriteria | None
    minimum_match_score: int
    schedule: Schedule
    next_discovery_at: datetime | None
    last_discovery_at: datetime | None
    matching_status: MatchingStatus
    matching_error: str | None = None
    updated_at: datetime | None = None
