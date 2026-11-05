"""Small, reproducible metrics for measuring evidence extraction quality."""

from dataclasses import dataclass
from typing import Any, Iterable


@dataclass(frozen=True)
class ExtractionMetrics:
    total_fields: int
    correct_fields: int
    supported_fields: int
    accuracy: float
    unsupported_claim_rate: float


def evaluate_extraction(
    predicted: dict[str, Any],
    expected: dict[str, Any],
    *,
    supported_fields: Iterable[str] | None = None,
) -> ExtractionMetrics:
    """Compare normalized extracted values against a labeled fixture.

    ``supported_fields`` identifies values explicitly present in source evidence.
    A predicted non-empty value outside that set counts as an unsupported claim.
    """

    if not isinstance(predicted, dict) or not isinstance(expected, dict):
        raise TypeError("predicted and expected must be dictionaries")

    total_fields = len(expected)
    correct_fields = sum(
        _value(predicted.get(field)) == _value(expected_value)
        for field, expected_value in expected.items()
    )
    supported = set(supported_fields or expected)
    predicted_values = {
        field for field, value in predicted.items()
        if _value(value) not in (None, "")
    }
    unsupported_claims = predicted_values - supported
    return ExtractionMetrics(
        total_fields=total_fields,
        correct_fields=correct_fields,
        supported_fields=len(supported),
        accuracy=correct_fields / total_fields if total_fields else 1.0,
        unsupported_claim_rate=(
            len(unsupported_claims) / len(predicted_values)
            if predicted_values
            else 0.0
        ),
    )


def _value(value: Any) -> Any:
    if isinstance(value, dict):
        return value.get("value")
    return value
