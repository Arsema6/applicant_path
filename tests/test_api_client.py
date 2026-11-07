from ui.api_client import APIClient


class _FakeResponse:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.text = text

    def json(self):
        return self._payload


def test_api_client_login_and_attached_bearer_token(monkeypatch):
    calls = []

    def fake_request(method, url, headers=None, timeout=0, **kwargs):
        calls.append((method, url, headers or {}, kwargs))
        if url.endswith("/auth/login"):
            return _FakeResponse(payload={"access_token": "token-1"})
        return _FakeResponse(payload={"ok": True})

    monkeypatch.setattr("ui.api_client.requests.request", fake_request)
    client = APIClient("http://localhost:8000")
    login = client.login("almaz", "strong-password")
    assert login["access_token"] == "token-1"

    response = client.list_applications(limit=5)
    assert response["ok"] is True
    assert calls[-1][2]["Authorization"] == "Bearer token-1"


def test_api_client_raises_on_error_response(monkeypatch):
    def fake_request(method, url, headers=None, timeout=0, **kwargs):
        return _FakeResponse(status_code=403, payload={"detail": "forbidden"})

    monkeypatch.setattr("ui.api_client.requests.request", fake_request)
    client = APIClient("http://localhost:8000", access_token="bad-token")
    try:
        client.list_applications()
    except RuntimeError as error:
        assert "403" in str(error)
    else:
        raise AssertionError("Expected RuntimeError for failing API response")


def test_api_client_uploads_evidence_as_multipart(monkeypatch):
    captured = {}

    def fake_request(method, url, headers=None, timeout=0, **kwargs):
        captured.update(kwargs)
        return _FakeResponse(payload={"asset_id": "asset-1"})

    monkeypatch.setattr("ui.api_client.requests.request", fake_request)
    client = APIClient("http://localhost:8000", access_token="token-1")
    response = client.upload_evidence("app-1", "licence.png", b"data", "image/png")
    assert response["asset_id"] == "asset-1"
    assert captured["files"]["file"] == ("licence.png", b"data", "image/png")
