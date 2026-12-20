from __future__ import annotations

from fastapi import APIRouter, Request

from app.models import (
    AuthStatusResponse,
    StartAuthRequest,
    VerifyCodeRequest,
    VerifyPasswordRequest,
)
from app.routers.profiles import require_admin_profile

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get("/status", response_model=AuthStatusResponse)
async def get_auth_status(request: Request) -> AuthStatusResponse:
    """Return current Telegram authentication and persisted session status."""
    return await request.app.state.session_manager.get_status()


@router.post("/start", response_model=AuthStatusResponse)
async def start_auth(payload: StartAuthRequest, request: Request) -> AuthStatusResponse:
    """Save Telegram API credentials (if provided) and send an OTP code to the user's phone."""
    require_admin_profile(request)
    return await request.app.state.session_manager.start_login(
        phone=payload.phone,
        api_id=payload.api_id,
        api_hash=payload.api_hash,
    )


@router.post("/verify-code", response_model=AuthStatusResponse)
async def verify_code(payload: VerifyCodeRequest, request: Request) -> AuthStatusResponse:
    """Verify the Telegram OTP code (may transition to 2FA password verification)."""
    require_admin_profile(request)
    return await request.app.state.session_manager.verify_code(payload.code)


@router.post("/verify-password", response_model=AuthStatusResponse)
async def verify_password(payload: VerifyPasswordRequest, request: Request) -> AuthStatusResponse:
    """Complete Telegram two-step verification with the account password."""
    require_admin_profile(request)
    return await request.app.state.session_manager.verify_password(payload.password)


@router.post("/logout", response_model=AuthStatusResponse)
async def logout(request: Request) -> AuthStatusResponse:
    """Log out of Telegram and remove the persisted session."""
    require_admin_profile(request)
    request.app.state.metadata_cache.clear()
    request.app.state.thumbnail_cache.clear()
    request.app.state.hub_store.clear_all()
    return await request.app.state.session_manager.logout()
