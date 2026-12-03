import pytest

from app.config import Settings
from app.security.auth import issue_access_token

_TEST_DEMO_ACCESS_CODE = "fixture-only-demo-access-code"
_TEST_AUTH_SIGNING_KEY = "fixture-only-signing-key-with-at-least-32-bytes"


@pytest.fixture
def auth_settings() -> Settings:
    return Settings(
        demo_access_code=_TEST_DEMO_ACCESS_CODE,
        auth_signing_key=_TEST_AUTH_SIGNING_KEY,
    )


@pytest.fixture
def auth_headers(auth_settings: Settings) -> dict[str, str]:
    token = issue_access_token(auth_settings)
    return {"Authorization": f"Bearer {token}"}
