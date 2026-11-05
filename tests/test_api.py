from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from api.app import create_app
from domain.persistence import SQLiteApplicationRepository


def test_api_creates_resumes_and_reviews_application():
    path = Path.cwd() / f".test-api-{uuid4().hex}.sqlite3"
    try:
        repository = SQLiteApplicationRepository(path)
        client = TestClient(create_app(repository))

        response = client.post(
            "/applications/app-1",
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
            json={"field": "registration_number", "value": "12345/2020"},
        )
        assert follow_up.status_code == 200
        assert follow_up.json()["evidence"]["registration_number"]["value"] == "12345/2020"

        review = client.post("/applications/app-1/review")
        assert review.status_code == 200
        assert review.json()["application_id"] == "app-1"

        events = client.get("/applications/app-1/events")
        assert events.status_code == 200
        assert events.json()["events"]
    finally:
        path.unlink(missing_ok=True)


def test_api_returns_explicit_errors():
    path = Path.cwd() / f".test-api-{uuid4().hex}.sqlite3"
    try:
        client = TestClient(create_app(SQLiteApplicationRepository(path)))

        assert client.get("/applications/missing").status_code == 404
        response = client.post(
            "/applications/missing/follow-ups",
            json={"field": "company_name", "value": "Unknown"},
        )
        assert response.status_code == 404
    finally:
        path.unlink(missing_ok=True)
