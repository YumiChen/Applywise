"""Where a remote job can be done from.

"Remote" rarely means "anywhere": most remote listings hire only in one country or region (for
tax, payroll and work-authorization reasons). This works out which countries a remote listing is
open to, from the most explicit evidence available:

1. restrictions stated in the description ("must be based in Canada", "authorized to work in the
   US", "remote within the EU");
2. "worldwide" / "anywhere" in the title or location;
3. countries or regions named in the title or location ("Remote - United States");
4. explicit worldwide hiring in the description ("anywhere in the world", "from any country");
5. the listing's own country.

Otherwise it's unknown. Only country and region *names* are used for titles and description
snippets (not city names or state codes), to avoid false hits like "Java" or "Manager, PA".
"""

import re
from dataclasses import dataclass, field

from app.services.geo import COUNTRY_NAMES, countries_named_in
from app.services.job_text import contains_term, normalize

_EU = ("DE FR ES PT IT NL BE LU AT DK SE FI IE PL CZ SK HU RO BG GR HR SI EE LV LT").split()
_EUROPE = [*_EU, "GB", "CH", "NO", "IS", "RS", "UA", "TR"]
REGIONS: dict[str, tuple[str, ...]] = {
    "north america": ("US", "CA", "MX"),
    "americas": ("US", "CA", "MX", "BR", "AR", "CL", "CO", "PE", "UY", "CR"),
    "latin america": ("MX", "BR", "AR", "CL", "CO", "PE", "UY", "CR"),
    "latam": ("MX", "BR", "AR", "CL", "CO", "PE", "UY", "CR"),
    "european union": tuple(_EU),
    "eu": tuple(_EU),
    "europe": tuple(_EUROPE),
    "emea": (*_EUROPE, "IL", "AE", "SA", "QA", "EG", "ZA", "NG", "KE", "MA", "MU"),
    "apac": ("AU", "NZ", "SG", "MY", "ID", "PH", "TH", "VN", "CN", "HK", "TW", "JP", "KR", "IN"),
    "asia pacific": ("AU", "NZ", "SG", "MY", "ID", "PH", "TH", "VN", "CN", "HK", "TW", "JP", "KR"),
}

_TAGS = re.compile(r"<[^>]+>")
_CLAUSE = r"(?:the\s+)?([^.;:!?\n|()]{1,60})"
_RESTRICTIONS = [
    re.compile(
        r"\b(?:must|should|need to|needs to|required to|have to)\s+(?:be\s+)?(?:currently\s+)?"
        r"(?:located|based|residing|resident|reside|live|living|domiciled)\s+(?:in|within)\s+"
        + _CLAUSE,
        re.I,
    ),
    re.compile(
        r"\b(?:authori[sz]ed|authori[sz]ation|eligible|eligibility|legally (?:able|permitted)|"
        r"right)\s+to\s+work\s+(?:in|within|for)\s+" + _CLAUSE,
        re.I,
    ),
    re.compile(r"\bremote\s+(?:within|in|across|from|throughout)\s+" + _CLAUSE, re.I),
    re.compile(
        r"\b(?:candidates|applicants)\s+(?:located|based)\s+(?:in|within)\s+" + _CLAUSE, re.I
    ),
    re.compile(r"\banywhere\s+in\s+" + _CLAUSE, re.I),
]
# In a location field these words alone mean "anywhere"; in a title only next to "remote"
# ("Global Payments Engineer" isn't a hiring statement).
_WORLDWIDE_LOCATION = re.compile(r"\b(?:worldwide|global(?:ly)?|anywhere|international)\b", re.I)
_WORLDWIDE_TITLE = re.compile(
    r"\bremote\W{0,3}(?:worldwide|global(?:ly)?|anywhere)\b|"
    r"\b(?:worldwide|global(?:ly)?|anywhere)\W{0,3}remote\b",
    re.I,
)
_WORLDWIDE_DESC = re.compile(
    # Explicit only: "work from anywhere" is usually a perk or means "anywhere in this country".
    r"\b(?:anywhere in the world|from any country|"
    r"remote[\s,-]+(?:worldwide|globally)|(?:hire|hiring|candidates|applicants)\s+"
    r"(?:globally|worldwide|from anywhere))\b",
    re.I,
)


_BARE_US = re.compile(r"(?<![A-Za-z])US(?![A-Za-z])")


def country_names_in(text: str | None) -> set[str]:
    """Countries a piece of text names, by country or region name only."""
    if not text:
        return set()
    norm = normalize(text)
    found = {
        code
        for code, names in COUNTRY_NAMES.items()
        if any(contains_term(norm, name) for name in names)
    }
    for region, codes in REGIONS.items():
        if contains_term(norm, region):
            found.update(codes)
    # "US" only as a capitalized token ("the US", "US-based"), never the pronoun "us".
    if _BARE_US.search(text):
        found.add("US")
    return found


@dataclass
class RemoteEligibility:
    worldwide: bool = False
    countries: set[str] = field(default_factory=set)
    source: str = "unknown"  # description | title_or_location | listing_country | unknown

    @property
    def known(self) -> bool:
        return self.worldwide or bool(self.countries)

    def allows_any(self, codes: list[str] | tuple[str, ...]) -> bool | None:
        """True/False if we know, None if the listing doesn't say."""
        if self.worldwide:
            return True
        if self.countries:
            return bool(self.countries & set(codes))
        return None


def description_restrictions(description: str | None) -> set[str]:
    if not description:
        return set()
    text = _TAGS.sub(" ", description)
    found: set[str] = set()
    for pattern in _RESTRICTIONS:
        for m in pattern.finditer(text):
            found |= country_names_in(m.group(1))
    return found


def remote_eligibility(
    title: str | None,
    location: str | None,
    country: str | None,
    description: str | None,
) -> RemoteEligibility:
    from_desc = description_restrictions(description)
    named = countries_named_in(location) | country_names_in(location) | country_names_in(title)
    if from_desc:
        return RemoteEligibility(countries=from_desc | named, source="description")
    # "Remote, Anywhere in Pakistan" is a restriction, not worldwide hiring.
    restricted = description_restrictions(title) | description_restrictions(location)
    if restricted:
        return RemoteEligibility(countries=restricted | named, source="title_or_location")
    if _WORLDWIDE_LOCATION.search(location or "") or _WORLDWIDE_TITLE.search(title or ""):
        return RemoteEligibility(worldwide=True, source="title_or_location")
    if named:
        return RemoteEligibility(countries=named, source="title_or_location")
    if description and _WORLDWIDE_DESC.search(_TAGS.sub(" ", description)):
        return RemoteEligibility(worldwide=True, source="description")
    if country:
        return RemoteEligibility(countries={country}, source="listing_country")
    return RemoteEligibility()


def country_label(codes: set[str], limit: int = 3) -> str:
    names = sorted(_display_name(c) for c in codes)
    if len(names) > limit:
        return ", ".join(names[:limit]) + f" and {len(names) - limit} more"
    return " or ".join(names) if len(names) <= 2 else ", ".join(names[:-1]) + " or " + names[-1]


_DISPLAY = {
    "US": "the United States",
    "GB": "the United Kingdom",
    "AE": "the UAE",
    "NL": "the Netherlands",
}


def _display_name(code: str) -> str:
    if code in _DISPLAY:
        return _DISPLAY[code]
    names = COUNTRY_NAMES.get(code)
    return names[0].title() if names else code
