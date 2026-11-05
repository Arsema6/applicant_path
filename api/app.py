"""FastAPI interface over the domain workflow and SQLite repository."""

import os
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from domain.application_state import (
    ApplicationState,
    ingest_evidence,
    record_follow_up_answer,
    refresh_status,
)
from domain.persistence import SQLiteApplicationRepository
from domain.reviewer import review_application


class EvidenceRequest(BaseModel):
    evidence: dict[str, dict[str, Any]]
    actor: str = Field(default="applicant", min_length=1, max_length=100)
    source: str | None = Field(default=None, max_length=100)


class FollowUpRequest(BaseModel):
    field: str = Field(min_length=1)
    value: Any
    actor: str = Field(default="applicant", min_length=1, max_length=100)
    source: str = Field(default="follow_up", min_length=1, max_length=100)


def create_app(repository: SQLiteApplicationRepository | None = None) -> FastAPI:
    repository = repository or SQLiteApplicationRepository(
        os.getenv("APPLICATION_DATABASE_PATH", "applications.sqlite3")
    )
    app = FastAPI(
        title="Impact Application AI",
        version="1.0.0",
        description="Evidence-grounded funding intake and reviewer workflow.",
    )
    app.state.repository = repository

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/applications/{application_id}", status_code=201)
    def create_or_update_application(
        application_id: str,
        request: EvidenceRequest,
    ) -> dict[str, Any]:
        state = repository.get_application(application_id) or ApplicationState()
        ingest_evidence(state, request.evidence, request.source)
        refresh_status(state)
        repository.save_application(application_id, state, request.actor)
        return _application_response(application_id, state)

    @app.get("/applications/{application_id}")
    def get_application(application_id: str) -> dict[str, Any]:
        state = repository.get_application(application_id)
        if state is None:
            raise HTTPException(status_code=404, detail="Application not found")
        return _application_response(application_id, state)

    @app.post("/applications/{application_id}/follow-ups")
    def answer_follow_up(
        application_id: str,
        request: FollowUpRequest,
    ) -> dict[str, Any]:
        state = repository.get_application(application_id)
        if state is None:
            raise HTTPException(status_code=404, detail="Application not found")
        try:
            record_follow_up_answer(state, request.field, request.value, request.source)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        refresh_status(state)
        repository.save_application(application_id, state, request.actor)
        return _application_response(application_id, state)

    @app.post("/applications/{application_id}/review")
    def review(application_id: str) -> dict[str, Any]:
        state = repository.get_application(application_id)
        if state is None:
            raise HTTPException(status_code=404, detail="Application not found")
        result = review_application(application_id, state)
        repository.save_review(result)
        return _to_json(result)

    @app.get("/applications/{application_id}/events")
    def events(application_id: str) -> dict[str, Any]:
        if repository.get_application(application_id) is None:
            raise HTTPException(status_code=404, detail="Application not found")
        return {"events": [_to_json(event) for event in repository.list_events(application_id)]}

    @app.get("/applications/{application_id}/reviews")
    def reviews(application_id: str) -> dict[str, Any]:
        if repository.get_application(application_id) is None:
            raise HTTPException(status_code=404, detail="Application not found")
        return {"reviews": repository.list_reviews(application_id)}

    return app


def _application_response(application_id: str, state: ApplicationState) -> dict[str, Any]:
    return {
        "application_id": application_id,
        "status": state.status,
        "evidence": state.evidence,
    }


def _to_json(value: Any) -> Any:
    if hasattr(value, "__dataclass_fields__"):
        return {
            key: _to_json(item)
            for key, item in value.__dict__.items()
        }
    if isinstance(value, tuple):
        return [_to_json(item) for item in value]
    if isinstance(value, list):
        return [_to_json(item) for item in value]
    if isinstance(value, dict):
        return {key: _to_json(item) for key, item in value.items()}
    return value


app = create_app()
