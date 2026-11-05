"""Seed evaluation fixtures for multilingual intake and reviewer checks."""

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class EvaluationFixture:
    fixture_id: str
    language: str
    evidence: dict[str, dict[str, Any]]
    expected_fields: dict[str, Any]
    expected_contradictions: tuple[str, ...] = ()
    expected_recommendation: str | None = None


def default_fixtures() -> tuple[EvaluationFixture, ...]:
    return (
        EvaluationFixture(
            fixture_id="voice-amharic-spice-mill",
            language="amharic",
            evidence={
                "company_name": {"value": "Almaz Spice Mill", "status": "established"},
                "registration_number": {"value": "12345/2020", "status": "established"},
                "address": {"value": "Bekoji Tera", "status": "established"},
                "business_type": {"value": "Spice milling", "status": "established"},
                "employees_current": {"value": 8, "status": "established"},
                "female_employees_current": {"value": 6, "status": "established"},
                "women_ownership_percent": {"value": 60, "status": "established"},
                "men_ownership_percent": {"value": 40, "status": "established"},
                "company_overview": {"value": "Spice milling and packaging", "status": "established"},
                "market_overview": {"value": "Local retailers and open market", "status": "established"},
                "products_services": {"value": "Berbere and mitmita packs", "status": "established"},
                "problems_to_address": {"value": "Low milling capacity", "status": "established"},
                "expected_results": {"value": "Higher output and more jobs", "status": "established"},
                "requested_equipment": {"value": "Industrial grinder", "status": "established"},
                "social_environmental_impact": {"value": "Local sourcing and women jobs", "status": "established"},
                "job_creation": {"value": "3 new jobs", "status": "established"},
                "occupational_safety_health": {"value": "Protective equipment and training", "status": "established"},
            },
            expected_fields={
                "company_name": "Almaz Spice Mill",
                "registration_number": "12345/2020",
                "employees_current": 8,
                "female_employees_current": 6,
            },
            expected_recommendation="shortlist",
        ),
        EvaluationFixture(
            fixture_id="voice-oromo-employee-contradiction",
            language="oromo",
            evidence={
                "company_name": {"value": "Nahom Repair", "status": "established"},
                "registration_number": {"value": "99887/2021", "status": "established"},
                "address": {"value": "Addis Ababa", "status": "established"},
                "business_type": {"value": "Electronics repair", "status": "established"},
                "employees_current": {"value": 2, "status": "established"},
                "female_employees_current": {"value": 4, "status": "established"},
                "women_ownership_percent": {"value": 20, "status": "established"},
                "men_ownership_percent": {"value": 80, "status": "established"},
                "company_overview": {"value": "Board-level repair shop", "status": "established"},
                "market_overview": {"value": "Urban consumer electronics", "status": "established"},
                "products_services": {"value": "Repair and diagnostics", "status": "established"},
                "problems_to_address": {"value": "Needs rework station", "status": "established"},
                "expected_results": {"value": "Faster turnaround", "status": "established"},
                "requested_equipment": {"value": "Rework station", "status": "established"},
                "social_environmental_impact": {"value": "Reduce e-waste", "status": "established"},
                "job_creation": {"value": "1 new technician", "status": "established"},
                "occupational_safety_health": {"value": "Electrical safety checklist", "status": "established"},
            },
            expected_fields={
                "company_name": "Nahom Repair",
                "registration_number": "99887/2021",
                "employees_current": 2,
                "female_employees_current": 4,
            },
            expected_contradictions=("FEMALE_EMPLOYEES_CURRENT_EXCEEDS_TOTAL",),
            expected_recommendation="reject",
        ),
    )
