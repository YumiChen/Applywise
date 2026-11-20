import copy

from app.services.resume_validation import find_unsupported_claims, render_resume_text
from tests.factories import SAMPLE_RESUME_TEXT, grounded_structured


def test_faithful_extraction_has_no_warnings() -> None:
    assert find_unsupported_claims(grounded_structured(), SAMPLE_RESUME_TEXT) == []


def test_fabrications_are_flagged() -> None:
    content = copy.deepcopy(grounded_structured())
    content["experience"][0]["employer"] = "Initech"
    content["experience"][0]["achievements"].append("Reduced latency by 75%")
    content["experience"][1]["start_date"] = "Jun 2014"
    content["skills"].append("Kubernetes")
    content["certifications"] = [{"name": "AWS Solutions Architect"}]
    warnings = {
        (w["path"], w["reason"]) for w in find_unsupported_claims(content, SAMPLE_RESUME_TEXT)
    }
    assert ("experience[0].employer", "not_in_source") in warnings
    assert ("experience[0].achievements[2]", "number_not_in_source") in warnings
    assert ("experience[1].start_date", "date_not_in_source") in warnings
    assert ("skills[6]", "not_in_source") in warnings
    assert ("certifications[0].name", "not_in_source") in warnings


def test_heavily_reworded_prose_flagged_for_review() -> None:
    content = grounded_structured()
    content["summary"] = "Visionary thought leader passionate about synergistic innovation."
    reasons = {w["reason"] for w in find_unsupported_claims(content, SAMPLE_RESUME_TEXT)}
    assert "reworded" in reasons


def test_render_resume_text_round_trips_key_facts() -> None:
    text = render_resume_text(grounded_structured())
    for fact in (
        "Jane Doe",
        "Acme Analytics",
        "Senior Software Engineer",
        "Jan 2020 – Present",
        "University of Waterloo",
        "PostgreSQL",
    ):
        assert fact in text
    # A render of grounded content is itself fully grounded.
    assert find_unsupported_claims(grounded_structured(), text) == []
