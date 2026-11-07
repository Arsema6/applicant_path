"""PostgreSQL repository adapter for production deployments."""

from __future__ import annotations

import json
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

import psycopg
from psycopg.rows import dict_row

from domain.application_state import ApplicationState
from domain.auth import User, hash_password, verify_password
from domain.persistence import AuditEvent
from domain.repository import ApplicationSummary
from domain.reviewer import ReviewResult


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _json(value: Any) -> Any:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError) as error:
        raise ValueError(f"Value cannot be persisted as JSON: {error}") from error


class PostgresApplicationRepository:
    """ApplicationRepository adapter backed by PostgreSQL and explicit migrations."""

    def __init__(self, database_url: str, *, migrate: bool = True) -> None:
        if not database_url.strip():
            raise ValueError("database_url must not be empty")
        self.database_url = database_url
        if migrate:
            self.migrate()

    @contextmanager
    def _connect(self) -> Iterator[psycopg.Connection[Any]]:
        connection = psycopg.connect(self.database_url, row_factory=dict_row)
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def migrate(self) -> None:
        migration_path = Path(__file__).parent.parent / "migrations" / "001_initial.sql"
        with self._connect() as connection:
            connection.execute(migration_path.read_text(encoding="utf-8"))

    def create_user(
        self,
        user_id: str,
        username: str,
        password: str,
        organization_id: str,
        role: str = "applicant",
    ) -> User:
        if role not in {"applicant", "reviewer", "admin"}:
            raise ValueError("Unsupported user role")
        try:
            with self._connect() as connection:
                connection.execute(
                    """
                    INSERT INTO users
                    (user_id, username, password_hash, organization_id, role, created_at)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (user_id, username, hash_password(password), organization_id, role, _now()),
                )
        except psycopg.errors.UniqueViolation as error:
            raise ValueError("Username or user ID already exists") from error
        return User(user_id, username, organization_id, role)

    def authenticate_user(self, username: str, password: str) -> User | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT user_id, username, password_hash, organization_id, role
                FROM users WHERE username = %s
                """,
                (username,),
            ).fetchone()
        if row is None or not verify_password(password, row["password_hash"]):
            return None
        return User(row["user_id"], row["username"], row["organization_id"], row["role"])

    def get_user_by_username(self, username: str) -> User | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT user_id, username, organization_id, role FROM users WHERE username = %s",
                (username,),
            ).fetchone()
        if row is None:
            return None
        return User(row["user_id"], row["username"], row["organization_id"], row["role"])

    def save_application(
        self,
        application_id: str,
        state: ApplicationState,
        actor: str = "system",
        owner_id: str | None = None,
        organization_id: str | None = None,
    ) -> None:
        if not application_id.strip():
            raise ValueError("application_id must not be empty")
        timestamp = _now()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO applications
                (application_id, status, evidence_json, owner_id, organization_id, created_at, updated_at)
                VALUES (%s, %s, %s::jsonb, %s, %s, %s, %s)
                ON CONFLICT (application_id) DO UPDATE SET
                    status = EXCLUDED.status,
                    evidence_json = EXCLUDED.evidence_json,
                    updated_at = EXCLUDED.updated_at,
                    owner_id = COALESCE(applications.owner_id, EXCLUDED.owner_id),
                    organization_id = COALESCE(applications.organization_id, EXCLUDED.organization_id)
                """,
                (
                    application_id,
                    state.status,
                    _json(state.evidence),
                    owner_id,
                    organization_id,
                    timestamp,
                    timestamp,
                ),
            )
            for event in state.events:
                connection.execute(
                    """
                    INSERT INTO application_events
                    (application_id, event_type, actor, fields_json, details_json, created_at)
                    VALUES (%s, %s, %s, %s::jsonb, %s::jsonb, %s)
                    """,
                    (
                        application_id,
                        event.event_type,
                        actor,
                        _json(event.fields),
                        _json({"source": event.source}),
                        timestamp,
                    ),
                )
            state.events.clear()

    def get_application(self, application_id: str) -> ApplicationState | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT status, evidence_json FROM applications WHERE application_id = %s",
                (application_id,),
            ).fetchone()
        if row is None:
            return None
        return ApplicationState(evidence=row["evidence_json"], status=row["status"])

    def get_application_access(self, application_id: str) -> tuple[str | None, str | None] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT owner_id, organization_id FROM applications WHERE application_id = %s",
                (application_id,),
            ).fetchone()
        if row is None:
            return None
        return row["owner_id"], row["organization_id"]

    def list_application_summaries(
        self,
        *,
        organization_id: str | None = None,
        owner_id: str | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> list[ApplicationSummary]:
        if limit < 1:
            raise ValueError("limit must be positive")
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT
                    a.application_id, a.status, a.owner_id, a.organization_id, a.updated_at,
                    r.result_json ->> 'recommendation' AS latest_review_recommendation,
                    (r.result_json ->> 'total_score')::double precision AS latest_review_score,
                    (r.result_json ->> 'maximum_score')::double precision AS latest_review_maximum
                FROM applications a
                LEFT JOIN LATERAL (
                    SELECT result_json
                    FROM reviews
                    WHERE application_id = a.application_id
                    ORDER BY review_id DESC
                    LIMIT 1
                ) r ON TRUE
                WHERE (%s IS NULL OR a.organization_id = %s)
                  AND (%s IS NULL OR a.owner_id = %s)
                  AND (%s IS NULL OR a.status = %s)
                ORDER BY a.updated_at DESC
                LIMIT %s
                """,
                (
                    organization_id,
                    organization_id,
                    owner_id,
                    owner_id,
                    status,
                    status,
                    limit,
                ),
            ).fetchall()
        return [
            ApplicationSummary(
                application_id=row["application_id"],
                status=row["status"],
                owner_id=row["owner_id"],
                organization_id=row["organization_id"],
                updated_at=row["updated_at"].isoformat(),
                latest_review_recommendation=row["latest_review_recommendation"],
                latest_review_score=row["latest_review_score"],
                latest_review_maximum=row["latest_review_maximum"],
            )
            for row in rows
        ]

    def record_event(
        self,
        application_id: str,
        event_type: str,
        actor: str,
        fields: tuple[str, ...] = (),
        details: dict[str, Any] | None = None,
    ) -> None:
        with self._connect() as connection:
            try:
                connection.execute(
                    """
                    INSERT INTO application_events
                    (application_id, event_type, actor, fields_json, details_json, created_at)
                    VALUES (%s, %s, %s, %s::jsonb, %s::jsonb, %s)
                    """,
                    (application_id, event_type, actor, _json(fields), _json(details or {}), _now()),
                )
            except psycopg.errors.ForeignKeyViolation as error:
                raise ValueError(f"Application does not exist: {application_id}") from error

    def list_events(self, application_id: str) -> list[AuditEvent]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT event_type, actor, fields_json, details_json, created_at
                FROM application_events WHERE application_id = %s ORDER BY event_id
                """,
                (application_id,),
            ).fetchall()
        return [
            AuditEvent(
                application_id=application_id,
                event_type=row["event_type"],
                actor=row["actor"],
                fields=tuple(row["fields_json"]),
                details=row["details_json"],
                created_at=row["created_at"].isoformat(),
            )
            for row in rows
        ]

    def save_review(self, result: ReviewResult, actor: str = "reviewer") -> None:
        timestamp = _now()
        with self._connect() as connection:
            try:
                connection.execute(
                    "INSERT INTO reviews (application_id, result_json, created_at) VALUES (%s, %s::jsonb, %s)",
                    (result.application_id, _json(asdict(result)), timestamp),
                )
                connection.execute(
                    """
                    INSERT INTO application_events
                    (application_id, event_type, actor, fields_json, details_json, created_at)
                    VALUES (%s, 'review_recorded', %s, %s::jsonb, %s::jsonb, %s)
                    """,
                    (
                        result.application_id,
                        actor,
                        _json(tuple(score.name for score in result.criterion_scores)),
                        _json(
                            {
                                "recommendation": result.recommendation,
                                "total_score": result.total_score,
                                "variant": result.variant,
                            }
                        ),
                        timestamp,
                    ),
                )
            except psycopg.errors.ForeignKeyViolation as error:
                raise ValueError(f"Application does not exist: {result.application_id}") from error

    def list_reviews(self, application_id: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT result_json, created_at FROM reviews WHERE application_id = %s ORDER BY review_id",
                (application_id,),
            ).fetchall()
        return [
            {"result": row["result_json"], "created_at": row["created_at"].isoformat()}
            for row in rows
        ]
