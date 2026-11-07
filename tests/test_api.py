from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from api.app import create_app
from domain.auth import create_access_token
from domain.persistence import SQLiteApplicationRepository
from domain.storage import LocalEvidenceStorage


def _client(path: Path):
    jwt_secret = "test-secret-key-with-at-least-thirty-two-bytes"
    repository = SQLiteApplicationRepository(path)
    applicant = repository.create_user(
        "user-1", "almaz", "strong-password", "org-1", "applicant"
    )
    reviewer = repository.create_user(
        "user-2", "reviewer", "strong-password", "org-1", "reviewer"
    )
    admin = repository.create_user(
        "user-3", "admin", "strong-password", "org-2", "admin"
    )
    outsider = repository.create_user(
        "user-4", "outsider", "strong-password", "org-2", "reviewer"
    )
    client = TestClient(create_app(repository, jwt_secret=jwt_secret))
    applicant_login = client.post(
        "/auth/login",
        json={"username": applicant.username, "password": "strong-password"},
    )
    reviewer_login = client.post(
        "/auth/login",
        json={"username": reviewer.username, "password": "strong-password"},
    )
    admin_login = client.post(
        "/auth/login",
        json={"username": admin.username, "password": "strong-password"},
    )
    outsider_login = client.post(
        "/auth/login",
        json={"username": outsider.username, "password": "strong-password"},
    )
    return (
        client,
        repository,
        {
            "applicant": applicant_login.json()["access_token"],
            "reviewer": reviewer_login.json()["access_token"],
            "admin": admin_login.json()["access_token"],
            "outsider": outsider_login.json()["access_token"],
            "jwt_secret": jwt_secret,
        },
    )


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_api_creates_resumes_and_reviews_application():
    path = Path.cwd() / f".test-api-{uuid4().hex}.sqlite3"
    try:
        client, _, tokens = _client(path)
        applicant_headers = _headers(tokens["applicant"])
        reviewer_headers = _headers(tokens["reviewer"])

        response = client.post(
            "/applications/app-1",
            headers=applicant_headers,
            json={
                "evidence": {
                    "company_name": {
                        "value": "Almaz Spice Mill",
                        "status": "established",
                    }
                },
                "source": "voice_note",
            },
        )
        assert response.status_code == 201
        assert response.json()["application_id"] == "app-1"

        follow_up = client.post(
            "/applications/app-1/follow-ups",
            headers=applicant_headers,
            json={"field": "registration_number", "value": "12345/2020"},
        )
        assert follow_up.status_code == 200

        review = client.post("/applications/app-1/review", headers=reviewer_headers)
        assert review.status_code == 200
        assert review.json()["application_id"] == "app-1"

        events = client.get("/applications/app-1/events", headers=applicant_headers)
        assert events.status_code == 200
        assert events.json()["events"]
    finally:
        path.unlink(missing_ok=True)


def test_api_enforces_authentication_and_roles():
    path = Path.cwd() / f".test-api-{uuid4().hex}.sqlite3"
    try:
        client, _, tokens = _client(path)
        applicant_headers = _headers(tokens["applicant"])
        reviewer_headers = _headers(tokens["reviewer"])
        outsider_headers = _headers(tokens["outsider"])

        assert client.get("/applications/missing").status_code == 401
        response = client.post(
            "/applications/missing/follow-ups",
            headers=applicant_headers,
            json={"field": "company_name", "value": "Unknown"},
        )
        assert response.status_code == 404

        create = client.post(
            "/applications/app-2",
            headers=applicant_headers,
            json={"evidence": {}},
        )
        assert create.status_code == 201
        forbidden_review = client.post(
            "/applications/app-2/review",
            headers=applicant_headers,
        )
        assert forbidden_review.status_code == 403
        allowed_get = client.get("/applications/app-2", headers=reviewer_headers)
        assert allowed_get.status_code == 200
        denied_get = client.get("/applications/app-2", headers=outsider_headers)
        assert denied_get.status_code == 403
    finally:
        path.unlink(missing_ok=True)


def test_api_lists_applications_and_runs_batch_review():
    path = Path.cwd() / f".test-api-{uuid4().hex}.sqlite3"
    try:
        client, _, tokens = _client(path)
        applicant_headers = _headers(tokens["applicant"])
        reviewer_headers = _headers(tokens["reviewer"])
        admin_headers = _headers(tokens["admin"])

        for application_id in ("app-3", "app-4"):
            create = client.post(
                f"/applications/{application_id}",
                headers=applicant_headers,
                json={
                    "evidence": {
                        "company_name": {"value": "Example", "status": "established"},
                        "registration_number": {"value": "12345/2020", "status": "established"},
                        "address": {"value": "Bekoji", "status": "established"},
                        "business_type": {"value": "Spice milling", "status": "established"},
                        "women_ownership_percent": {"value": 60, "status": "established"},
                        "men_ownership_percent": {"value": 40, "status": "established"},
                        "employees_current": {"value": 8, "status": "established"},
                        "female_employees_current": {"value": 6, "status": "established"},
                        "company_overview": {"value": "Overview", "status": "established"},
                        "market_overview": {"value": "Market", "status": "established"},
                        "products_services": {"value": "Products", "status": "established"},
                        "problems_to_address": {"value": "Capacity", "status": "established"},
                        "expected_results": {"value": "Growth", "status": "established"},
                        "requested_equipment": {"value": "Grinder", "status": "established"},
                        "social_environmental_impact": {"value": "Local jobs", "status": "established"},
                        "job_creation": {"value": "2 jobs", "status": "established"},
                        "occupational_safety_health": {"value": "PPE", "status": "established"},
                    }
                },
            )
            assert create.status_code == 201

        listed = client.get("/applications?limit=10", headers=reviewer_headers)
        assert listed.status_code == 200
        assert len(listed.json()["applications"]) >= 2

        batch = client.post(
            "/reviewer/batch-review",
            headers=reviewer_headers,
            json={"application_ids": ["app-3", "app-4"], "shortlist_size": 1},
        )
        assert batch.status_code == 200
        assert batch.json()["ranked_results"]
        assert len(batch.json()["shortlist"]) == 1

        admin_view = client.get("/applications?limit=10", headers=admin_headers)
        assert admin_view.status_code == 200
        assert admin_view.json()["applications"]
    finally:
        path.unlink(missing_ok=True)


