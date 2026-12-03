from datetime import datetime, timedelta, timezone
import logging

import jwt
import pytest
from fastapi import Depends
from fastapi.testclient import TestClient

from app.api.dependencies import get_investigation_service
from app.config import Settings
from app.main import create_app
from app.security.auth import (
    AuthenticatedPrincipal,
    require_authenticated_user,
)

_ACCESS_CODE = "fixture-only-demo-access-code"
_SIGNING_KEY = "fixture-only-signing-key-with-at-least-32-bytes"
_ISSUER = "agentic-rag-it-incident-investigator"
_AUDIENCE = "agentic-rag-it-incident-investigator-api"


def _settings(**overrides) -> Settings:
    values = {
        "demo_access_code": _ACCESS_CODE,
        "auth_signing_key": _SIGNING_KEY,
    }
    values.update(overrides)
    return Settings(**values)


def _client(settings: Settings) -> TestClient:
    api = create_app(settings=settings, database=None)

    def authenticated(principal: AuthenticatedPrincipal = Depends(
        require_authenticated_user,
    )):
        return {"subject": principal.subject, "token_id": principal.token_id}

    api.add_api_route(
        "/_test/authenticated",
        authenticated,
        methods=["GET"],
    )
    return TestClient(api)


def _signed_token(
    *,
    signing_key: str = _SIGNING_KEY,
    expires_at: datetime | None = None,
    issuer: str = _ISSUER,
    audience: str = _AUDIENCE,
    token_id: str = "fixture-token-id",
) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": "fixture-user",
        "jti": token_id,
        "iat": int((now - timedelta(minutes=1)).timestamp()),
        "exp": int(
            (expires_at or now + timedelta(minutes=5)).timestamp()
        ),
        "iss": issuer,
        "aud": audience,
    }
    return jwt.encode(payload, signing_key, algorithm="HS256")


def _tampered_token() -> str:
    token = _signed_token()
    header, payload, signature = token.split(".")
    replacement = "A" if signature[0] != "A" else "B"
    return f"{header}.{payload}.{replacement}{signature[1:]}"


def test_correct_access_code_issues_valid_unique_tokens():
    with _client(_settings()) as client:
        first = client.post(
            "/api/v1/auth/token",
            json={"access_code": _ACCESS_CODE},
        )
        second = client.post(
            "/api/v1/auth/token",
            json={"access_code": _ACCESS_CODE},
        )

    assert first.status_code == 200
    assert first.json()["token_type"] == "bearer"
    assert first.json()["expires_in"] == 900
    first_claims = jwt.decode(
        first.json()["access_token"],
        _SIGNING_KEY,
        algorithms=["HS256"],
        issuer=_ISSUER,
        audience=_AUDIENCE,
    )
    second_claims = jwt.decode(
        second.json()["access_token"],
        _SIGNING_KEY,
        algorithms=["HS256"],
        issuer=_ISSUER,
        audience=_AUDIENCE,
    )
    assert first_claims["jti"]
    assert first_claims["jti"] != second_claims["jti"]
    assert first_claims["exp"] - first_claims["iat"] == 900


def test_incorrect_access_code_is_rejected_without_exposing_it(caplog):
    wrong_code = "incorrect-fixture-code"
    with _client(_settings()) as client:
        with caplog.at_level(logging.INFO):
            response = client.post(
                "/api/v1/auth/token",
                json={"access_code": wrong_code},
            )

    assert response.status_code == 401
    assert response.json()["detail"] == "The request could not be completed."
    assert wrong_code not in response.text
    assert wrong_code not in caplog.text


@pytest.mark.parametrize(
    "settings",
    [
        Settings(),
        Settings(demo_access_code=_ACCESS_CODE),
        Settings(auth_signing_key=_SIGNING_KEY),
    ],
)
def test_missing_auth_configuration_returns_503_and_does_not_block_health(
    settings,
):
    with _client(settings) as client:
        token_response = client.post(
            "/api/v1/auth/token",
            json={"access_code": _ACCESS_CODE},
        )
        health_response = client.get("/api/v1/health")
        readiness_response = client.get("/api/v1/ready")
        business_response = client.get("/api/v1/investigations/stats")
        protected_response = client.get("/_test/authenticated")

    assert token_response.status_code == 503
    assert health_response.status_code == 200
    assert readiness_response.status_code == 200
    assert business_response.status_code == 503
    assert protected_response.status_code == 503


