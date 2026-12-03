"""Demo access-code authentication and bearer-token verification."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hmac
from uuid import uuid4

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import Settings

_ALGORITHM = "HS256"
_ISSUER = "agentic-rag-it-incident-investigator"
_AUDIENCE = "agentic-rag-it-incident-investigator-api"
_AUTHENTICATION_ERROR = "Authentication failed."
_bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class AuthenticatedPrincipal:
    subject: str
    token_id: str


def issue_access_token(settings: Settings) -> str:
    if not settings.auth_is_configured:
        raise HTTPException(
            status_code=503,
            detail="Authentication is not configured.",
        )

    now = datetime.now(timezone.utc)
    issued_at = int(now.timestamp())
    payload = {
        "sub": "demo-user",
        "jti": uuid4().hex,
        "iat": issued_at,
        "exp": int(
            (now + timedelta(seconds=settings.auth_token_ttl_seconds)).timestamp()
        ),
        "iss": _ISSUER,
        "aud": _AUDIENCE,
    }
    return jwt.encode(
        payload,
        settings.auth_signing_key or "",
        algorithm=_ALGORITHM,
    )


def verify_access_token(
    token: str,
    settings: Settings,
) -> AuthenticatedPrincipal:
    if not settings.auth_is_configured:
        raise HTTPException(
            status_code=503,
            detail="Authentication is not configured.",
        )

    try:
        payload = jwt.decode(
            token,
            settings.auth_signing_key or "",
            algorithms=[_ALGORITHM],
            issuer=_ISSUER,
            audience=_AUDIENCE,
            options={
                "require": ["sub", "jti", "iat", "exp", "iss", "aud"],
            },
        )
    except (jwt.InvalidTokenError, TypeError, ValueError, OverflowError) as error:
        raise HTTPException(
            status_code=401,
            detail=_AUTHENTICATION_ERROR,
            headers={"WWW-Authenticate": "Bearer"},
        ) from error

    subject = payload.get("sub")
    token_id = payload.get("jti")
    if not isinstance(subject, str) or not subject:
        raise HTTPException(
            status_code=401,
            detail=_AUTHENTICATION_ERROR,
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not isinstance(token_id, str) or not token_id:
        raise HTTPException(
            status_code=401,
            detail=_AUTHENTICATION_ERROR,
            headers={"WWW-Authenticate": "Bearer"},
        )
    return AuthenticatedPrincipal(subject=subject, token_id=token_id)


def require_authenticated_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> AuthenticatedPrincipal:
    settings = getattr(request.app.state, "settings", None)
    if (
        not isinstance(settings, Settings)
        or not settings.auth_is_configured
    ):
        raise HTTPException(
            status_code=503,
            detail="Authentication is not configured.",
        )
    if not isinstance(credentials, HTTPAuthorizationCredentials):
        raise HTTPException(
            status_code=401,
            detail=_AUTHENTICATION_ERROR,
            headers={"WWW-Authenticate": "Bearer"},
        )
    scheme = credentials.scheme
    token = credentials.credentials
    if (
        not isinstance(scheme, str)
        or scheme.lower() != "bearer"
        or not isinstance(token, str)
        or not token.strip()
    ):
        raise HTTPException(
            status_code=401,
            detail=_AUTHENTICATION_ERROR,
            headers={"WWW-Authenticate": "Bearer"},
        )
    return verify_access_token(token, settings)


def verify_demo_access_code(access_code: str, settings: Settings) -> bool:
    if not settings.auth_is_configured:
        return False
    expected = (settings.demo_access_code or "").encode("utf-8")
    supplied = access_code.encode("utf-8")
    return hmac.compare_digest(supplied, expected)
