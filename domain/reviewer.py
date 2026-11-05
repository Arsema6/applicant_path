"""Deterministic reviewer workflow for eligibility, scoring, and ranking."""

from dataclasses import dataclass
from typing import Any, Callable, Iterable, Literal

from domain.application_state import ApplicationState
from domain.contradictions import Contradiction, detect_contradictions
from domain.eligibility import EligibilityIssue, evaluate_eligibility


Recommendation = Literal["shortlist", "review", "reject"]


@dataclass(frozen=True)
class CriterionScore:
    name: str
    score: float
    maximum: float
    reason: str
    evidence_fields: tuple[str, ...]


@dataclass(frozen=True)
class GridVariant:
    name: str
    criteria: tuple["Criterion", ...]

    @property
    def maximum_score(self) -> float:
        return sum(criterion.maximum for criterion in self.criteria)


@dataclass(frozen=True)
class Criterion:
    name: str
    maximum: float
    evaluate: Callable[[dict[str, Any]], CriterionScore]


@dataclass(frozen=True)
class Exclusion:
    code: str
    message: str
    fields: tuple[str, ...]


@dataclass(frozen=True)
class ReviewResult:
    application_id: str
    variant: str
    eligible: bool
    total_score: float
    maximum_score: float
    criterion_scores: tuple[CriterionScore, ...]
    exclusions: tuple[Exclusion, ...]
    contradictions: tuple[Contradiction, ...]
    open_questions: tuple[str, ...]
    recommendation: Recommendation
    justification: str


@dataclass(frozen=True)
class BatchReview:
    results: tuple[ReviewResult, ...]

    @property
    def shortlist(self) -> tuple[ReviewResult, ...]:
        return tuple(result for result in self.results if result.recommendation == "shortlist")


def _value(evidence: dict[str, Any], field: str) -> Any:
    entry = evidence.get(field)
    return entry.get("value") if isinstance(entry, dict) else None


def _number(evidence: dict[str, Any], field: str) -> float | None:
    value = _value(evidence, field)
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _established(evidence: dict[str, Any], field: str) -> bool:
    entry = evidence.get(field)
    return (
        isinstance(entry, dict)
        and entry.get("status") == "established"
        and entry.get("value") not in (None, "")
    )


def _presence_criterion(
    name: str,
    maximum: float,
    fields: tuple[str, ...],
    reason: str,
) -> Criterion:
    def evaluate(evidence: dict[str, Any]) -> CriterionScore:
        established = tuple(field for field in fields if _established(evidence, field))
        score = maximum * len(established) / len(fields)
        if score == maximum:
            explanation = reason
        else:
            explanation = (
                f"{reason} Evidence is established for {len(established)} "
                f"of {len(fields)} supporting fields."
            )
        return CriterionScore(name, score, maximum, explanation, established)

    return Criterion(name, maximum, evaluate)


def _women_employment(evidence: dict[str, Any]) -> CriterionScore:
    total = _number(evidence, "employees_current")
    women = _number(evidence, "female_employees_current")
    fields = ("employees_current", "female_employees_current")
    if total is None or women is None or total <= 0:
        return CriterionScore(
            "Women employment", 0, 20,
            "Women employment cannot be scored from established current counts.",
            (),
        )
    ratio = min(max(women / total, 0), 1)
    return CriterionScore(
        "Women employment",
        round(20 * ratio, 2),
        20,
        f"Women represent {women:g} of {total:g} established current employees.",
        fields,
    )


def _growth_potential(evidence: dict[str, Any]) -> CriterionScore:
    sales = [_number(evidence, f"sales_{year}") for year in range(2022, 2027)]
    established_sales = [value for value in sales if value is not None]
    fields = tuple(f"sales_{year}" for year in range(2022, 2027) if _number(evidence, f"sales_{year}") is not None)
    if len(established_sales) < 2:
        return CriterionScore(
            "Growth potential", 0, 25,
            "Growth cannot be scored because fewer than two annual sales values are established.",
            fields,
        )
    increasing_steps = sum(
        current >= previous
        for previous, current in zip(established_sales, established_sales[1:])
    )
    score = 25 * increasing_steps / (len(established_sales) - 1)
    return CriterionScore(
        "Growth potential",
        round(score, 2),
        25,
        f"{increasing_steps} of {len(established_sales) - 1} observed sales periods are non-decreasing.",
        fields,
    )


