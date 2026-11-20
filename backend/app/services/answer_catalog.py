"""Catalog of common application questions.

Protected self-identification questions are always optional, never pre-filled or inferred,
never used for matching, and disclosed only per the user's share policy.
"""

from app.schemas.application_answer import CatalogQuestion

PREFER_NOT = "Prefer not to answer"
YES_NO = ["Yes", "No"]

CATALOG: list[CatalogQuestion] = [
    # --- Work eligibility (sensitive: always user-confirmed, never AI-generated) -------------
    CatalogQuestion(
        key="work_authorization",
        group="Work eligibility",
        type="textarea",
        sensitivity="sensitive",
        question="In which countries are you legally authorized to work?",
        help_text="e.g. 'Canada (citizen); United States (requires visa)'.",
    ),
    CatalogQuestion(
        key="requires_sponsorship",
        group="Work eligibility",
        type="yes_no",
        options=YES_NO,
        sensitivity="sensitive",
        question="Will you now or in the future require visa sponsorship to work?",
    ),
    CatalogQuestion(
        key="country_of_residence",
        group="Work eligibility",
        type="text",
        sensitivity="standard",
        question="Country of residence",
    ),
    CatalogQuestion(
        key="willing_to_relocate",
        group="Work eligibility",
        type="yes_no",
        options=YES_NO,
        sensitivity="standard",
        question="Are you willing to relocate?",
    ),
    CatalogQuestion(
        key="over_18",
        group="Work eligibility",
        type="yes_no",
        options=YES_NO,
        sensitivity="sensitive",
        question="Are you at least 18 years old?",
    ),
    CatalogQuestion(
        key="background_check_consent",
        group="Work eligibility",
        type="yes_no",
        options=YES_NO,
        sensitivity="sensitive",
        question="Are you willing to undergo a background check if required?",
    ),
    # --- Availability ------------------------------------------------------------------------
    CatalogQuestion(
        key="earliest_start_date",
        group="Availability",
        type="date",
        sensitivity="standard",
        question="Earliest start date",
    ),
    CatalogQuestion(
        key="notice_period",
        group="Availability",
        type="text",
        sensitivity="standard",
        question="Notice period",
        help_text="e.g. '2 weeks'.",
    ),
    CatalogQuestion(
        key="salary_expectation",
        group="Availability",
        type="text",
        sensitivity="standard",
        question="Salary expectation (as you'd like to state it on applications)",
    ),
    # --- Links -------------------------------------------------------------------------------
    CatalogQuestion(
        key="linkedin_url",
        group="Links",
        type="url",
        sensitivity="standard",
        question="LinkedIn profile URL",
    ),
    CatalogQuestion(
        key="github_url",
        group="Links",
        type="url",
        sensitivity="standard",
        question="GitHub profile URL",
    ),
    CatalogQuestion(
        key="portfolio_url",
        group="Links",
        type="url",
        sensitivity="standard",
        question="Portfolio or personal website URL",
    ),
    # --- Voluntary self-identification (protected) -------------------------------------------
    CatalogQuestion(
        key="gender_identity",
        group="Voluntary self-identification",
        type="select",
        sensitivity="protected",
        question="Gender identity",
        options=["Woman", "Man", "Non-binary", "Prefer to self-describe", PREFER_NOT],
    ),
    CatalogQuestion(
        key="gender_identity_self_describe",
        group="Voluntary self-identification",
        type="text",
        sensitivity="protected",
        question="Gender identity (self-described)",
    ),
    CatalogQuestion(
        key="race_ethnicity",
        group="Voluntary self-identification",
        type="textarea",
        sensitivity="protected",
        question="Race / ethnicity",
        help_text="Categories differ by country and employer; describe in your own words.",
    ),
    CatalogQuestion(
        key="hispanic_latino",
        group="Voluntary self-identification",
        type="select",
        sensitivity="protected",
        question="Are you Hispanic or Latino?",
        options=["Yes", "No", PREFER_NOT],
    ),
    CatalogQuestion(
        key="disability_status",
        group="Voluntary self-identification",
        type="select",
        sensitivity="protected",
        question="Do you have a disability?",
        options=["Yes", "No", PREFER_NOT],
    ),
    CatalogQuestion(
        key="veteran_status",
        group="Voluntary self-identification",
        type="select",
        sensitivity="protected",
        question="Veteran status",
        options=["I am a veteran", "I am not a veteran", PREFER_NOT],
    ),
    CatalogQuestion(
        key="sexual_orientation",
        group="Voluntary self-identification",
        type="select",
        sensitivity="protected",
        question="Sexual orientation",
        options=[
            "Heterosexual",
            "Gay or lesbian",
            "Bisexual",
            "Prefer to self-describe",
            PREFER_NOT,
        ],
    ),
]

CATALOG_BY_KEY = {q.key: q for q in CATALOG}
CUSTOM_PREFIX = "custom:"
