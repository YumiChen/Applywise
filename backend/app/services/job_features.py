"""Deterministic, conservative extraction of structured fields from listing text.

The source dataset only has url/title/company/location/country/posted_at/description. Anything
else (salary, work mode, employment type, seniority, experience, education) is derived here and
left as None unless the text states it clearly. Nothing is guessed or invented.
"""

import re
from dataclasses import dataclass

from app.models.job import EmploymentType, Seniority, WorkMode
from app.services.job_text import normalize


@dataclass(frozen=True)
class JobFeatures:
    work_mode: str | None = None
    employment_type: str | None = None
    seniority: str | None = None
    min_years_experience: int | None = None
    education_level: str | None = None
    salary_min: int | None = None
    salary_max: int | None = None
    currency: str | None = None
    salary_period: str | None = None


# --- work mode -----------------------------------------------------------------------------
_HYBRID = re.compile(r"\bhybrid\b|\bhybride?\b|\bhíbrido\b|\bibrido\b", re.I)
_REMOTE_STRONG = re.compile(
    r"\b(fully|100%|completely|full[- ]time)\s+remote\b|\bremote[- ](first|only|position|role|job"
    r"|work|friendly|opportunity)\b|\bwork from (home|anywhere)\b|\bwfh\b|\btélétravail complet\b"
    r"|\b100\s?% homeoffice\b|\bremoto\b|\bthis (role|position) is remote\b",
    re.I,
)
_ONSITE = re.compile(
    r"\bon[- ]?site\b|\bin[- ]office\b|\bin the office\b|\bpresencial\b|\bvor ort\b|\bsur site\b",
    re.I,
)


def _work_mode(title: str, location: str, description: str) -> str | None:
    head = f"{title} {location}".lower()
    if "hybrid" in head:
        return WorkMode.HYBRID
    if re.search(r"\bremote\b", head):
        return WorkMode.REMOTE
    if re.search(r"\bon[- ]?site\b", head):
        return WorkMode.ONSITE
    if _HYBRID.search(description):
        return WorkMode.HYBRID
    if _REMOTE_STRONG.search(description):
        return WorkMode.REMOTE
    if _ONSITE.search(description):
        return WorkMode.ONSITE
    return None


# --- employment type ------------------------------------------------------------------------
_ETYPE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        EmploymentType.INTERNSHIP,
        re.compile(r"\bintern(ship)?s?\b|\bpraktik(um|ant)\b|\bstagiaire\b|\bwerkstudent", re.I),
    ),
    (
        EmploymentType.PART_TIME,
        re.compile(r"\bpart[- ]time\b|\bteilzeit\b|\btemps partiel\b|\bmeio per[ií]odo\b", re.I),
    ),
    (
        EmploymentType.TEMPORARY,
        re.compile(r"\btemporary\b|\bseasonal\b|\bbefristet\b|\bfixed[- ]term\b", re.I),
    ),
    (
        EmploymentType.CONTRACT,
        re.compile(
            r"\b(contract|contractor|freelance)\s*(position|role|basis|assignment|opportunity|job)\b"
            r"|\bcontract[- ]to[- ]hire\b|\b(job|employment|position) type:?\s*contract\b"
            r"|\b1099\b|\bfreelance\b|\bb2b contract\b",
            re.I,
        ),
    ),
    (
        EmploymentType.FULL_TIME,
        re.compile(r"\bfull[- ]time\b|\bvollzeit\b|\btemps plein\b|\bpermanent\b|\bcdi\b", re.I),
    ),
]


_TITLE_CONTRACT = re.compile(r"\bcontract(or)?\b|\bfreelance", re.I)


def _employment_type(title: str, description: str) -> str | None:
    if _TITLE_CONTRACT.search(title) and not _ETYPE_PATTERNS[0][1].search(title):
        return EmploymentType.CONTRACT
    for etype, pattern in _ETYPE_PATTERNS:
        if pattern.search(title):
            return etype
    for etype, pattern in _ETYPE_PATTERNS:
        if pattern.search(description[:4000]):
            return etype
    return None


