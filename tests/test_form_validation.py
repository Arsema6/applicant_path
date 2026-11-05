from pathlib import Path
from uuid import uuid4

from agents.form_integration import validate_evidence, resolve_followup_value
from domain.contradictions import detect_contradictions
from domain.eligibility import evaluate_eligibility
from domain.validation import validate_application
from domain.application_state import (
    create_application,
    find_gaps,
    ingest_evidence,
    record_follow_up_answer,
    refresh_status,
)
from models.schema import (
    CountEvidence,
    MoneyEvidence,
    PercentageEvidence,
    YearsEvidence,
)
from models.field_definitions import FIELD_DEFINITIONS
from domain.reviewer import review_application, review_batch
from domain.persistence import SQLiteApplicationRepository


def test_validate_evidence_flags_invalid_numeric_field():
    evidence = {
        "company_name": {"value": "Almaz Spice Mill", "status": "established"},
        "registration_number": {"value": "12345/2020", "status": "established"},
        "address": {"value": "Bekoji Tera", "status": "established"},
        "mobile_number": {"value": "+251911000000", "status": "established"},
        "email": {"value": "hello@example.com", "status": "established"},
        "business_organization": {"value": "Private Limited Company", "status": "established"},
        "years_in_operation": {"value": "-2", "status": "established"},
        "business_type": {"value": "Spice Milling", "status": "established"},
        "women_ownership_percent": {"value": "65", "status": "established"},
        "men_ownership_percent": {"value": "35", "status": "established"},
    }

    issues = validate_evidence(evidence)
    assert any("years_in_operation" in issue for issue in issues)


def test_resolve_followup_value_marks_conflict_as_contradictory():
    prior = {"value": "10", "status": "established", "source": "voice_note"}
    updated = resolve_followup_value(prior, "15", "follow_up")

    assert updated["status"] == "contradictory"
    assert "conflicts" in (updated.get("note") or "").lower()


def _established(value):
    return {"value": value, "status": "established"}


def test_detect_contradictions_flags_invalid_ownership_total():
    evidence = {
        "women_ownership_percent": _established(60),
        "men_ownership_percent": _established(30),
    }

    contradictions = detect_contradictions(evidence)

    assert [item.code for item in contradictions] == ["OWNERSHIP_TOTAL_NOT_100"]


def test_validate_evidence_includes_employee_contradictions():
    evidence = {
        "employees_current": _established(3),
        "female_employees_current": _established(4),
    }

    issues = validate_evidence(evidence)

    assert any("FEMALE_EMPLOYEES_CURRENT_EXCEEDS_TOTAL" in issue for issue in issues)


def test_eligibility_requires_established_identity_fields():
    result = evaluate_eligibility(
        {
            "company_name": _established("Almaz Spice Mill"),
            "registration_number": _established("12345/2020"),
            "address": _established("Bekoji Tera"),
            "business_type": {"value": "Spice milling", "status": "missing"},
        }
    )

    assert result.eligible is False
    assert result.issues[0].code == "MISSING_BUSINESS_TYPE"


def test_eligibility_blocks_contradictory_evidence():
    result = evaluate_eligibility(
        {
            "company_name": _established("Almaz Spice Mill"),
            "registration_number": _established("12345/2020"),
            "address": _established("Bekoji Tera"),
            "business_type": _established("Spice milling"),
            "years_in_operation": {
                "value": 5,
                "status": "contradictory",
            },
        }
    )

    assert result.eligible is False
    assert result.issues[0].code == "CONTRADICTORY_EVIDENCE"


def test_structured_validation_exposes_fields_and_resolution():
    result = validate_application(
        {
            "company_name": _established("Almaz Spice Mill"),
            "years_in_operation": _established("-2"),
        }
    )

    issue = next(item for item in result.issues if item.code == "INVALID_YEARS_IN_OPERATION")
    assert result.valid is False
    assert issue.fields == ("years_in_operation",)
    assert issue.resolution


