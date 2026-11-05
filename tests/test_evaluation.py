from domain.contradictions import detect_contradictions
from domain.reviewer import review_application
from evaluation.fixtures import default_fixtures
from evaluation.metrics import (
    evaluate_contradictions,
    evaluate_extraction,
    evaluate_recommendation_agreement,
)


def test_extraction_metrics_measure_accuracy_and_unsupported_claims():
    metrics = evaluate_extraction(
        predicted={
            "company_name": {"value": "Almaz Spice Mill"},
            "employees_current": {"value": 8},
            "invented_field": {"value": "unsupported"},
        },
        expected={
            "company_name": "Almaz Spice Mill",
            "employees_current": 8,
        },
        supported_fields={"company_name", "employees_current"},
    )

    assert metrics.accuracy == 1
    assert metrics.unsupported_claim_rate == 1 / 3


def test_contradiction_metrics_measure_precision_and_recall():
    metrics = evaluate_contradictions(
        predicted_codes={"A", "B"},
        expected_codes={"B", "C"},
    )
    assert metrics.true_positives == 1
    assert metrics.false_positives == 1
    assert metrics.false_negatives == 1
    assert metrics.precision == 0.5
    assert metrics.recall == 0.5


def test_recommendation_agreement_reports_match_rate():
    metrics = evaluate_recommendation_agreement(
        predicted=["shortlist", "review", "reject"],
        expected=["shortlist", "reject", "reject"],
    )
    assert metrics.total == 3
    assert metrics.matches == 2
    assert metrics.agreement == 2 / 3


def test_default_fixtures_align_with_domain_rules():
    fixtures = default_fixtures()
    assert fixtures

    for fixture in fixtures:
        contradictions = tuple(item.code for item in detect_contradictions(fixture.evidence))
        contradiction_metrics = evaluate_contradictions(
            predicted_codes=contradictions,
            expected_codes=fixture.expected_contradictions,
        )
        assert contradiction_metrics.recall == 1
        if fixture.expected_recommendation:
            review = review_application(fixture.fixture_id, fixture.evidence)
            assert review.recommendation == fixture.expected_recommendation
