"""SQLite persistence and audit history for applications and reviews."""

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from domain.application_state import ApplicationState, StateEvent
from domain.reviewer import BatchReview, ReviewResult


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
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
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

    def save_application(
        self,
        application_id: str,
        state: ApplicationState,
        actor: str = "system",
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
                    (application_id, status, evidence_json, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (application_id, state.status, evidence_json, timestamp, timestamp),
                )
            else:
                connection.execute(
                    """
                    UPDATE applications
                    SET status = ?, evidence_json = ?, updated_at = ?
                    WHERE application_id = ?
                    """,
                    (state.status, evidence_json, timestamp, application_id),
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
