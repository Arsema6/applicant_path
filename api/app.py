"""FastAPI interface over the domain workflow and SQLite repository."""

import os
import logging
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from domain.application_state import (
    ApplicationState,
    ingest_evidence,
    record_follow_up_answer,
    refresh_status,
)
from domain.auth import User, create_access_token, decode_access_token
from domain.persistence import SQLiteApplicationRepository
from domain.postgres_persistence import PostgresApplicationRepository
from domain.repository import ApplicationRepository
from domain.reviewer import review_application, review_batch
from domain.storage import EvidenceAsset, EvidenceStorage, LocalEvidenceStorage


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


class CreateUserRequest(BaseModel):
    username: str = Field(min_length=3, max_length=100)
    password: str = Field(min_length=10)
    organization_id: str = Field(min_length=1, max_length=100)
    role: str = Field(default="applicant", pattern="^(applicant|reviewer|admin)$")


class BatchReviewRequest(BaseModel):
    application_ids: list[str] | None = None
    status: str | None = Field(default="ready_for_review", max_length=100)
    limit: int = Field(default=12, ge=1, le=250)
    shortlist_size: int = Field(default=5, ge=1, le=100)


security = HTTPBearer(auto_error=False)
logger = logging.getLogger(__name__)


class LoginRateLimiter:
    """In-memory limiter for login brute-force attempts per username."""

    def __init__(self, max_attempts: int = 8, window_minutes: int = 10) -> None:
        self.max_attempts = max_attempts
        self.window = timedelta(minutes=window_minutes)
        self._attempts: dict[str, list[datetime]] = {}

    def _prune(self, username: str, now: datetime) -> None:
        attempts = self._attempts.get(username, [])
        fresh_attempts = [stamp for stamp in attempts if now - stamp <= self.window]
        if fresh_attempts:
            self._attempts[username] = fresh_attempts
        elif username in self._attempts:
            del self._attempts[username]

    def allow(self, username: str) -> bool:
        now = datetime.now(timezone.utc)
        self._prune(username, now)
        return len(self._attempts.get(username, [])) < self.max_attempts

    def record_failure(self, username: str) -> None:
        now = datetime.now(timezone.utc)
        self._prune(username, now)
        self._attempts.setdefault(username, []).append(now)

    def clear(self, username: str) -> None:
        self._attempts.pop(username, None)


def _maybe_bootstrap_admin(repository: ApplicationRepository) -> None:
    username = os.getenv("BOOTSTRAP_ADMIN_USERNAME")
    password = os.getenv("BOOTSTRAP_ADMIN_PASSWORD")
    organization_id = os.getenv("BOOTSTRAP_ADMIN_ORGANIZATION_ID", "system")
    if not username or not password:
        return
    if repository.get_user_by_username(username) is not None:
        return
    repository.create_user(
        user_id=f"admin-{uuid4().hex}",
        username=username,
        password=password,
        organization_id=organization_id,
        role="admin",
    )


