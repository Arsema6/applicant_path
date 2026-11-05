from datetime import datetime
from decimal import Decimal
from typing import Any, Optional, Literal

from pydantic import BaseModel, Field, field_validator


Status = Literal[
    "established",
    "unverified",
    "missing",
    "contradictory"
]


class EvidenceCitation(BaseModel):
    """Location in an input artifact that supports an extracted value."""

    source_type: str
    source_id: Optional[str] = None
    excerpt: Optional[str] = None
    page_number: Optional[int] = Field(default=None, ge=1)
    bounding_box: Optional[tuple[float, float, float, float]] = None
    recorded_at: Optional[datetime] = None

    @field_validator("bounding_box")
    @classmethod
    def validate_bounding_box(
        cls,
        value: Optional[tuple[float, float, float, float]],
    ) -> Optional[tuple[float, float, float, float]]:
        if value is not None and any(coordinate < 0 or coordinate > 1 for coordinate in value):
            raise ValueError("bounding_box coordinates must be between 0 and 1")
        return value


class EvidenceField(BaseModel):
    value: Optional[Any] = None
    status: Status = "missing"
    source: Optional[str] = None
    confidence: Optional[float] = Field(default=None, ge=0, le=1)
    note: Optional[str] = None
    citation: Optional[EvidenceCitation] = None


class CountEvidence(EvidenceField):
    """Evidence whose value is a non-negative whole-number count."""

    value: Optional[int] = Field(default=None, ge=0)


class PercentageEvidence(EvidenceField):
    """Evidence whose value is a percentage from 0 to 100."""

    value: Optional[Decimal] = Field(default=None, ge=0, le=100)


class MoneyEvidence(EvidenceField):
    """Evidence whose value is a non-negative amount in ETB."""

    value: Optional[Decimal] = Field(default=None, ge=0)


class YearsEvidence(EvidenceField):
    """Evidence whose value is a non-negative number of years."""

    value: Optional[Decimal] = Field(default=None, ge=0)


class ProductService(BaseModel):
    product_service: EvidenceField
    market_served: EvidenceField
    distribution_channel: EvidenceField


class ManagementMember(BaseModel):
    name: EvidenceField
    position: EvidenceField
    gender: EvidenceField


class Equipment(BaseModel):
    description: EvidenceField
    quantity: CountEvidence
    estimated_total_price_etb: MoneyEvidence
    purpose: EvidenceField


class ConsultantRequest(BaseModel):
    problem_description: EvidenceField
    technical_expertise: EvidenceField


class NewJob(BaseModel):
    position: EvidenceField
    number_of_jobs: CountEvidence


class CompanyProfile(BaseModel):
    company_name: EvidenceField
    registration_number: EvidenceField
    address: EvidenceField
    mobile_number: EvidenceField
    email: EvidenceField
    business_organization: EvidenceField
    years_in_operation: YearsEvidence
    business_type: EvidenceField
    women_ownership_percent: PercentageEvidence
    men_ownership_percent: PercentageEvidence


class GrowthIndicators(BaseModel):
    sales_2022: MoneyEvidence
    sales_2023: MoneyEvidence
    sales_2024: MoneyEvidence
    sales_2025: MoneyEvidence
    sales_2026: MoneyEvidence

    employees_2022: CountEvidence
    employees_2023: CountEvidence
    employees_2024: CountEvidence
    employees_2025: CountEvidence
    employees_2026: CountEvidence

    female_employees_2022: CountEvidence
    female_employees_2023: CountEvidence
    female_employees_2024: CountEvidence
    female_employees_2025: CountEvidence
    female_employees_2026: CountEvidence

    youth_employees_2022: CountEvidence
    youth_employees_2023: CountEvidence
    youth_employees_2024: CountEvidence
    youth_employees_2025: CountEvidence
    youth_employees_2026: CountEvidence


class Application(BaseModel):

    # 1.1
    company_profile: CompanyProfile

    # 1.2
    company_overview: EvidenceField
    growth_indicators: GrowthIndicators

    # 1.3
    motivation_to_apply: EvidenceField
    personal_involvement: EvidenceField

    # 1.4
    short_term_goals: EvidenceField
    long_term_goals: EvidenceField

    # 1.5
    market_overview: EvidenceField
    target_customers: EvidenceField
    geographies_served: EvidenceField
    competitive_advantage: EvidenceField
    market_challenges: EvidenceField

    # 1.6
    products_services: list[ProductService] = Field(
        default_factory=list
    )
    product_service_uniqueness: EvidenceField

    # 1.7
    local_raw_material_percentage: PercentageEvidence

    # 1.8
    management_team: list[ManagementMember] = Field(
        default_factory=list
    )
    organogram: EvidenceField

    # 2.1
    problems_to_address: EvidenceField

    # 2.2
    equipment: list[Equipment] = Field(
        default_factory=list
    )

    # 2.3
    consultants: list[ConsultantRequest] = Field(
        default_factory=list
    )

    # 2.4
    expected_results: EvidenceField
    priority_areas: list[EvidenceField] = Field(
        default_factory=list
    )

    # 2.5
    job_creation: EvidenceField
    new_jobs: list[NewJob] = Field(
        default_factory=list
    )

    # 2.6
    social_environmental_impact: EvidenceField

    # 2.7
    occupational_safety_health: EvidenceField