from fastapi.testclient import TestClient

from app.api.dependencies import get_investigation_service
from app.api.routes import history_routes
from app.main import create_app
from app.schemas.investigation_report import InvestigationReport
from app.security.auth import issue_access_token
from app.security.rate_limit import InMemoryRateLimiter, get_request_client_ip
from starlette.requests import Request


class FakeClock:
    def __init__(self) -> None:
        self.current = 1000.0

    def __call__(self) -> float:
        return self.current

    def advance(self, seconds: float) -> None:
        self.current += seconds


def _client(auth_settings, clock: FakeClock) -> TestClient:
    api = create_app(settings=auth_settings, database=None)
    api.state.rate_limiter = InMemoryRateLimiter(clock=clock)
    return TestClient(api)


def test_token_endpoint_limits_by_direct_client_ip_and_resets_window(
    auth_settings,
):
    clock = FakeClock()
    with _client(auth_settings, clock) as client:
        responses = [
            client.post(
                "/api/v1/auth/token",
                json={"access_code": "incorrect-fixture-code"},
                headers={"X-Forwarded-For": f"198.51.100.{index}"},
            )
            for index in range(1, 6)
        ]
        limited = client.post(
            "/api/v1/auth/token",
            json={"access_code": "incorrect-fixture-code"},
            headers={"X-Forwarded-For": "203.0.113.50"},
        )

        assert all(response.status_code == 401 for response in responses)
        assert limited.status_code == 429
        assert limited.headers["Retry-After"] == "60"
        assert "Token request limit exceeded." in limited.json()["detail"]
        assert limited.json()["request_id"] == limited.headers["X-Request-ID"]

        clock.advance(60)
        after_window = client.post(
            "/api/v1/auth/token",
            json={"access_code": "incorrect-fixture-code"},
        )
        health = client.get("/api/v1/health")
        readiness = client.get("/api/v1/ready")

    assert after_window.status_code == 401
    assert health.status_code == 200
    assert readiness.status_code == 200


def test_token_ip_uses_asgi_client_not_forwarded_headers():
    request = Request(
        {
            "type": "http",
            "headers": [(b"x-forwarded-for", b"203.0.113.44")],
            "client": ("192.0.2.12", 8080),
        }
    )

    assert get_request_client_ip(request) == "192.0.2.12"


def test_investigation_limit_is_per_jti_and_resets_after_one_hour(
    auth_settings,
    auth_headers,
):
    clock = FakeClock()
    calls = []

    class FakeService:
        async def investigate(self, incident):
            calls.append(incident.incident_id)
            return InvestigationReport(
                report_id="rate-limit-test",
                incident_id=incident.incident_id,
                report_status="insufficient_evidence",
                incident_summary="Rate-limit test incident.",
                investigation_status="insufficient_evidence",
            )

    api = create_app(settings=auth_settings, database=None)
    api.state.rate_limiter = InMemoryRateLimiter(clock=clock)
    api.dependency_overrides[get_investigation_service] = lambda: FakeService()
    second_token_headers = {
        "Authorization": f"Bearer {issue_access_token(auth_settings)}",
    }
    payload = {
        "incident_id": "INC-RATE-LIMIT",
        "description": "A test incident.",
    }

    with TestClient(api) as client:
        first_session = [
            client.post(
                "/api/v1/investigations",
                headers=auth_headers,
                json=payload,
            )
            for _ in range(3)
        ]
        limited = client.post(
            "/api/v1/investigations",
            headers=auth_headers,
            json=payload,
        )
        second_session = [
            client.post(
                "/api/v1/investigations",
                headers=second_token_headers,
                json=payload,
            )
            for _ in range(3)
        ]
        clock.advance(3600)
        after_window = client.post(
            "/api/v1/investigations",
            headers=auth_headers,
            json=payload,
        )

    assert all(response.status_code == 200 for response in first_session)
    assert limited.status_code == 429
    assert limited.headers["Retry-After"] == "3600"
    assert "Investigation creation limit exceeded." in limited.json()["detail"]
    assert all(response.status_code == 200 for response in second_session)
    assert after_window.status_code == 200
    assert len(calls) == 7


def test_rag_search_limit_is_per_jti_and_returns_retry_after(
    monkeypatch,
    auth_settings,
    auth_headers,
):
    clock = FakeClock()
    retrieval_calls = []

    def retrieve_documents(query, top_k):
        retrieval_calls.append((query, top_k))
        return []

    monkeypatch.setattr(history_routes, "retrieve_documents", retrieve_documents)
    api = create_app(settings=auth_settings, database=None)
    api.state.rate_limiter = InMemoryRateLimiter(clock=clock)
    second_token_headers = {
        "Authorization": f"Bearer {issue_access_token(auth_settings)}",
    }
    payload = {"query": "database connection issue", "top_k": 3}

    with TestClient(api) as client:
        allowed = [
            client.post(
                "/api/v1/rag/search",
                headers=auth_headers,
                json=payload,
            )
            for _ in range(10)
        ]
        limited = client.post(
            "/api/v1/rag/search",
            headers=auth_headers,
            json=payload,
        )
        isolated_session = client.post(
            "/api/v1/rag/search",
            headers=second_token_headers,
            json=payload,
        )
        clock.advance(60)
        after_window = client.post(
            "/api/v1/rag/search",
            headers=auth_headers,
            json=payload,
        )

    assert all(response.status_code == 200 for response in allowed)
    assert limited.status_code == 429
    assert limited.headers["Retry-After"] == "60"
    assert "Historical search limit exceeded." in limited.json()["detail"]
    assert isolated_session.status_code == 200
    assert after_window.status_code == 200
    assert len(retrieval_calls) == 12
