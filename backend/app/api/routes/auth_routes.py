"""Demo authentication endpoints."""

from fastapi import APIRouter, HTTPException, Request

from app.config import Settings
from app.schemas.auth import TokenRequest, TokenResponse
from app.security.auth import issue_access_token, verify_demo_access_code
from app.security.rate_limit import get_request_client_ip

router = APIRouter(tags=["authentication"])


@router.post("/auth/token", response_model=TokenResponse)
async def create_token(
    token_request: TokenRequest,
    request: Request,
) -> TokenResponse:
    settings = getattr(request.app.state, "settings", None)
    if not isinstance(settings, Settings) or not settings.auth_is_configured:
        raise HTTPException(
            status_code=503,
            detail="Authentication is not configured.",
        )
    request.app.state.rate_limiter.enforce(
        "auth-token",
        get_request_client_ip(request),
        limit=5,
        window_seconds=60,
        detail="Token request limit exceeded.",
    )
    if not verify_demo_access_code(
        token_request.access_code.get_secret_value(),
        settings,
    ):
        raise HTTPException(
            status_code=401,
            detail="Authentication failed.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return TokenResponse(
        access_token=issue_access_token(settings),
        expires_in=settings.auth_token_ttl_seconds,
    )
