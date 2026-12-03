"""Demo authentication endpoints."""

from fastapi import APIRouter, HTTPException, Request

from app.config import Settings
from app.schemas.auth import TokenRequest, TokenResponse
from app.security.auth import issue_access_token, verify_demo_access_code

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
