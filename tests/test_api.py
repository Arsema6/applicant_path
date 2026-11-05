from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from api.app import create_app
from domain.persistence import SQLiteApplicationRepository


def _client(path: Path):
    repository = SQLiteApplicationRepository(path)
    applicant = repository.create_user(
        "user-1", "almaz", "strong-password", "org-1", "applicant"
    )
    reviewer = repository.create_user(
        "user-2", "reviewer", "strong-password", "org-1", "reviewer"
    )
    client = TestClient(create_app(repository, jwt_secret="test-secret"))
    applicant_login = client.post(
        "/auth/login",
        json={"username": applicant.username, "password": "strong-password"},
    )
    reviewer_login = client.post(
        "/auth/login",
        json={"username": reviewer.username, "password": "strong-password"},
    )
    return client, applicant_login.json()["access_token"], reviewer_login.json()["access_token"]


def test_api_creates_resumes_and_reviews_application():
    path = Path.cwd() / f".test-api-{uuid4().hex}.sqlite3"
    try:
        client, applicant_token, reviewer_token = _client(path)
        applicant_headers = {"Authorization": f"Bearer {applicant_token}"}
        reviewer_headers = {"Authorization": f"Bearer {reviewer_token}"}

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
        client, applicant_token, reviewer_token = _client(path)
        applicant_headers = {"Authorization": f"Bearer {applicant_token}"}
        reviewer_headers = {"Authorization": f"Bearer {reviewer_token}"}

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
    finally:
        path.unlink(missing_ok=True)