# --- seniority (from the title only; descriptions mention many levels) ----------------------
_SENIORITY_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (Seniority.INTERN, re.compile(r"\bintern(ship)?\b|\bpraktikant", re.I)),
    (Seniority.EXECUTIVE, re.compile(r"\bchief\b|\bc[etfo]o\b|\bvice president\b|\bvp\b", re.I)),
    (Seniority.DIRECTOR, re.compile(r"\bdirector\b|\bhead of\b", re.I)),
    (Seniority.PRINCIPAL, re.compile(r"\bprincipal\b|\bdistinguished\b", re.I)),
    (
        Seniority.LEAD,
        re.compile(
            r"\blead\b|\bstaff (software |data |ml |product |security )?(engineer|scientist"
            r"|designer|developer|architect)\b",
            re.I,
        ),
    ),
    (Seniority.MANAGER, re.compile(r"\bmanager\b", re.I)),
    (Seniority.SENIOR, re.compile(r"\bsenior\b|\bsr\.?\b|\biii\b", re.I)),
    (
        Seniority.JUNIOR,
        re.compile(r"\bjunior\b|\bjr\.?\b|\bentry[- ]level\b|\bgraduate\b|\bnew grad", re.I),
    ),
    (Seniority.MID, re.compile(r"\bmid[- ]?(level|senior)?\b|\bii\b", re.I)),
]


def _seniority(title: str) -> str | None:
    for level, pattern in _SENIORITY_PATTERNS:
        if pattern.search(title):
            return level
    return None


SENIORITY_ORDER = [
    Seniority.INTERN,
    Seniority.JUNIOR,
    Seniority.MID,
    Seniority.SENIOR,
    Seniority.LEAD,
    Seniority.PRINCIPAL,
    Seniority.MANAGER,
    Seniority.DIRECTOR,
    Seniority.EXECUTIVE,
]

# --- experience ----------------------------------------------------------------------------
_YEARS = re.compile(
    r"(?<![\d.])(\d{1,2})\s*(?:\+|plus)?\s*(?:[-–to]+\s*\d{1,2}\s*)?(?:\+\s*)?"
    r"(?:years?|yrs?)(?:'|’)?\s+(?:of\s+)?(?:[a-z/\-]+\s+){0,4}?experience",
    re.I,
)


def _min_years(description: str) -> int | None:
    found = [int(m.group(1)) for m in _YEARS.finditer(description[:20000])]
    found = [y for y in found if 0 < y <= 20]
    return min(found) if found else None


# --- education ----------------------------------------------------------------------------
EDUCATION_ORDER = ["secondary", "associate", "bachelor", "master", "phd"]
_EDU_PATTERNS = [
    ("phd", re.compile(r"\bph\.?\s?d\b|\bdoctorate\b|\bdoctoral degree\b", re.I)),
    ("master", re.compile(r"\bmaster'?s?\b(?! data)|\bm\.?sc\b|\bmba\b", re.I)),
    (
        "bachelor",
        re.compile(r"\bbachelor'?s?\b|\bb\.?sc\b|\bb\.?s\.\b|\bundergraduate degree\b", re.I),
    ),
    ("associate", re.compile(r"\bassociate'?s? degree\b", re.I)),
    ("secondary", re.compile(r"\bhigh school\b|\bged\b", re.I)),
]


def _education(description: str) -> str | None:
    levels = [lvl for lvl, pattern in _EDU_PATTERNS if pattern.search(description[:20000])]
    if not levels:
        return None
    return min(levels, key=EDUCATION_ORDER.index)  # lowest mentioned ("bachelor's or master's")


def education_level_of(text: str) -> str | None:
    """Highest degree level named in a resume degree string."""
    levels = [lvl for lvl, pattern in _EDU_PATTERNS if pattern.search(text)]
    if not levels:
        lowered = normalize(text)
        if re.search(r"\b(bs|ba|beng|bcom|bba)\b", lowered):
            levels = ["bachelor"]
        elif re.search(r"\b(ms|ma|meng|msc)\b", lowered):
            levels = ["master"]
    return max(levels, key=EDUCATION_ORDER.index) if levels else None


