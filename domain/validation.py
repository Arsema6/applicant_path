"""Structured validation for evidence collected during intake."""

import math
import re
from dataclasses import dataclass
from typing import Any, Literal

from domain.contradictions import detect_contradictions
from models.field_definitions import FIELD_DEFINITIONS


Severity = Literal["error", "warning"]


@dataclass(frozen=True)
class ValidationIssue:
    code: str
    severity: Severity
    fields: tuple[str, ...]
    message: str
    resolution: str


@dataclass(frozen=True)
class ValidationResult:
    valid: bool
    issues: tuple[ValidationIssue, ...]

    @property
    def errors(self) -> tuple[ValidationIssue, ...]:
        return tuple(issue for issue in self.issues if issue.severity == "error")

    @property
    def warnings(self) -> tuple[ValidationIssue, ...]:
        return tuple(issue for issue in self.issues if issue.severity == "warning")


REQUIRED_FIELDS = {
    "company_name",
    "registration_number",
    "address",
    "mobile_number",
    "email",
    "business_organization",
    "years_in_operation",
    "business_type",
    "company_overview",
    "market_overview",
    "motivation_to_apply",
    "personal_involvement",
    "short_term_goals",
    "long_term_goals",
    "products_services",
    "problems_to_address",
    "social_environmental_impact",
    "occupational_safety_health",
}


def _clean_value(value: Any) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    return cleaned or None


def _numeric_value(value: Any) -> float | None:
    cleaned = _clean_value(value)
    if cleaned is None:
        return None
    match = re.search(r"-?\d+(?:\.\d+)?", cleaned.replace(",", ""))
    if not match:
        return None
    try:
        number = float(match.group(0))
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _issue(
    code: str,
    fields: tuple[str, ...],
    message: str,
    resolution: str,
    severity: Severity = "error",
) -> ValidationIssue:
    return ValidationIssue(
        code=code,
        severity=severity,
        fields=fields,
        message=message,
        resolution=resolution,
    )


def validate_application(evidence: dict[str, Any]) -> ValidationResult:
    """Validate evidence and return machine-readable issues for callers."""

    if not isinstance(evidence, dict):
        return ValidationResult(
            valid=False,
            issues=(
                _issue(
                    "INVALID_APPLICATION_STATE",
                    ("evidence",),
                    "Application state is invalid.",
                    "Provide an evidence dictionary.",
                ),
            ),
        )

    issues: list[ValidationIssue] = []
    for field in FIELD_DEFINITIONS:
        entry = evidence.get(field) or {}
        if not isinstance(entry, dict):
            entry = {}
        status = entry.get("status", "missing")
        value = _clean_value(entry.get("value"))

        if value is None or status in {"missing", "unverified", "contradictory"}:
            if field in REQUIRED_FIELDS:
                issues.append(
                    _issue(
                        f"REQUIRED_{field.upper()}",
                        (field,),
                        f"{field}: required field is missing or incomplete",
                        f"Establish {FIELD_DEFINITIONS[field].lower()}.",
                    )
                )
            continue

        if field == "mobile_number" and len(re.sub(r"\D", "", value)) < 7:
            issues.append(
                _issue(
                    "INVALID_MOBILE_NUMBER",
                    (field,),
                    f"{field}: mobile number looks invalid",
                    "Confirm the applicant's phone number.",
                )
            )

        if field == "email" and not re.fullmatch(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", value):
            issues.append(
                _issue(
                    "INVALID_EMAIL",
                    (field,),
                    f"{field}: email format is invalid",
                    "Confirm the email address or leave it explicitly missing.",
                )
            )

        if field == "years_in_operation":
            numeric = _numeric_value(value)
            if numeric is None or numeric < 0:
                issues.append(
                    _issue(
                        "INVALID_YEARS_IN_OPERATION",
                        (field,),
                        f"{field}: years in operation must be a non-negative number",
                        "Provide a non-negative number of years.",
                    )
                )

        if field.endswith("_percent"):
            numeric = _numeric_value(value)
            if numeric is None or numeric < 0 or numeric > 100:
                issues.append(
                    _issue(
                        "INVALID_PERCENTAGE",
                        (field,),
                        f"{field}: percent value must be between 0 and 100",
                        "Provide a percentage from 0 to 100.",
                    )
                )

        numeric_fields = (
            field.startswith(("sales_", "employees_", "female_employees_", "youth_employees_"))
            or field
            in {
                "sales_current",
                "employees_current",
                "female_employees_current",
                "youth_employees_current",
                "jobs_to_create",
                "local_raw_material_percentage",
            }
        )
        if numeric_fields:
            numeric = _numeric_value(value)
            if numeric is None or numeric < 0:
                issues.append(
                    _issue(
                        "INVALID_NON_NEGATIVE_NUMBER",
                        (field,),
                        f"{field}: value must be a non-negative number",
                        "Provide a non-negative numeric value.",
                    )
                )

    issues.extend(
        _issue(
            contradiction.code,
            contradiction.fields,
            contradiction.message,
            contradiction.resolution,
        )
        for contradiction in detect_contradictions(evidence)
    )
    return ValidationResult(valid=not issues, issues=tuple(issues))
