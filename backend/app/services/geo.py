"""Country names for matching free-text listing locations against preferred countries."""

from app.services.job_text import contains_term, normalize

COUNTRY_NAMES: dict[str, tuple[str, ...]] = {
    "US": ("united states", "usa", "u.s.", "united states of america"),
    "CA": ("canada",),
    "GB": (
        "united kingdom",
        "uk",
        "england",
        "scotland",
        "wales",
        "northern ireland",
        "great britain",
    ),
    "IE": ("ireland",),
    "AU": ("australia",),
    "NZ": ("new zealand",),
    "DE": ("germany", "deutschland"),
    "FR": ("france",),
    "ES": ("spain", "espana"),
    "PT": ("portugal",),
    "IT": ("italy", "italia"),
    "NL": ("netherlands", "the netherlands", "nederland", "holland"),
    "BE": ("belgium", "belgique", "belgie"),
    "LU": ("luxembourg",),
    "CH": ("switzerland", "schweiz", "suisse"),
    "AT": ("austria", "osterreich"),
    "DK": ("denmark", "danmark"),
    "SE": ("sweden", "sverige"),
    "NO": ("norway", "norge"),
    "FI": ("finland", "suomi"),
    "IS": ("iceland",),
    "PL": ("poland", "polska"),
    "CZ": ("czech republic", "czechia"),
    "SK": ("slovakia",),
    "HU": ("hungary",),
    "RO": ("romania",),
    "BG": ("bulgaria",),
    "GR": ("greece",),
    "HR": ("croatia",),
    "SI": ("slovenia",),
    "RS": ("serbia",),
    "UA": ("ukraine",),
    "EE": ("estonia",),
    "LV": ("latvia",),
    "LT": ("lithuania",),
    "TR": ("turkey", "turkiye"),
    "IL": ("israel",),
    "AE": ("united arab emirates", "uae", "dubai", "abu dhabi"),
    "SA": ("saudi arabia",),
    "QA": ("qatar",),
    "EG": ("egypt",),
    "ZA": ("south africa",),
    "NG": ("nigeria",),
    "KE": ("kenya",),
    "MA": ("morocco",),
    "IN": ("india",),
    "PK": ("pakistan",),
    "BD": ("bangladesh",),
    "LK": ("sri lanka",),
    "SG": ("singapore",),
    "MY": ("malaysia",),
    "ID": ("indonesia",),
    "PH": ("philippines",),
    "TH": ("thailand",),
    "VN": ("vietnam", "viet nam"),
    "CN": ("china",),
    "HK": ("hong kong",),
    "TW": ("taiwan",),
    "JP": ("japan",),
    "KR": ("south korea", "korea"),
    "MX": ("mexico",),
    "BR": ("brazil", "brasil"),
    "AR": ("argentina",),
    "CL": ("chile",),
    "CO": ("colombia",),
    "PE": ("peru",),
    "UY": ("uruguay",),
    "CR": ("costa rica",),
    "MU": ("mauritius",),
}


# Unambiguous US state / Canadian province codes after the last comma ("Lowell, MA").
US_STATES = frozenset(
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH "
    "NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split()
)
CA_PROVINCES = frozenset("AB BC MB NB NL NS NT NU ON PE QC SK YT".split())