def test_api_supports_admin_user_provisioning_and_token_validation():
    path = Path.cwd() / f".test-api-{uuid4().hex}.sqlite3"
    try:
        client, repository, tokens = _client(path)
        admin_headers = _headers(tokens["admin"])
        applicant_headers = _headers(tokens["applicant"])

        provision = client.post(
            "/auth/users",
            headers=admin_headers,
            json={
                "username": "new-reviewer",
                "password": "new-strong-password",
                "organization_id": "org-1",
                "role": "reviewer",
            },
        )
        assert provision.status_code == 201
        assert provision.json()["user"]["role"] == "reviewer"

        denied = client.post(
            "/auth/users",
            headers=applicant_headers,
            json={
                "username": "bad-create",
                "password": "new-strong-password",
                "organization_id": "org-1",
                "role": "reviewer",
            },
        )
        assert denied.status_code == 403

        user = repository.authenticate_user("almaz", "strong-password")
        assert user is not None
        expired = create_access_token(user, tokens["jwt_secret"], expires_minutes=-1)
        expired_access = client.get("/applications", headers=_headers(expired))
        assert expired_access.status_code == 401

        wrong_secret = create_access_token(
            user,
            "wrong-secret-key-with-at-least-thirty-two-bytes",
            expires_minutes=30,
        )
        wrong_secret_access = client.get("/applications", headers=_headers(wrong_secret))
        assert wrong_secret_access.status_code == 401

        for _ in range(8):
            invalid = client.post(
                "/auth/login",
                json={"username": "almaz", "password": "wrong-password"},
            )
            assert invalid.status_code == 401
        blocked = client.post(
            "/auth/login",
            json={"username": "almaz", "password": "wrong-password"},
        )
        assert blocked.status_code == 429
    finally:
        path.unlink(missing_ok=True)


def test_api_health_readiness_and_request_id():
    path = Path.cwd() / f".test-api-{uuid4().hex}.sqlite3"
    try:
        client, _, tokens = _client(path)
        response = client.get("/health", headers={"X-Request-ID": "request-123"})
        assert response.status_code == 200
        assert response.headers["X-Request-ID"] == "request-123"

        ready = client.get("/ready")
        assert ready.status_code == 200
        assert ready.json() == {"status": "ready"}
    finally:
        path.unlink(missing_ok=True)


def test_api_readiness_rejects_missing_jwt_configuration():
    path = Path.cwd() / f".test-api-{uuid4().hex}.sqlite3"
    try:
        repository = SQLiteApplicationRepository(path)
        client = TestClient(create_app(repository, jwt_secret=""))
        response = client.get("/ready")
        assert response.status_code == 503
    finally:
        path.unlink(missing_ok=True)


def test_api_uploads_and_authorizes_evidence_download():
    path = Path.cwd() / f".test-api-{uuid4().hex}.sqlite3"
    evidence_root = Path.cwd() / f".test-evidence-{uuid4().hex}"
    try:
        repository = SQLiteApplicationRepository(path)
        applicant = repository.create_user(
            "user-1", "almaz", "strong-password", "org-1", "applicant"
        )
        reviewer = repository.create_user(
            "user-2", "reviewer", "strong-password", "org-1", "reviewer"
        )
        client = TestClient(
            create_app(
                repository,
                jwt_secret="test-secret-key-with-at-least-thirty-two-bytes",
                evidence_storage=LocalEvidenceStorage(evidence_root),
            )
        )
        applicant_token = client.post(
            "/auth/login",
            json={"username": applicant.username, "password": "strong-password"},
        ).json()["access_token"]
        reviewer_token = client.post(
            "/auth/login",
            json={"username": reviewer.username, "password": "strong-password"},
        ).json()["access_token"]
        create = client.post(
            "/applications/app-evidence",
            headers=_headers(applicant_token),
            json={"evidence": {}},
        )
        assert create.status_code == 201

        upload = client.post(
            "/applications/app-evidence/evidence",
            headers=_headers(applicant_token),
            files={"file": ("licence.png", b"licence-data", "image/png")},
        )
        assert upload.status_code == 201
        asset = upload.json()
        assert asset["sha256"]

        download = client.get(
            f"/applications/app-evidence/evidence/{asset['asset_id']}",
            headers=_headers(reviewer_token),
        )
        assert download.status_code == 200
        assert download.content == b"licence-data"
    finally:
        import shutil

        path.unlink(missing_ok=True)
        shutil.rmtree(evidence_root, ignore_errors=True)