def test_structured_validation_reports_invalid_state():
    result = validate_application(None)

    assert result.valid is False
    assert result.errors[0].code == "INVALID_APPLICATION_STATE"


def test_typed_evidence_normalizes_numeric_strings():
    assert CountEvidence(value="8").value == 8
    assert MoneyEvidence(value="1500000").value == 1500000
    assert PercentageEvidence(value="65").value == 65
    assert YearsEvidence(value="5").value == 5


def test_typed_evidence_rejects_invalid_ranges():
    for model, value in (
        (CountEvidence, -1),
        (MoneyEvidence, -1),
        (PercentageEvidence, 101),
        (YearsEvidence, -1),
    ):
        try:
            model(value=value)
        except ValueError:
            pass
        else:
            raise AssertionError(f"{model.__name__} accepted invalid value {value}")


def test_application_state_starts_with_explicit_missing_fields():
    state = create_application()

    assert state.status == "draft"
    assert state.evidence["company_name"]["status"] == "missing"
    assert len(find_gaps(state)) > 0


def test_ingesting_conflicting_evidence_preserves_contradiction():
    state = create_application()
    ingest_evidence(state, {"company_name": _established("First Name")})
    ingest_evidence(state, {"company_name": _established("Second Name")})

    assert state.evidence["company_name"]["status"] == "contradictory"
    assert state.events[-1].event_type == "evidence_ingested"


def test_follow_up_answer_and_refresh_reaches_ready_state():
    state = create_application()
    complete_evidence = {
        field: _established(
            50
            if field.endswith("_percent")
            else 1
            if field.startswith(
                ("sales_", "employees_", "female_employees_", "youth_employees_")
            )
            or field in {"jobs_to_create", "local_raw_material_percentage"}
            else 5
            if field == "years_in_operation"
            else "Provided"
        )
        for field in FIELD_DEFINITIONS
    }
    required = {
        "company_name": "Almaz Spice Mill",
        "registration_number": "12345/2020",
        "address": "Bekoji Tera",
        "mobile_number": "+251911000000",
        "email": "hello@example.com",
        "business_organization": "Private Limited Company",
        "years_in_operation": 5,
        "business_type": "Spice Milling",
        "company_overview": "Spice milling and packaging.",
        "market_overview": "Local shops.",
        "motivation_to_apply": "Increase production.",
        "personal_involvement": "Owner.",
        "short_term_goals": "Buy equipment.",
        "long_term_goals": "Grow the business.",
        "products_services": "Berbere.",
        "problems_to_address": "Limited capacity.",
        "social_environmental_impact": "Employs local women.",
        "occupational_safety_health": "Uses protective equipment.",
    }
    complete_evidence.update(
        {field: _established(value) for field, value in required.items()}
    )
    ingest_evidence(state, complete_evidence)
    refresh_status(state)

    assert state.status == "ready_for_review"
    assert find_gaps(state) == []


def test_follow_up_answer_rejects_unknown_field():
    state = create_application()

    try:
        record_follow_up_answer(state, "not_a_field", "value")
    except ValueError as error:
        assert "Unknown application field" in str(error)
    else:
        raise AssertionError("Unknown field was accepted")


def _reviewable_evidence(**overrides):
    evidence = {
        field: _established(
            1
            if field.startswith(("sales_", "employees_", "female_employees_", "youth_employees_"))
            else 50
            if field.endswith("_percent")
            else 5
            if field == "years_in_operation"
            else "Established"
        )
        for field in FIELD_DEFINITIONS
    }
    evidence.update(
        {
            "company_name": _established("Almaz Spice Mill"),
            "registration_number": _established("12345/2020"),
            "address": _established("Bekoji Tera"),
            "business_type": _established("Spice milling"),
            "employees_current": _established(8),
            "female_employees_current": _established(6),
            "women_ownership_percent": _established(60),
            "men_ownership_percent": _established(40),
        }
    )
    evidence.update({field: _established(value) for field, value in overrides.items()})
    return evidence