# --- salary --------------------------------------------------------------------------------
_CURRENCY_SYMBOLS = {"$": "USD", "£": "GBP", "€": "EUR", "₹": "INR", "¥": "JPY", "R$": "BRL"}
_CODES = "USD|EUR|GBP|CAD|AUD|NZD|CHF|SEK|NOK|DKK|PLN|INR|SGD|BRL|MXN|JPY|ZAR|HKD|CZK|HUF|ILS"
_AMOUNT = r"(\d{1,3}(?:[,.\s]\d{3})+|\d+(?:[.,]\d+)?)\s*([kK])?"
_SALARY = re.compile(
    rf"(?P<cur>R\$|[$£€₹¥]|\b(?:{_CODES})\b|\b(?:CA|AU|NZ|US|S)\$)\s?{_AMOUNT}"
    rf"(?:\s*(?:-|–|—|to|bis|à|a)\s*(?:R\$|[$£€₹¥]|\b(?:{_CODES})\b|\b(?:CA|AU|NZ|US|S)\$)?\s?"
    rf"{_AMOUNT})?"
    r"(?P<tail>[^\n]{0,40})",
    re.I,
)
_PERIOD_HOUR = re.compile(r"\b(per|an|/|a)\s*(hour|hr)\b|/\s*h\b|hourly", re.I)
_PERIOD_MONTH = re.compile(r"\b(per|a|/)\s*(month|mo)\b|monthly|\bpm\b|/\s*m\b", re.I)
_PERIOD_YEAR = re.compile(
    r"\b(per|a|/)\s*(year|yr|annum)\b|annual|yearly|\bp\.?a\.?\b|/\s*y\b|base salary", re.I
)
# A bare "$" means the local dollar where one exists; otherwise USD.
_DOLLAR_BY_COUNTRY = {"CA": "CAD", "AU": "AUD", "NZ": "NZD", "SG": "SGD", "HK": "HKD", "MX": "MXN"}
_PREFIXED = {"CA$": "CAD", "AU$": "AUD", "NZ$": "NZD", "US$": "USD", "S$": "SGD"}


def _amount(num: str, k: str | None) -> float | None:
    raw = num.replace(" ", "")
    # 120,000 / 120.000 (thousands) vs 45.50 (decimal)
    if re.fullmatch(r"\d{1,3}([,.]\d{3})+", raw):
        value = float(re.sub(r"[,.]", "", raw))
    else:
        try:
            value = float(raw.replace(",", "."))
        except ValueError:
            return None
    if k:
        value *= 1000
    return value


def _salary(
    description: str, country: str | None = None
) -> tuple[int | None, int | None, str | None, str | None]:
    for m in _SALARY.finditer(description[:30000]):
        cur_raw = m.group("cur")
        if cur_raw == "$":
            currency = _DOLLAR_BY_COUNTRY.get(country or "", "USD")
        else:
            currency = (
                _PREFIXED.get(cur_raw.upper()) or _CURRENCY_SYMBOLS.get(cur_raw) or cur_raw.upper()
            )
        if len(currency) != 3:
            continue
        groups = m.groups()
        low = _amount(groups[1], groups[2])
        high = _amount(groups[3], groups[4]) if groups[3] else None
        if low is None:
            continue
        if high is not None and high < low:
            continue
        tail = m.group("tail") or ""
        if _PERIOD_HOUR.search(tail):
            period = "hour"
        elif _PERIOD_MONTH.search(tail):
            period = "month"
        elif _PERIOD_YEAR.search(tail) or low >= 10_000:
            period = "year"
        else:
            continue  # can't tell what the number is (could be a bonus, budget, price...)
        bounds = {"hour": (7, 1000), "month": (300, 100_000), "year": (5_000, 2_000_000)}[period]
        if not (bounds[0] <= low <= bounds[1]) or (high is not None and high > bounds[1]):
            continue
        return int(low), int(high) if high is not None else None, currency, period
    return None, None, None, None


def annualize(amount: int | None, period: str | None) -> int | None:
    if amount is None:
        return None
    factor = {"hour": 2080, "month": 12}.get(period or "year", 1)
    return amount * factor


def extract_features(
    title: str, location: str | None, description: str | None, country: str | None = None
) -> JobFeatures:
    """``country`` (ISO alpha-2, already resolved) disambiguates a bare "$"."""
    desc = description or ""
    smin, smax, currency, period = _salary(desc, country)
    return JobFeatures(
        work_mode=_work_mode(title, location or "", desc),
        employment_type=_employment_type(title, desc),
        seniority=_seniority(title),
        min_years_experience=_min_years(desc),
        education_level=_education(desc),
        salary_min=smin,
        salary_max=smax,
        currency=currency,
        salary_period=period,
    )
