"""Repository seam for application persistence implementations."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from domain.application_state import ApplicationState
from domain.auth import User
from domain.reviewer import ReviewResult


@dataclass(frozen=True)
class ApplicationSummary:
    application_id: str
    status: str
    owner_id: str | None
    organization_id: str | None
    updated_at: str
    latest_review_recommendation: str | None
    latest_review_score: float | None
    latest_review_maximum: float | None


@runtime_checkable
class ApplicationRepository(Protocol):
    def list_application_summaries(
        self,
        *,
        organization_id: str | None = None,
        owner_id: str | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> list[ApplicationSummary]:
        """List application metadata with optional organization, owner, and status filters."""

    def create_user(
        self,
        user_id: str,
        username: str,
        password: str,
        organization_id: str,
        role: str = "applicant",
    ) -> User:
        """Create and persist one user."""

    def authenticate_user(self, username: str, password: str) -> User | None:
        """Return a user for valid credentials."""

    def get_user_by_username(self, username: str) -> User | None:
        """Return one user by username."""

    def save_application(
        self,
        application_id: str,
        state: ApplicationState,
        actor: str = "system",
        owner_id: str | None = None,
        organization_id: str | None = None,
    ) -> None:
        """Persist one application state snapshot and its pending events."""

    def get_application(self, application_id: str) -> ApplicationState | None:
        """Load one application state snapshot."""

    def get_application_access(self, application_id: str) -> tuple[str | None, str | None] | None:
        """Return access metadata for one application."""

    def record_event(
        self,
        application_id: str,
        event_type: str,
        actor: str,
        fields: tuple[str, ...] = (),
        details: dict[str, Any] | None = None,
    ) -> None:
        """Append one explicit event."""

    def list_events(self, application_id: str) -> list[Any]:
        """List append-only events for one application."""

    def save_review(self, result: ReviewResult, actor: str = "reviewer") -> None:
        """Persist one review snapshot."""

    def list_reviews(self, application_id: str) -> list[dict[str, Any]]:
        """List saved review snapshots for one application."""