def test_reviewer_routes_women_led_application_and_returns_breakdown():
    result = review_application("app-1", _reviewable_evidence())

    assert result.variant == "women_led_sme"
    assert result.eligible is True
    assert result.criterion_scores
    assert result.recommendation == "shortlist"
    assert result.justification


def test_reviewer_excludes_contradictory_application():
    evidence = _reviewable_evidence(
        female_employees_current=10,
        employees_current=3,
    )

    result = review_application("app-2", evidence)

    assert result.eligible is False
    assert result.recommendation == "reject"
    assert any(item.code == "FEMALE_EMPLOYEES_CURRENT_EXCEEDS_TOTAL" for item in result.exclusions)
    assert result.open_questions


def test_batch_reviewer_ranks_shortlist_before_ineligible_application():
    batch = review_batch(
        [
            ("low", _reviewable_evidence(company_name="Low")),
            (
                "blocked",
                _reviewable_evidence(
                    company_name="Blocked",
                    employees_current=2,
                    female_employees_current=4,
                ),
            ),
        ]
    )

    assert [result.application_id for result in batch.results] == ["low", "blocked"]
    assert batch.shortlist[0].application_id == "low"


def test_repository_round_trips_application_and_audits_state_events():
    path = Path.cwd() / f".test-applications-{uuid4().hex}.sqlite3"
    try:
        repository = SQLiteApplicationRepository(path)
        state = create_application()
        ingest_evidence(
            state,
            {"company_name": _established("Almaz Spice Mill")},
            source="voice_note",
        )

        repository.save_application("app-1", state, actor="applicant")
        restored = repository.get_application("app-1")

        assert restored is not None
        assert restored.evidence["company_name"]["value"] == "Almaz Spice Mill"
        events = repository.list_events("app-1")
        assert events[0].event_type == "evidence_ingested"
        assert events[0].actor == "applicant"
        assert state.events == []
    finally:
        path.unlink(missing_ok=True)


def test_repository_persists_review_snapshot_and_audit_event():
    path = Path.cwd() / f".test-applications-{uuid4().hex}.sqlite3"
    try:
        repository = SQLiteApplicationRepository(path)
        state = create_application()
        ingest_evidence(state, _reviewable_evidence())
        repository.save_application("app-2", state)
        result = review_application("app-2", state)

        repository.save_review(result)

        reviews = repository.list_reviews("app-2")
        assert reviews[0]["result"]["recommendation"] == result.recommendation
        assert reviews[0]["result"]["criterion_scores"]
        assert repository.list_events("app-2")[-1].event_type == "review_recorded"
    finally:
        path.unlink(missing_ok=True)


def test_repository_rejects_review_for_unknown_application():
    path = Path.cwd() / f".test-applications-{uuid4().hex}.sqlite3"
    try:
        repository = SQLiteApplicationRepository(path)
        result = review_application("missing", _reviewable_evidence())

        try:
            repository.save_review(result)
        except ValueError as error:
            assert "does not exist" in str(error)
        else:
            raise AssertionError("Review for unknown application was accepted")
    finally:
        path.unlink(missing_ok=True)


def test_repository_lists_application_summaries_with_latest_review():
    path = Path.cwd() / f".test-applications-{uuid4().hex}.sqlite3"
    try:
        repository = SQLiteApplicationRepository(path)
        state = create_application()
        ingest_evidence(state, _reviewable_evidence())
        repository.save_application(
            "app-3",
            state,
            actor="applicant",
            owner_id="user-1",
            organization_id="org-1",
        )
        result = review_application("app-3", state)
        repository.save_review(result)

        summaries = repository.list_application_summaries(organization_id="org-1", limit=10)
        assert summaries
        assert summaries[0].application_id == "app-3"
        assert summaries[0].latest_review_recommendation == result.recommendation
        assert summaries[0].latest_review_score == result.total_score
    finally:
        path.unlink(missing_ok=True)
