from evaluation.metrics import evaluate_extraction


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