def test_auth_settings_load_from_environment(monkeypatch):
    monkeypatch.setenv("DEMO_ACCESS_CODE", _ACCESS_CODE)
    monkeypatch.setenv("AUTH_SIGNING_KEY", _SIGNING_KEY)
    monkeypatch.setenv("AUTH_TOKEN_TTL_SECONDS", "600")

    settings = Settings.from_environment()

    assert settings.demo_access_code == _ACCESS_CODE
    assert settings.auth_signing_key == _SIGNING_KEY
    assert settings.auth_token_ttl_seconds == 600
    assert settings.auth_is_configured


@pytest.mark.parametrize(
    "token_factory",
    [
        pytest.param(lambda: "not-a-jwt", id="invalid"),
        pytest.param(
            lambda: "eyJhbGciOiJub25lIn0.eyJzdWIiOiJhdHRhY2tlciJ9.",
            id="unsigned",
        ),
        pytest.param(_tampered_token, id="tampered"),
        pytest.param(
            lambda: _signed_token(
                expires_at=datetime.now(timezone.utc) - timedelta(minutes=1)
            ),
            id="expired",
        ),
        pytest.param(
            lambda: _signed_token(issuer="wrong-issuer"),
            id="wrong-issuer",
        ),
        pytest.param(
            lambda: _signed_token(audience="wrong-audience"),
            id="wrong-audience",
        ),
    ],
)
def test_invalid_or_tampered_tokens_are_rejected(token_factory):
    token = token_factory()
    with _client(_settings()) as client:
        response = client.get(
            "/_test/authenticated",
            headers={"Authorization": f"Bearer {token}"},
        )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_valid_token_passes_reusable_bearer_dependency():
    token = _signed_token()
    with _client(_settings()) as client:
        response = client.get(
            "/_test/authenticated",
            headers={"Authorization": f"Bearer {token}"},
        )

    assert response.status_code == 200
    assert response.json() == {
        "subject": "fixture-user",
        "token_id": "fixture-token-id",
    }


@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        ("GET", "/api/v1/database/health", None),
        (
            "POST",
            "/api/v1/investigations",
            {
                "incident_id": "INC-AUTH-TEST",
                "description": "A test incident.",
            },
        ),
        ("GET", "/api/v1/investigations/stats", None),
        ("GET", "/api/v1/incidents", None),
        ("GET", "/api/v1/logs", None),
        ("GET", "/api/v1/metrics/metadata", None),
        ("GET", "/api/v1/mcp/servers", None),
    ],
    ids=[
        "database",
        "investigation",
        "investigation-history",
        "historical-rag",
        "logs",
        "metrics-api",
        "mcp",
    ],
)
def test_business_routers_reject_requests_without_authentication(
    method,
    path,
    payload,
):
    with _client(_settings()) as client:
        response = client.request(method, path, json=payload)

    assert response.status_code == 401


def test_unauthorized_investigation_does_not_invoke_service():
    calls = []

    class FakeService:
        async def investigate(self, incident):
            calls.append(incident.incident_id)
            raise AssertionError("Unauthorized request reached the service.")

    api = create_app(settings=_settings(), database=None)
    api.dependency_overrides[get_investigation_service] = lambda: FakeService()
    with TestClient(api) as client:
        response = client.post(
            "/api/v1/investigations",
            json={
                "incident_id": "INC-AUTH-TEST",
                "description": "A test incident.",
            },
        )

    assert response.status_code == 401
    assert calls == []


def test_missing_bearer_token_returns_401_with_challenge():
    with _client(_settings()) as client:
        response = client.get("/_test/authenticated")

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize(
    "authorization",
    ["Basic fixture-token", "Bearer", "Bearer ."],
)
def test_malformed_bearer_credentials_return_401(authorization):
    with _client(_settings()) as client:
        response = client.get(
            "/_test/authenticated",
            headers={"Authorization": authorization},
        )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_authentication_headers_and_tokens_are_not_logged(caplog):
    token = _signed_token()
    authorization = f"Bearer {token}"
    with _client(_settings()) as client:
        with caplog.at_level(logging.INFO):
            response = client.get(
                "/_test/authenticated",
                headers={"Authorization": authorization},
            )

    assert response.status_code == 200
    assert token not in caplog.text
    assert authorization not in caplog.text