# Large cities whose country is unambiguous. The dataset's country column is sometimes the
# scraper's region rather than the job's (e.g. "Mumbai" listed under US), so a city named in
# the location wins over it. Deliberately short: unknown places fall back to the column.
MAJOR_CITIES: dict[str, str] = {
    **dict.fromkeys(
        (
            "new york",
            "san francisco",
            "seattle",
            "chicago",
            "los angeles",
            "austin",
            "boston",
            "denver",
            "atlanta",
            "dallas",
            "houston",
            "miami",
            "san diego",
            "san jose",
            "washington, dc",
            "philadelphia",
            "phoenix",
            "minneapolis",
            "pittsburgh",
            "raleigh",
            "salt lake city",
            "nashville",
            "detroit",
        ),
        "US",
    ),
    **dict.fromkeys(
        (
            "toronto",
            "vancouver",
            "montreal",
            "montréal",
            "ottawa",
            "calgary",
            "edmonton",
            "waterloo",
            "winnipeg",
            "quebec city",
            "halifax",
            "mississauga",
        ),
        "CA",
    ),
    **dict.fromkeys(
        (
            "london",
            "manchester",
            "edinburgh",
            "glasgow",
            "bristol",
            "cambridge, uk",
            "nottingham",
            "birmingham, uk",
            "leeds",
        ),
        "GB",
    ),
    **dict.fromkeys(("dublin", "cork", "galway"), "IE"),
    **dict.fromkeys(
        (
            "berlin",
            "munich",
            "münchen",
            "hamburg",
            "frankfurt",
            "cologne",
            "köln",
            "stuttgart",
            "darmstadt",
            "düsseldorf",
            "gilching",
        ),
        "DE",
    ),
    **dict.fromkeys(("paris", "lyon", "toulouse", "marseille", "nantes"), "FR"),
    **dict.fromkeys(("madrid", "barcelona", "valencia", "seville", "tres cantos"), "ES"),
    **dict.fromkeys(("lisbon", "lisboa", "porto"), "PT"),
    **dict.fromkeys(("milan", "milano", "rome", "roma", "turin", "torino"), "IT"),
    **dict.fromkeys(("amsterdam", "rotterdam", "eindhoven", "utrecht"), "NL"),
    **dict.fromkeys(("brussels", "antwerp"), "BE"),
    **dict.fromkeys(("zurich", "zürich", "geneva", "basel"), "CH"),
    **dict.fromkeys(("vienna", "wien"), "AT"),
    **dict.fromkeys(("stockholm", "gothenburg"), "SE"),
    **dict.fromkeys(("copenhagen",), "DK"),
    **dict.fromkeys(("oslo",), "NO"),
    **dict.fromkeys(("helsinki",), "FI"),
    **dict.fromkeys(("warsaw", "krakow", "kraków", "wroclaw", "wrocław"), "PL"),
    **dict.fromkeys(("prague",), "CZ"),
    **dict.fromkeys(("bucharest",), "RO"),
    **dict.fromkeys(
        (
            "mumbai",
            "bangalore",
            "bengaluru",
            "hyderabad",
            "pune",
            "chennai",
            "new delhi",
            "delhi",
            "gurgaon",
            "gurugram",
            "noida",
            "kolkata",
        ),
        "IN",
    ),
    **dict.fromkeys(("singapore",), "SG"),
    **dict.fromkeys(("tokyo", "osaka"), "JP"),
    **dict.fromkeys(("seoul",), "KR"),
    **dict.fromkeys(("shanghai", "beijing", "shenzhen"), "CN"),
    **dict.fromkeys(("hong kong",), "HK"),
    **dict.fromkeys(("sydney", "melbourne", "brisbane", "perth"), "AU"),
    **dict.fromkeys(("auckland", "wellington"), "NZ"),
    **dict.fromkeys(("sao paulo", "são paulo", "rio de janeiro"), "BR"),
    **dict.fromkeys(("mexico city", "guadalajara", "monterrey"), "MX"),
    **dict.fromkeys(("bogota", "bogotá", "medellin", "medellín"), "CO"),
    **dict.fromkeys(("buenos aires",), "AR"),
    **dict.fromkeys(("santiago de chile",), "CL"),
    **dict.fromkeys(("tel aviv",), "IL"),
    **dict.fromkeys(("dubai", "abu dhabi"), "AE"),
    **dict.fromkeys(("cairo",), "EG"),
    **dict.fromkeys(("lagos",), "NG"),
    **dict.fromkeys(("nairobi",), "KE"),
    **dict.fromkeys(("cape town", "johannesburg"), "ZA"),
    **dict.fromkeys(("manila",), "PH"),
    **dict.fromkeys(("kuala lumpur",), "MY"),
    **dict.fromkeys(("jakarta",), "ID"),
    **dict.fromkeys(("bangkok",), "TH"),
    **dict.fromkeys(("ho chi minh city", "hanoi"), "VN"),
    **dict.fromkeys(("istanbul",), "TR"),
}
_CITIES_NORM = tuple((normalize(k), v) for k, v in MAJOR_CITIES.items())

# Full state/province names ("Ashburn, Virginia"). Georgia is omitted: also a country.
REGION_NAMES: dict[str, str] = {
    **dict.fromkeys(
        (
            "alabama",
            "alaska",
            "arizona",
            "arkansas",
            "california",
            "colorado",
            "connecticut",
            "delaware",
            "florida",
            "hawaii",
            "idaho",
            "illinois",
            "indiana",
            "iowa",
            "kansas",
            "kentucky",
            "louisiana",
            "maine",
            "maryland",
            "massachusetts",
            "michigan",
            "minnesota",
            "mississippi",
            "missouri",
            "montana",
            "nebraska",
            "nevada",
            "new hampshire",
            "new jersey",
            "new mexico",
            "north carolina",
            "north dakota",
            "ohio",
            "oklahoma",
            "oregon",
            "pennsylvania",
            "rhode island",
            "south carolina",
            "south dakota",
            "tennessee",
            "texas",
            "utah",
            "vermont",
            "virginia",
            "west virginia",
            "wisconsin",
            "wyoming",
        ),
        "US",
    ),
    **dict.fromkeys(
        (
            "ontario",
            "british columbia",
            "alberta",
            "quebec",
            "québec",
            "manitoba",
            "saskatchewan",
            "nova scotia",
            "new brunswick",
            "newfoundland",
            "prince edward island",
        ),
        "CA",
    ),
}
_REGIONS_NORM = tuple((normalize(k), v) for k, v in REGION_NAMES.items())


def countries_named_in(location: str | None) -> set[str]:
    """Countries the location text itself names (country names, big cities, state codes)."""
    if not location:
        return set()
    loc = normalize(location)
    found = {
        code
        for code, names in COUNTRY_NAMES.items()
        if any(contains_term(loc, name) for name in names)
    }
    if not found:
        found = {code for city, code in _CITIES_NORM if contains_term(loc, city)}
    if not found:
        found = {code for region, code in _REGIONS_NORM if contains_term(loc, region)}
    if not found and "," in location:
        tail = location.rsplit(",", 1)[-1].strip().upper()
        if tail in US_STATES:
            found = {"US"}
        elif tail in CA_PROVINCES:
            found = {"CA"}
    return found


def resolve_country(job_country: str | None, location: str | None) -> str | None:
    """Best guess at the job's country: what the location names, else the source column."""
    named = countries_named_in(location)
    if len(named) == 1:
        return next(iter(named))
    if named and job_country in named:
        return job_country
    return job_country if not named else None


def job_in_countries(job_country: str | None, location: str | None, codes: list[str]) -> bool:
    named = countries_named_in(location)
    if named:
        return bool(named & set(codes))
    return bool(job_country and job_country in codes)
