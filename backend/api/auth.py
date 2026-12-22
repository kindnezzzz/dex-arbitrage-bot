"""Administrative authentication.

All state-changing or administrative endpoints require the X-Admin-Token
header to match the ADMIN_API_TOKEN environment variable. When the token is
unset, administration is disabled outright: no live-trading activation or
setting change can ever happen through an unauthenticated request.
"""
from fastapi import Header, HTTPException, status

from backend.config.settings import get_settings
from backend.database import repository


def require_admin(x_admin_token: str = Header(default="")) -> str:
    settings = get_settings()
    if not settings.admin_api_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Administration disabled: ADMIN_API_TOKEN is not configured on the server.",
        )
    if x_admin_token != settings.admin_api_token:
        repository.audit("auth.rejected", actor="unknown", detail="Invalid admin token presented")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid admin token")
    return "admin"


def admin_enabled() -> bool:
    return bool(get_settings().admin_api_token)
