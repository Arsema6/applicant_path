"""FastAPI interface over the domain workflow and SQLite repository."""

import os
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from domain.application_state import (
    ApplicationState,
    ingest_evidence,
    record_follow_up_answer,
    refresh_status,
)
from domain.auth import User, create_access_token, decode_access_token, default_jwt_secret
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


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1)


security = HTTPBearer(auto_error=False)


def create_app(
    repository: SQLiteApplicationRepository | None = None,
    jwt_secret: str | None = None,
) -> FastAPI:
    repository = repository or SQLiteApplicationRepository(
        os.getenv("APPLICATION_DATABASE_PATH", "applications.sqlite3")
    )
    app = FastAPI(
        title="Impact Application AI",
        version="1.0.0",
        description="Evidence-grounded funding intake and reviewer workflow.",
    )
    app.state.repository = repository
    app.state.jwt_secret = jwt_secret or os.getenv("JWT_SECRET_KEY")

    def current_user(
        credentials: HTTPAuthorizationCredentials | None = Depends(security),
    ) -> User:
        if credentials is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required",
            )
        try:
            claims = decode_access_token(credentials.credentials, app.state.jwt_secret)
            return User(
                claims["sub"],
                claims["username"],
                claims["organization_id"],
                claims["role"],
            )
        except (ValueError, KeyError, TypeError):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired access token",
            )

    def require_role(*roles: str):
        def dependency(user: User = Depends(current_user)) -> User:
            if user.role not in roles:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Insufficient permissions",
                )
            return user

        return dependency

    def can_access(application_id: str, user: User) -> None:
        access = repository.get_application_access(application_id)
        if access is None:
            raise HTTPException(status_code=404, detail="Application not found")
        owner_id, organization_id = access
        if user.role == "admin":
            return
        if user.role == "reviewer" and organization_id == user.organization_id:
            return
        if user.user_id == owner_id:
            return
        raise HTTPException(status_code=403, detail="Application access denied")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/auth/login")
    def login(request: LoginRequest) -> dict[str, Any]:
        if not app.state.jwt_secret:
            raise HTTPException(status_code=503, detail="Authentication is not configured")
        user = repository.authenticate_user(request.username, request.password)
        if user is None:
            raise HTTPException(status_code=401, detail="Invalid username or password")
        return {
            "access_token": create_access_token(user, app.state.jwt_secret),
            "token_type": "bearer",
            "user": _to_json(user),
        }

    @app.post("/applications/{application_id}", status_code=201)
    def create_or_update_application(
        application_id: str,
        request: EvidenceRequest,
        user: User = Depends(require_role("applicant", "reviewer", "admin")),
    ) -> dict[str, Any]:
        if user.role == "reviewer":
            existing_access = repository.get_application_access(application_id)
            if existing_access is not None and existing_access[1] != user.organization_id:
                raise HTTPException(status_code=403, detail="Application access denied")
        state = repository.get_application(application_id) or ApplicationState()
        ingest_evidence(state, request.evidence, request.source)
        refresh_status(state)
        repository.save_application(
            application_id,
            state,
            user.username,
            owner_id=user.user_id if user.role == "applicant" else None,
            organization_id=user.organization_id,
        )
        return _application_response(application_id, state)

    @app.get("/applications/{application_id}")
    def get_application(
        application_id: str,
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        can_access(application_id, user)
        state = repository.get_application(application_id)
        if state is None:
            raise HTTPException(status_code=404, detail="Application not found")
        return _application_response(application_id, state)

    @app.post("/applications/{application_id}/follow-ups")
    def answer_follow_up(
        application_id: str,
        request: FollowUpRequest,
        user: User = Depends(require_role("applicant", "reviewer", "admin")),
    ) -> dict[str, Any]:
        can_access(application_id, user)
        state = repository.get_application(application_id)
        if state is None:
            raise HTTPException(status_code=404, detail="Application not found")
        try:
            record_follow_up_answer(state, request.field, request.value, request.source)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        refresh_status(state)
        repository.save_application(application_id, state, user.username)
        return _application_response(application_id, state)

    @app.post("/applications/{application_id}/review")
    def review(
        application_id: str,
        user: User = Depends(require_role("reviewer", "admin")),
    ) -> dict[str, Any]:
        can_access(application_id, user)
        state = repository.get_application(application_id)
        if state is None:
            raise HTTPException(status_code=404, detail="Application not found")
        result = review_application(application_id, state)
        repository.save_review(result, actor=user.username)
        return _to_json(result)

    @app.get("/applications/{application_id}/events")
    def events(
        application_id: str,
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        can_access(application_id, user)
        return {"events": [_to_json(event) for event in repository.list_events(application_id)]}

    @app.get("/applications/{application_id}/reviews")
    def reviews(
        application_id: str,
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        can_access(application_id, user)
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
