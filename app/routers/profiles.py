from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from app.models import (
    ProfileCreateRequest,
    ProfileListResponse,
    ProfileSelectRequest,
    ProfileSelectResponse,
    ProfileSummary,
    ProfileUpdateRequest,
)

router = APIRouter(prefix="/api/profiles", tags=["profiles"])


def resolve_optional_profile(request: Request) -> ProfileSummary | None:
    """Resolve the active profile from X-Profile-Token without failing if missing."""
    hub_store = request.app.state.hub_store
    token = request.headers.get("X-Profile-Token")
    if token:
        found = hub_store.get_profile_by_token(token)
        if found is not None:
            return ProfileSummary(**found)
    return None


def resolve_profile_context(request: Request) -> ProfileSummary:
    """Resolve active profile, defaulting to the sole un-PINned Admin profile in single-user mode."""
    profile = resolve_optional_profile(request)
    if profile is not None:
        return profile

    hub_store = request.app.state.hub_store
    profiles = hub_store.list_profiles()
    if len(profiles) == 1 and not profiles[0]["has_pin"]:
        return ProfileSummary(**profiles[0])

    raise HTTPException(status_code=401, detail="Profile selection required.")


def require_admin_profile(request: Request) -> ProfileSummary:
    """Require an active Admin profile."""
    profile = resolve_profile_context(request)
    if not profile.is_admin:
        raise HTTPException(status_code=403, detail="Only the admin profile can perform this action.")
    return profile


@router.get("", response_model=ProfileListResponse)
async def list_profiles(request: Request) -> ProfileListResponse:
    """List configured TeleFlix profiles (without sensitive PIN hashes) and selection state."""
    hub_store = request.app.state.hub_store
    raw_profiles = hub_store.list_profiles()
    profiles = [ProfileSummary(**p) for p in raw_profiles]

    active = resolve_optional_profile(request)
    if active is None and len(profiles) == 1 and not profiles[0].has_pin:
        active = profiles[0]

    selection_required = active is None and (
        len(profiles) > 1 or any(p.is_admin and p.has_pin for p in profiles)
    )
    return ProfileListResponse(
        profiles=profiles,
        active_profile=active,
        selection_required=selection_required,
    )


@router.post("/{profile_id}/select", response_model=ProfileSelectResponse)
async def select_profile(
    profile_id: int,
    payload: ProfileSelectRequest,
    request: Request,
) -> ProfileSelectResponse:
    """Select a profile (verifying optional PIN) and issue a profile session token."""
    hub_store = request.app.state.hub_store
    profile = hub_store.get_profile(profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="Profile not found.")
    if profile["has_pin"] and not hub_store.verify_profile_pin(profile_id, payload.pin):
        raise HTTPException(status_code=403, detail="Incorrect PIN.")

    token = hub_store.create_profile_session(profile_id)
    return ProfileSelectResponse(
        profile=ProfileSummary(**profile),
        profile_token=token,
    )


@router.post("", response_model=ProfileSummary)
async def create_profile(
    payload: ProfileCreateRequest,
    request: Request,
) -> ProfileSummary:
    """Create a new family/viewer profile (Admin only)."""
    require_admin_profile(request)
    hub_store = request.app.state.hub_store
    try:
        created = hub_store.create_profile(
            name=payload.name,
            avatar_color=payload.avatar_color,
            pin=payload.pin,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ProfileSummary(**created)


@router.put("/{profile_id}", response_model=ProfileSummary)
async def update_profile(
    profile_id: int,
    payload: ProfileUpdateRequest,
    request: Request,
) -> ProfileSummary:
    """Update a profile's name, color, or optional PIN (Admin only)."""
    require_admin_profile(request)
    hub_store = request.app.state.hub_store
    current_token = request.headers.get("X-Profile-Token")
    try:
        updated = hub_store.update_profile(
            profile_id,
            name=payload.name,
            avatar_color=payload.avatar_color,
            pin=payload.pin,
            clear_pin=payload.clear_pin,
            except_token=current_token,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="Profile not found.")
    return ProfileSummary(**updated)


@router.delete("/{profile_id}")
async def delete_profile(profile_id: int, request: Request) -> dict[str, bool]:
    """Delete a non-admin profile and its watch history (Admin only)."""
    require_admin_profile(request)
    hub_store = request.app.state.hub_store
    try:
        deleted = hub_store.delete_profile(profile_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Profile not found.")
    return {"deleted": True}
