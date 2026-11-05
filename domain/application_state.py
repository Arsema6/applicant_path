"""Application workflow state independent of Streamlit and model providers."""

from dataclasses import dataclass, field
from typing import Any, Literal

from domain.validation import ValidationResult, validate_application
from models.field_definitions import FIELD_DEFINITIONS


ApplicationStatus = Literal[
    "draft",
    "evidence_received",
    "needs_follow_up",
    "ready_for_review",
]


@dataclass(frozen=True)
class StateEvent:
    event_type: str
    fields: tuple[str, ...] = ()
    source: str | None = None


@dataclass
class ApplicationState:
    """Mutable workflow state with an immutable event history."""

    evidence: dict[str, dict[str, Any]] = field(default_factory=dict)
    status: ApplicationStatus = "draft"
    events: list[StateEvent] = field(default_factory=list)

    def __post_init__(self) -> None:
        for field_name in FIELD_DEFINITIONS:
            self.evidence.setdefault(
                field_name,
                {
                    "value": None,
                    "status": "missing",
                    "source": None,
                    "confidence": 0.0,
                    "note": "Field is not established yet.",
                },
            )

    def record(self, event_type: str, fields: tuple[str, ...] = (), source: str | None = None) -> None:
        self.events.append(StateEvent(event_type, fields, source))


def create_application() -> ApplicationState:
    """Create a new application in the draft state."""

    return ApplicationState()


def ingest_evidence(
    state: ApplicationState,
    extracted_evidence: dict[str, dict[str, Any]],
    source: str | None = None,
) -> ApplicationState:
    """Merge extracted evidence without silently replacing established values."""

    if not isinstance(extracted_evidence, dict):
        raise TypeError("extracted_evidence must be a dictionary")

    changed_fields: list[str] = []
    for field_name, incoming in extracted_evidence.items():
        if field_name not in FIELD_DEFINITIONS or not isinstance(incoming, dict):
            continue
        incoming_value = incoming.get("value")
        if incoming_value in (None, ""):
            continue

        current = state.evidence[field_name]
        if current.get("status") == "established" and current.get("value") != incoming_value:
            state.evidence[field_name] = {
                **incoming,
                "status": "contradictory",
                "source": source or incoming.get("source"),
                "note": (
                    f"New evidence ('{incoming_value}') conflicts with earlier "
                    f"evidence ('{current.get('value')}')."
                ),
            }
        else:
            state.evidence[field_name] = {
                **incoming,
                "source": source or incoming.get("source"),
            }
        changed_fields.append(field_name)

    if changed_fields:
        state.status = "evidence_received"
        state.record("evidence_ingested", tuple(changed_fields), source)
    return state


def find_gaps(state: ApplicationState) -> list[dict[str, Any]]:
    """Return fields that need evidence before review."""

    gaps: list[dict[str, Any]] = []
    for field_name, entry in state.evidence.items():
        if entry.get("status") in {"missing", "unverified", "contradictory"}:
            gaps.append(
                {
                    "field": field_name,
                    "description": FIELD_DEFINITIONS[field_name],
                    **entry,
                }
            )
    return gaps


def record_follow_up_answer(
    state: ApplicationState,
    field_name: str,
    value: Any,
    source: str = "follow_up",
) -> ApplicationState:
    """Record one applicant answer and preserve conflicts for later review."""

    if field_name not in FIELD_DEFINITIONS:
        raise ValueError(f"Unknown application field: {field_name}")
    if value in (None, ""):
        raise ValueError("A follow-up answer must contain a value")

    current = state.evidence[field_name]
    if current.get("status") == "established" and current.get("value") != value:
        state.evidence[field_name] = {
            "value": value,
            "status": "contradictory",
            "source": source,
            "confidence": 0.55,
            "note": (
                f"Follow-up answer ('{value}') conflicts with earlier "
                f"evidence ('{current.get('value')}')."
            ),
        }
    else:
        state.evidence[field_name] = {
            "value": value,
            "status": "established",
            "source": source,
            "confidence": 0.95,
            "note": "Confirmed by follow-up answer.",
        }

    state.status = "evidence_received"
    state.record("follow_up_answered", (field_name,), source)
    return state


def validate_application_state(state: ApplicationState) -> ValidationResult:
    """Validate the current state without changing it."""

    return validate_application(state.evidence)


def refresh_status(state: ApplicationState) -> ApplicationState:
    """Recalculate workflow status from gaps and validation results."""

    if not state.evidence:
        state.status = "draft"
        return state

    gaps = find_gaps(state)
    validation = validate_application_state(state)
    state.status = "needs_follow_up" if gaps or not validation.valid else "ready_for_review"
    state.record("status_refreshed")
    return state
