"""SQLite persistence and audit history for applications and reviews."""

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from domain.application_state import ApplicationState
from domain.auth import User, hash_password, verify_password
from domain.repository import ApplicationSummary
from domain.reviewer import ReviewResult


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError) as error:
        raise ValueError(f"Value cannot be persisted as JSON: {error}") from error


@dataclass(frozen=True)
class AuditEvent:
    application_id: str
    event_type: str
    actor: str
    fields: tuple[str, ...]
    details: dict[str, Any]
    created_at: str


_SUMMARY_SELECT = """
SELECT
    applications.application_id,
    applications.status,
    applications.owner_id,
    applications.organization_id,
    applications.updated_at,
    latest.recommendation AS latest_review_recommendation,
    latest.total_score AS latest_review_score,
    latest.maximum_score AS latest_review_maximum
FROM applications
LEFT JOIN (
    SELECT
        reviews.application_id,
        json_extract(reviews.result_json, '$.recommendation') AS recommendation,
        json_extract(reviews.result_json, '$.total_score') AS total_score,
        json_extract(reviews.result_json, '$.maximum_score') AS maximum_score
    FROM reviews
    INNER JOIN (
        SELECT application_id, MAX(review_id) AS max_review_id
        FROM reviews
        GROUP BY application_id
    ) latest_review
    ON latest_review.application_id = reviews.application_id
    AND latest_review.max_review_id = reviews.review_id
) latest
ON latest.application_id = applications.application_id
"""

_SUMMARY_QUERY_BY_FILTER = {
    0: _SUMMARY_SELECT + "ORDER BY applications.updated_at DESC LIMIT ?",
    1: _SUMMARY_SELECT + "WHERE applications.organization_id = ? ORDER BY applications.updated_at DESC LIMIT ?",
    2: _SUMMARY_SELECT + "WHERE applications.owner_id = ? ORDER BY applications.updated_at DESC LIMIT ?",
    3: _SUMMARY_SELECT + "WHERE applications.organization_id = ? AND applications.owner_id = ? ORDER BY applications.updated_at DESC LIMIT ?",
    4: _SUMMARY_SELECT + "WHERE applications.status = ? ORDER BY applications.updated_at DESC LIMIT ?",
    5: _SUMMARY_SELECT + "WHERE applications.organization_id = ? AND applications.status = ? ORDER BY applications.updated_at DESC LIMIT ?",
    6: _SUMMARY_SELECT + "WHERE applications.owner_id = ? AND applications.status = ? ORDER BY applications.updated_at DESC LIMIT ?",
    7: _SUMMARY_SELECT + "WHERE applications.organization_id = ? AND applications.owner_id = ? AND applications.status = ? ORDER BY applications.updated_at DESC LIMIT ?",
}


