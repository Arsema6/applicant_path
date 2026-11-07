"""Small API client for Streamlit or other UI layers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import requests


@dataclass
class APIClient:
    base_url: str
    timeout_seconds: float = 20.0
    access_token: str | None = None

    def login(self, username: str, password: str) -> dict[str, Any]:
        payload = {"username": username, "password": password}
        data = self._request("POST", "/auth/login", json=payload)
        self.access_token = data.get("access_token")
        return data

    def create_or_update_application(
        self,
        application_id: str,
        evidence: dict[str, dict[str, Any]],
        source: str | None = None,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/applications/{application_id}",
            json={"evidence": evidence, "source": source},
        )

    def submit_follow_up(
        self,
        application_id: str,
        field: str,
        value: Any,
        source: str = "follow_up",
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/applications/{application_id}/follow-ups",
            json={"field": field, "value": value, "source": source},
        )

    def review_application(self, application_id: str) -> dict[str, Any]:
        return self._request("POST", f"/applications/{application_id}/review")

    def get_application(self, application_id: str) -> dict[str, Any]:
        return self._request("GET", f"/applications/{application_id}")

    def get_reviews(self, application_id: str) -> dict[str, Any]:
        return self._request("GET", f"/applications/{application_id}/reviews")

    def get_events(self, application_id: str) -> dict[str, Any]:
        return self._request("GET", f"/applications/{application_id}/events")

    def upload_evidence(
        self,
        application_id: str,
        filename: str,
        content: bytes,
        content_type: str,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/applications/{application_id}/evidence",
            files={"file": (filename, content, content_type)},
        )

    def list_applications(self, status: str | None = None, limit: int = 50) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": limit}
        if status:
            params["status"] = status
        return self._request("GET", "/applications", params=params)

    def batch_review(
        self,
        application_ids: list[str] | None = None,
        status: str | None = "ready_for_review",
        limit: int = 12,
        shortlist_size: int = 5,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/reviewer/batch-review",
            json={
                "application_ids": application_ids,
                "status": status,
                "limit": limit,
                "shortlist_size": shortlist_size,
            },
        )

    def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        url = f"{self.base_url.rstrip('/')}{path}"
        headers = kwargs.pop("headers", {})
        if self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        response = requests.request(
            method,
            url,
            headers=headers,
            timeout=self.timeout_seconds,
            **kwargs,
        )
        try:
            data = response.json()
        except ValueError:
            data = {"detail": response.text}
        if response.status_code >= 400:
            detail = data.get("detail", "API request failed")
            raise RuntimeError(f"{response.status_code}: {detail}")
        return data
