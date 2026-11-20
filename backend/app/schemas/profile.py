from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ContactInformation(BaseModel):
    email: str | None = Field(default=None, max_length=320)
    phone: str | None = Field(default=None, max_length=50)
    address_line1: str | None = Field(default=None, max_length=200)
    address_line2: str | None = Field(default=None, max_length=200)
    city: str | None = Field(default=None, max_length=100)
    region: str | None = Field(default=None, max_length=100)
    postal_code: str | None = Field(default=None, max_length=20)
    country: str | None = Field(default=None, max_length=100)
    links: list[str] = Field(default_factory=list, max_length=10)

    @field_validator("links")
    @classmethod
    def _links(cls, v: list[str]) -> list[str]:
        out = [s.strip() for s in v if s and s.strip()]
        for link in out:
            if len(link) > 500 or not link.lower().startswith(("http://", "https://")):
                raise ValueError("Links must be http(s) URLs up to 500 characters")
        return out


class ProfileIn(BaseModel):
    legal_name: str | None = Field(default=None, max_length=200)
    preferred_name: str | None = Field(default=None, max_length=200)
    pronouns: str | None = Field(default=None, max_length=64)
    contact_information: ContactInformation = Field(default_factory=ContactInformation)
    career_summary: str | None = Field(default=None, max_length=5000)


class ProfileOut(ProfileIn):
    model_config = ConfigDict(from_attributes=True)

    updated_at: datetime | None = None