def create_app(
    repository: ApplicationRepository | None = None,
    jwt_secret: str | None = None,
    evidence_storage: EvidenceStorage | None = None,
) -> FastAPI:
    if repository is None:
        database_url = os.getenv("DATABASE_URL")
        repository = (
            PostgresApplicationRepository(database_url)
            if database_url
            else SQLiteApplicationRepository(
                os.getenv("APPLICATION_DATABASE_PATH", "applications.sqlite3")
            )
        )
    app = FastAPI(
        title="Impact Application AI",
        version="1.0.0",
        description="Evidence-grounded funding intake and reviewer workflow.",
    )
    app.state.repository = repository
    app.state.evidence_storage = evidence_storage or LocalEvidenceStorage(
        os.getenv("EVIDENCE_STORAGE_PATH", "evidence")
    )
    app.state.jwt_secret = jwt_secret or os.getenv("JWT_SECRET_KEY")
    app.state.login_limiter = LoginRateLimiter()
    _maybe_bootstrap_admin(repository)

    @app.middleware("http")
    async def request_context(request, call_next):
        request_id = request.headers.get("X-Request-ID") or uuid4().hex
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response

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

    @app.get("/ready")
    def readiness() -> dict[str, str]:
        """Report whether required runtime dependencies are available."""

        if not app.state.jwt_secret:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Authentication is not configured",
            )
        try:
            repository.list_application_summaries(limit=1)
        except Exception as error:
            logger.exception("Repository readiness check failed")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Application storage is unavailable",
            ) from error
        return {"status": "ready"}

    @app.post("/auth/login")
    def login(request: LoginRequest) -> dict[str, Any]:
        if not app.state.jwt_secret:
            raise HTTPException(status_code=503, detail="Authentication is not configured")
        username = request.username.strip().lower()
        if not app.state.login_limiter.allow(username):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many failed login attempts. Try again later.",
            )
        user = repository.authenticate_user(request.username, request.password)
        if user is None:
            app.state.login_limiter.record_failure(username)
            raise HTTPException(status_code=401, detail="Invalid username or password")
        app.state.login_limiter.clear(username)
        return {
            "access_token": create_access_token(user, app.state.jwt_secret),
            # OAuth2 token type literal, not a credential.
            "token_type": "bearer",  # nosec B105
            "user": _to_json(user),
        }

    @app.post("/auth/users", status_code=201)
    def create_user(
        request: CreateUserRequest,
        _: User = Depends(require_role("admin")),
    ) -> dict[str, Any]:
        try:
            created = repository.create_user(
                user_id=f"user-{uuid4().hex}",
                username=request.username.strip().lower(),
                password=request.password,
                organization_id=request.organization_id.strip(),
                role=request.role,
            )
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        return {"user": _to_json(created)}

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

    @app.post("/applications/{application_id}/evidence", status_code=201)
    def upload_evidence(
        application_id: str,
        file: UploadFile = File(...),
        user: User = Depends(require_role("applicant", "reviewer", "admin")),
    ) -> dict[str, Any]:
        can_access(application_id, user)
        if not file.filename or not file.content_type:
            raise HTTPException(status_code=400, detail="Evidence filename and type are required")
        try:
            asset = app.state.evidence_storage.save(
                application_id,
                file.filename,
                file.content_type,
                file.file,
            )
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        finally:
            file.file.close()
        repository.record_event(
            application_id,
            "evidence_uploaded",
            user.username,
            details={
                "asset_id": asset.asset_id,
                "filename": asset.filename,
                "content_type": asset.content_type,
                "size_bytes": asset.size_bytes,
                "sha256": asset.sha256,
                "path": asset.path,
            },
        )
        return _to_json(asset)

    @app.get("/applications/{application_id}/evidence/{asset_id}")
    def download_evidence(
        application_id: str,
        asset_id: str,
        user: User = Depends(current_user),
    ) -> FileResponse:
        can_access(application_id, user)
        assets = [
            event.details
            for event in repository.list_events(application_id)
            if event.event_type == "evidence_uploaded"
            and event.details.get("asset_id") == asset_id
        ]
        if not assets:
            raise HTTPException(status_code=404, detail="Evidence asset not found")
        details = assets[-1]
        asset = EvidenceAsset(
            asset_id=asset_id,
            application_id=application_id,
            filename=details["filename"],
            content_type=details["content_type"],
            size_bytes=details["size_bytes"],
            sha256=details["sha256"],
            path=details["path"],
        )
        try:
            stream = app.state.evidence_storage.open(asset)
            stream.close()
        except (FileNotFoundError, ValueError) as error:
            raise HTTPException(status_code=404, detail="Evidence asset not available") from error
        return FileResponse(
            asset.path,
            media_type=asset.content_type,
            filename=asset.filename,
        )

    @app.get("/applications")
    def list_applications(
        status: str | None = None,
        limit: int = 50,
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        if limit < 1 or limit > 250:
            raise HTTPException(status_code=400, detail="limit must be between 1 and 250")
        summaries = repository.list_application_summaries(
            organization_id=None if user.role == "admin" else user.organization_id,
            owner_id=user.user_id if user.role == "applicant" else None,
            status=status,
            limit=limit,
        )
        return {"applications": [asdict(item) for item in summaries]}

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

    @app.post("/reviewer/batch-review")
    def batch_review(
        request: BatchReviewRequest,
        user: User = Depends(require_role("reviewer", "admin")),
    ) -> dict[str, Any]:
        if request.application_ids:
            app_ids = request.application_ids
        else:
            summaries = repository.list_application_summaries(
                organization_id=None if user.role == "admin" else user.organization_id,
                status=request.status,
                limit=request.limit,
            )
            app_ids = [item.application_id for item in summaries]

        applications: list[tuple[str, ApplicationState]] = []
        for application_id in app_ids:
            can_access(application_id, user)
            state = repository.get_application(application_id)
            if state is None:
                continue
            applications.append((application_id, state))

        batch = review_batch(applications)
        for result in batch.results:
            repository.save_review(result, actor=user.username)
        shortlist = list(batch.shortlist[:request.shortlist_size])
        return {
            "ranked_results": [_to_json(item) for item in batch.results],
            "shortlist": [_to_json(item) for item in shortlist],
        }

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