class SQLiteApplicationRepository:
    """Repository for application state, review results, and append-only audit events."""

    def __init__(self, database_path: str | Path = "applications.sqlite3") -> None:
        self.database_path = str(database_path)
        self._initialize()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.database_path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS applications (
                    application_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    evidence_json TEXT NOT NULL,
                    owner_id TEXT,
                    organization_id TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    username TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    organization_id TEXT NOT NULL,
                    role TEXT NOT NULL CHECK (role IN ('applicant', 'reviewer', 'admin')),
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS application_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    application_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    fields_json TEXT NOT NULL,
                    details_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (application_id) REFERENCES applications(application_id)
                );

                CREATE TABLE IF NOT EXISTS reviews (
                    review_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    application_id TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (application_id) REFERENCES applications(application_id)
                );

                CREATE INDEX IF NOT EXISTS idx_application_events_application
                    ON application_events(application_id, event_id);
                CREATE INDEX IF NOT EXISTS idx_reviews_application
                    ON reviews(application_id, review_id);
                """
            )
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(applications)")
            }
            if "owner_id" not in columns:
                connection.execute("ALTER TABLE applications ADD COLUMN owner_id TEXT")
            if "organization_id" not in columns:
                connection.execute("ALTER TABLE applications ADD COLUMN organization_id TEXT")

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
        timestamp = _now()
        try:
            with self._connect() as connection:
                connection.execute(
                    """
                    INSERT INTO users
                    (user_id, username, password_hash, organization_id, role, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        user_id,
                        username,
                        hash_password(password),
                        organization_id,
                        role,
                        timestamp,
                    ),
                )
        except sqlite3.IntegrityError as error:
            raise ValueError("Username or user ID already exists") from error
        return User(user_id, username, organization_id, role)

    def authenticate_user(self, username: str, password: str) -> User | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT user_id, username, password_hash, organization_id, role
                FROM users WHERE username = ?
                """,
                (username,),
            ).fetchone()
        if row is None or not verify_password(password, row["password_hash"]):
            return None
        return User(
            row["user_id"],
            row["username"],
            row["organization_id"],
            row["role"],
        )

    def get_user_by_username(self, username: str) -> User | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT user_id, username, organization_id, role
                FROM users WHERE username = ?
                """,
                (username,),
            ).fetchone()
        if row is None:
            return None
        return User(
            row["user_id"],
            row["username"],
            row["organization_id"],
            row["role"],
        )

    def save_application(
        self,
        application_id: str,
        state: ApplicationState,
        actor: str = "system",
        owner_id: str | None = None,
        organization_id: str | None = None,
    ) -> None:
        """Create or update an application and append its new state events."""

        if not application_id.strip():
            raise ValueError("application_id must not be empty")
        timestamp = _now()
        evidence_json = _json(state.evidence)
        with self._connect() as connection:
            existing = connection.execute(
                "SELECT application_id FROM applications WHERE application_id = ?",
                (application_id,),
            ).fetchone()
            if existing is None:
                connection.execute(
                    """
                    INSERT INTO applications
                    (application_id, status, evidence_json, owner_id, organization_id, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        application_id,
                        state.status,
                        evidence_json,
                        owner_id,
                        organization_id,
                        timestamp,
                        timestamp,
                    ),
                )
            else:
                connection.execute(
                    """
                    UPDATE applications
                    SET status = ?, evidence_json = ?, updated_at = ?,
                        owner_id = COALESCE(owner_id, ?),
                        organization_id = COALESCE(organization_id, ?)
                    WHERE application_id = ?
                    """,
                    (
                        state.status,
                        evidence_json,
                        timestamp,
                        owner_id,
                        organization_id,
                        application_id,
                    ),
                )

            for event in state.events:
                connection.execute(
                    """
                    INSERT INTO application_events
                    (application_id, event_type, actor, fields_json, details_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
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
                """
                SELECT status, evidence_json
                FROM applications
                WHERE application_id = ?
                """,
                (application_id,),
            ).fetchone()
        if row is None:
            return None
        return ApplicationState(
            evidence=json.loads(row["evidence_json"]),
            status=row["status"],
        )

    def get_application_access(self, application_id: str) -> tuple[str | None, str | None] | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT owner_id, organization_id
                FROM applications WHERE application_id = ?
                """,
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
        where_key = 0
        params: list[Any] = []
        if organization_id is not None:
            where_key |= 1
            params.append(organization_id)
        if owner_id is not None:
            where_key |= 2
            params.append(owner_id)
        if status is not None:
            where_key |= 4
            params.append(status)
        params.append(limit)

        with self._connect() as connection:
            query = _SUMMARY_QUERY_BY_FILTER[where_key]
            rows = connection.execute(query, params).fetchall()

        return [
            ApplicationSummary(
                application_id=row["application_id"],
                status=row["status"],
                owner_id=row["owner_id"],
                organization_id=row["organization_id"],
                updated_at=row["updated_at"],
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
        """Append a user or system action to an existing application history."""

        timestamp = _now()
        with self._connect() as connection:
            try:
                connection.execute(
                    """
                    INSERT INTO application_events
                    (application_id, event_type, actor, fields_json, details_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        application_id,
                        event_type,
                        actor,
                        _json(fields),
                        _json(details or {}),
                        timestamp,
                    ),
                )
            except sqlite3.IntegrityError as error:
                raise ValueError(f"Application does not exist: {application_id}") from error

    def list_events(self, application_id: str) -> list[AuditEvent]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT event_type, actor, fields_json, details_json, created_at
                FROM application_events
                WHERE application_id = ?
                ORDER BY event_id
                """,
                (application_id,),
            ).fetchall()
        return [
            AuditEvent(
                application_id=application_id,
                event_type=row["event_type"],
                actor=row["actor"],
                fields=tuple(json.loads(row["fields_json"])),
                details=json.loads(row["details_json"]),
                created_at=row["created_at"],
            )
            for row in rows
        ]

    def save_review(self, result: ReviewResult, actor: str = "reviewer") -> None:
        """Persist a review snapshot and audit the reviewer decision."""

        timestamp = _now()
        with self._connect() as connection:
            try:
                connection.execute(
                    """
                    INSERT INTO reviews (application_id, result_json, created_at)
                    VALUES (?, ?, ?)
                    """,
                    (result.application_id, _json(asdict(result)), timestamp),
                )
                connection.execute(
                    """
                    INSERT INTO application_events
                    (application_id, event_type, actor, fields_json, details_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        result.application_id,
                        "review_recorded",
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
            except sqlite3.IntegrityError as error:
                raise ValueError(
                    f"Application does not exist: {result.application_id}"
                ) from error

    def list_reviews(self, application_id: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT result_json, created_at
                FROM reviews
                WHERE application_id = ?
                ORDER BY review_id
                """,
                (application_id,),
            ).fetchall()
        return [
            {
                "result": json.loads(row["result_json"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]
