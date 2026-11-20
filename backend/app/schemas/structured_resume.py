"""Structured resume content.

Used both as the LLM's structured-output schema and as the shape users edit. Field descriptions
are part of the extraction prompt contract: copy facts as written, never infer or invent.
"""

from pydantic import BaseModel, Field

_AS_WRITTEN = "Exactly as written in the resume. null if not present."
_DATE = "As written in the resume (e.g. '2021-03', 'Mar 2021', '2019'). null if not present."


class ContactInfo(BaseModel):
    email: str | None = Field(default=None, description=_AS_WRITTEN)
    phone: str | None = Field(default=None, description=_AS_WRITTEN)
    location: str | None = Field(default=None, description="City/region/country as written.")
    links: list[str] = Field(
        default_factory=list,
        description=(
            "Web addresses (URLs) as written, e.g. 'https://linkedin.com/in/…'. Never a link's "
            "display text such as 'LinkedIn' — use the address from the 'Links' section instead."
        ),
    )


class Experience(BaseModel):
    employer: str | None = Field(default=None, description=_AS_WRITTEN)
    title: str | None = Field(default=None, description="Job title. " + _AS_WRITTEN)
    location: str | None = Field(default=None, description=_AS_WRITTEN)
    start_date: str | None = Field(default=None, description=_DATE)
    end_date: str | None = Field(default=None, description=_DATE + " null if current.")
    is_current: bool = Field(default=False, description="True only if the resume says current.")
    summary: str | None = Field(default=None, description="Role summary sentence(s), if any.")
    responsibilities: list[str] = Field(
        default_factory=list, description="Responsibility bullets, wording preserved."
    )
    achievements: list[str] = Field(
        default_factory=list,
        description="Achievement bullets (results, metrics) exactly as stated. Never add numbers.",
    )
    technologies: list[str] = Field(
        default_factory=list, description="Tools/technologies explicitly named for this role."
    )


class Education(BaseModel):
    institution: str | None = Field(default=None, description=_AS_WRITTEN)
    degree: str | None = Field(default=None, description=_AS_WRITTEN)
    field_of_study: str | None = Field(default=None, description=_AS_WRITTEN)
    start_date: str | None = Field(default=None, description=_DATE)
    end_date: str | None = Field(default=None, description=_DATE)
    grade: str | None = Field(default=None, description="GPA/classification if stated.")
    details: list[str] = Field(default_factory=list, description="Honours, coursework, etc.")


class Certification(BaseModel):
    name: str | None = Field(default=None, description=_AS_WRITTEN)
    issuer: str | None = Field(default=None, description=_AS_WRITTEN)
    date_obtained: str | None = Field(default=None, description=_DATE)
    expiry_date: str | None = Field(default=None, description=_DATE)
    credential_id: str | None = Field(default=None, description=_AS_WRITTEN)


class Language(BaseModel):
    language: str | None = Field(default=None, description=_AS_WRITTEN)
    proficiency: str | None = Field(default=None, description="Proficiency only if stated.")


class Project(BaseModel):
    name: str | None = Field(default=None, description=_AS_WRITTEN)
    role: str | None = Field(default=None, description=_AS_WRITTEN)
    description: str | None = Field(default=None, description="Description, wording preserved.")
    technologies: list[str] = Field(default_factory=list, description="Explicitly named only.")
    url: str | None = Field(default=None, description=_AS_WRITTEN)
    start_date: str | None = Field(default=None, description=_DATE)
    end_date: str | None = Field(default=None, description=_DATE)


class StructuredResume(BaseModel):
    """A faithful structured representation of one resume."""

    full_name: str | None = Field(default=None, description=_AS_WRITTEN)
    headline: str | None = Field(default=None, description="Headline/target title if present.")
    contact: ContactInfo = Field(default_factory=ContactInfo)
    summary: str | None = Field(default=None, description="Professional summary as written.")
    experience: list[Experience] = Field(default_factory=list)
    skills: list[str] = Field(
        default_factory=list, description="Skills explicitly listed. Do not derive new ones."
    )
    technologies: list[str] = Field(
        default_factory=list, description="Technologies/tools explicitly listed in a skills area."
    )
    education: list[Education] = Field(default_factory=list)
    certifications: list[Certification] = Field(default_factory=list)
    languages: list[Language] = Field(default_factory=list)
    projects: list[Project] = Field(default_factory=list)