DEFAULT_VARIANTS = (
    GridVariant(
        "women_led_sme",
        (
            Criterion("Women employment", 20, _women_employment),
            _presence_criterion(
                "Business viability", 25,
                ("company_overview", "market_overview", "products_services"),
                "The application describes the business, market, and products/services.",
            ),
            _presence_criterion(
                "Funding readiness", 25,
                ("problems_to_address", "expected_results", "requested_equipment"),
                "The requested intervention and expected results are documented.",
            ),
            _presence_criterion(
                "Impact", 30,
                ("social_environmental_impact", "job_creation", "occupational_safety_health"),
                "The application documents social impact, jobs, and safety practices.",
            ),
        ),
    ),
    GridVariant(
        "growth_sme",
        (
            Criterion("Growth potential", 25, _growth_potential),
            _presence_criterion(
                "Business viability", 25,
                ("company_overview", "market_overview", "products_services"),
                "The application describes the business, market, and products/services.",
            ),
            _presence_criterion(
                "Funding readiness", 25,
                ("problems_to_address", "expected_results", "requested_equipment"),
                "The requested intervention and expected results are documented.",
            ),
            _presence_criterion(
                "Impact", 25,
                ("social_environmental_impact", "job_creation", "occupational_safety_health"),
                "The application documents social impact, jobs, and safety practices.",
            ),
        ),
    ),
)


def _select_variant(evidence: dict[str, Any], variants: tuple[GridVariant, ...]) -> GridVariant:
    women_owned = _number(evidence, "women_ownership_percent")
    for variant in variants:
        if variant.name == "women_led_sme" and women_owned is not None and women_owned >= 51:
            return variant
    return next((variant for variant in variants if variant.name == "growth_sme"), variants[0])


def _exclusions(
    evidence: dict[str, Any],
    eligibility_issues: tuple[EligibilityIssue, ...],
    contradictions: tuple[Contradiction, ...],
) -> tuple[Exclusion, ...]:
    exclusions = [
        Exclusion(issue.code, issue.message, issue.fields)
        for issue in eligibility_issues
    ]
    exclusions.extend(
        Exclusion(item.code, item.message, item.fields)
        for item in contradictions
        if item.severity == "high"
    )
    return tuple(exclusions)


def _open_questions(
    evidence: dict[str, Any],
    contradictions: tuple[Contradiction, ...],
) -> tuple[str, ...]:
    questions = [
        f"Confirm {field.replace('_', ' ')}."
        for field, entry in evidence.items()
        if isinstance(entry, dict)
        and entry.get("status") in {"missing", "unverified", "contradictory"}
    ]
    questions.extend(item.resolution for item in contradictions)
    return tuple(dict.fromkeys(questions))


def review_application(
    application_id: str,
    evidence: dict[str, Any] | ApplicationState,
    variants: tuple[GridVariant, ...] = DEFAULT_VARIANTS,
) -> ReviewResult:
    """Evaluate one application using deterministic rules and a configured grid."""

    if isinstance(evidence, ApplicationState):
        evidence = evidence.evidence
    if not isinstance(evidence, dict):
        raise TypeError("evidence must be a dictionary or ApplicationState")
    if not variants:
        raise ValueError("At least one scoring grid variant is required")

    eligibility = evaluate_eligibility(evidence)
    contradictions = tuple(detect_contradictions(evidence))
    variant = _select_variant(evidence, variants)
    scores = tuple(criterion.evaluate(evidence) for criterion in variant.criteria)
    total_score = round(sum(item.score for item in scores), 2)
    exclusions = _exclusions(evidence, eligibility.issues, contradictions)
    eligible = eligibility.eligible and not exclusions

    if not eligible:
        recommendation: Recommendation = "reject"
    elif total_score >= variant.maximum_score * 0.7:
        recommendation = "shortlist"
    else:
        recommendation = "review"

    evidence_fields = tuple(
        field for score in scores for field in score.evidence_fields
    )
    if recommendation == "shortlist":
        justification = (
            f"{variant.name} score {total_score:g}/{variant.maximum_score:g}. "
            f"The application meets the eligibility gate and has established "
            f"evidence across {len(set(evidence_fields))} scoring fields."
        )
    elif exclusions:
        justification = f"Not recommended because {exclusions[0].message}"
    else:
        justification = (
            f"{variant.name} score {total_score:g}/{variant.maximum_score:g}. "
            "Additional evidence is needed before shortlisting."
        )

    return ReviewResult(
        application_id=application_id,
        variant=variant.name,
        eligible=eligible,
        total_score=total_score,
        maximum_score=variant.maximum_score,
        criterion_scores=scores,
        exclusions=exclusions,
        contradictions=contradictions,
        open_questions=_open_questions(evidence, contradictions),
        recommendation=recommendation,
        justification=justification,
    )


def review_batch(
    applications: Iterable[tuple[str, dict[str, Any] | ApplicationState]],
    variants: tuple[GridVariant, ...] = DEFAULT_VARIANTS,
) -> BatchReview:
    """Review and rank a batch, placing eligible highest scores first."""

    results = [
        review_application(application_id, evidence, variants)
        for application_id, evidence in applications
    ]
    results.sort(
        key=lambda result: (
            result.recommendation == "shortlist",
            result.eligible,
            result.total_score / result.maximum_score if result.maximum_score else 0,
        ),
        reverse=True,
    )
    return BatchReview(tuple(results))
