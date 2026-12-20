from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request, Response

from app.models import (
    BotButtonKind,
    BotClickRequest,
    BotDialogSummary,
    BotSearchActionResponse,
    BotSearchConfigRequest,
    BotSearchConfigResponse,
    BotSearchRequest,
    HubLibraryResponse,
    HubSettingsRequest,
    HubSourcesUpdateRequest,
    HubStateResponse,
    HubSyncResponse,
    TrackPreferencesRequest,
    WatchlistRequest,
    WatchProgressRequest,
)
from app.routers.profiles import require_admin_profile, resolve_profile_context
from app.services.media_library import MediaNotFoundError

router = APIRouter(prefix="/api/hub", tags=["hub"])


@router.get("/state", response_model=HubStateResponse)
async def get_hub_state(request: Request) -> HubStateResponse:
    """Return TeleFlix setup status and configured source channels."""
    resolve_profile_context(request)
    return await request.app.state.hub_sync.get_state()


@router.post("/setup", response_model=HubSyncResponse)
async def complete_hub_setup(payload: HubSourcesUpdateRequest, request: Request) -> HubSyncResponse:
    """Complete one-time TeleFlix source selection and sync initial metadata."""
    require_admin_profile(request)
    return await request.app.state.hub_sync.configure_sources(
        payload.source_ids,
        require_non_empty=True,
    )


@router.put("/sources", response_model=HubSyncResponse)
async def update_hub_sources(payload: HubSourcesUpdateRequest, request: Request) -> HubSyncResponse:
    """Add, remove, or switch TeleFlix source channels and automatically update the library."""
    require_admin_profile(request)
    return await request.app.state.hub_sync.configure_sources(
        payload.source_ids,
        require_non_empty=False,
    )


@router.post("/sync", response_model=HubSyncResponse)
async def sync_hub_library(
    request: Request,
    load_older: bool = Query(default=False),
) -> HubSyncResponse:
    """Sync new (or older) video messages from configured TeleFlix channels."""
    require_admin_profile(request)
    return await request.app.state.hub_sync.sync_all(load_older=load_older)


@router.get("/library", response_model=HubLibraryResponse)
async def get_hub_library(
    request: Request,
    chat_id: int | None = Query(default=None),
    search: str | None = Query(default=None, max_length=120),
    quality: str | None = Query(default=None, max_length=20),
    watchlist_only: bool = Query(default=False),
) -> HubLibraryResponse:
    """Return Netflix-style TeleFlix rows, hero item, and filtered catalog."""
    profile = resolve_profile_context(request)
    return await request.app.state.hub_sync.get_library(
        profile_id=profile.id,
        chat_id=chat_id,
        search=search,
        quality=quality,
        watchlist_only=watchlist_only,
    )


@router.put("/settings", response_model=HubStateResponse)
async def update_hub_settings(payload: HubSettingsRequest, request: Request) -> HubStateResponse:
    """Save optional TMDB API key and enrich existing TeleFlix catalog."""
    require_admin_profile(request)
    hub_store = request.app.state.hub_store
    hub_sync = request.app.state.hub_sync
    clean_key = payload.tmdb_api_key.strip() if payload.tmdb_api_key else None
    hub_store.set_config("tmdb_api_key", clean_key)
    if clean_key:
        hub_store.reset_tmdb_checks()
        await hub_sync.enrich_pending_tmdb()
    return await hub_sync.get_state()


@router.get("/media/{chat_id}/{message_id}/preview")
async def get_hub_media_preview(chat_id: int, message_id: int, request: Request) -> Response:
    """Serve disk-cached or lazily generated preview image (adjacent poster -> TG thumb -> ffmpeg frame)."""
    preview_extractor = request.app.state.preview_extractor
    cached = preview_extractor.get_cached_preview(chat_id, message_id)
    if cached:
        return Response(
            content=cached,
            media_type="image/jpeg",
            headers={"Cache-Control": "public, max-age=86400", "Content-Length": str(len(cached))},
        )

    hub_store = request.app.state.hub_store
    media_library = request.app.state.media_library
    session_manager = request.app.state.session_manager
    settings = request.app.state.settings

    item = hub_store.get_media_item(chat_id, message_id)
    data: bytes | None = None

    # 1. Adjacent Telegram photo poster (if linked during sync)
    if item and item.get("poster_message_id"):
        try:
            client = await session_manager.get_authorized_client()
            entity = await client.get_entity(chat_id)
            photo_msg = await client.get_messages(entity, ids=int(item["poster_message_id"]))
            if photo_msg is not None:
                raw = await client.download_media(photo_msg, file=bytes)
                if isinstance(raw, (bytes, bytearray)) and len(raw) > 0:
                    data = bytes(raw)
        except Exception:
            data = None

    # 2. Telegram document thumbnail
    if data is None and (item is None or item.get("has_thumbnail")):
        try:
            thumb_bytes, _ = await media_library.get_thumbnail(chat_id, message_id)
            data = thumb_bytes
        except MediaNotFoundError:
            data = None

    # 3. Optional ffmpeg frame extraction via local HTTP Range stream
    if data is None and preview_extractor.ffmpeg_available:
        token_suffix = f"?token={quote(settings.stream_token)}" if settings.stream_token else ""
        base = str(request.base_url).rstrip("/")
        stream_url = f"{base}/api/stream/{chat_id}/{message_id}{token_suffix}"
        duration = item.get("duration_seconds") if item else None
        data = await preview_extractor.extract_frame_from_stream(
            chat_id, message_id, stream_url, duration_seconds=duration
        )

    if not data:
        raise MediaNotFoundError("Preview image not available for this media item.", status_code=404)

    preview_extractor.save_cached_preview(chat_id, message_id, data)
    return Response(
        content=data,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=86400", "Content-Length": str(len(data))},
    )


@router.post("/media/{chat_id}/{message_id}/progress")
async def save_watch_progress(
    chat_id: int,
    message_id: int,
    payload: WatchProgressRequest,
    request: Request,
) -> dict[str, bool]:
    """Persist playback position for Continue Watching."""
    profile = resolve_profile_context(request)
    updated = request.app.state.hub_store.update_watch_progress(
        chat_id=chat_id,
        message_id=message_id,
        position_seconds=payload.position_seconds,
        duration_seconds=payload.duration_seconds,
        profile_id=profile.id,
    )
    if not updated:
        raise MediaNotFoundError("Media item not found in TeleFlix catalog.", status_code=404)
    return {"ok": True}


@router.get("/bots", response_model=list[BotDialogSummary])
async def list_bot_dialogs(request: Request) -> list[BotDialogSummary]:
    """List Telegram bots and groups in the user's chats for bot movie search setup."""
    require_admin_profile(request)
    return await request.app.state.bot_search.list_bot_dialogs()


@router.get("/bot-config", response_model=BotSearchConfigResponse)
async def get_bot_search_config(request: Request) -> BotSearchConfigResponse:
    """Return configured Telegram search bot and destination channel."""
    require_admin_profile(request)
    return request.app.state.bot_search.get_config()


@router.put("/bot-config", response_model=BotSearchConfigResponse)
async def update_bot_search_config(
    payload: BotSearchConfigRequest,
    request: Request,
) -> BotSearchConfigResponse:
    """Save default Telegram search bot and destination channel."""
    require_admin_profile(request)
    return await request.app.state.bot_search.save_config(payload.bot_peer, payload.target_chat_id)


@router.post("/bot-search", response_model=BotSearchActionResponse)
async def search_via_telegram_bot(
    payload: BotSearchRequest,
    request: Request,
) -> BotSearchActionResponse:
    """Send a movie query to the configured Telegram bot and return clickable options or saved videos."""
    profile = resolve_profile_context(request)
    if not profile.is_admin and (payload.bot_peer is not None or payload.target_chat_id is not None):
        raise HTTPException(status_code=403, detail="Only the admin profile can change search bot or channel settings.")

    res = await request.app.state.bot_search.search(
        payload.query,
        bot_peer=payload.bot_peer if profile.is_admin else None,
        target_chat_id=payload.target_chat_id if profile.is_admin else None,
    )
    if not profile.is_admin:
        res.target_chat_title = "Library"
    return res


@router.post("/bot-click", response_model=BotSearchActionResponse)
async def click_telegram_bot_option(
    payload: BotClickRequest,
    request: Request,
) -> BotSearchActionResponse:
    """Click a Telegram bot reply button/link and auto-save delivered videos to the TeleFlix channel."""
    profile = resolve_profile_context(request)
    if not profile.is_admin and payload.target_chat_id is not None:
        raise HTTPException(status_code=403, detail="Only the admin profile can change destination channel settings.")

    res = await request.app.state.bot_search.click_option(
        chat_id=payload.chat_id,
        message_id=payload.message_id,
        row=payload.row,
        col=payload.col,
        kind=payload.kind,
        url=payload.url,
        command=payload.command,
        target_chat_id=payload.target_chat_id if profile.is_admin else None,
    )
    if not profile.is_admin:
        res.target_chat_title = "Library"
    return res


@router.post("/media/{chat_id}/{message_id}/watchlist")
async def toggle_watchlist(
    chat_id: int,
    message_id: int,
    payload: WatchlistRequest,
    request: Request,
) -> dict[str, bool]:
    """Add or remove a movie from My List."""
    profile = resolve_profile_context(request)
    updated = request.app.state.hub_store.set_watchlist(
        chat_id=chat_id,
        message_id=message_id,
        in_watchlist=payload.in_watchlist,
        profile_id=profile.id,
    )
    if not updated:
        raise MediaNotFoundError("Media item not found in TeleFlix catalog.", status_code=404)
    return {"ok": True, "in_watchlist": payload.in_watchlist}


@router.post("/media/{chat_id}/{message_id}/tracks")
async def save_track_preferences(
    chat_id: int,
    message_id: int,
    payload: TrackPreferencesRequest,
    request: Request,
) -> dict[str, bool]:
    """Persist selected audio track and subtitle track for a movie."""
    profile = resolve_profile_context(request)
    updated = request.app.state.hub_store.update_track_preferences(
        chat_id=chat_id,
        message_id=message_id,
        audio_idx=payload.audio_idx,
        subtitle_idx=payload.subtitle_idx,
        profile_id=profile.id,
    )
    if not updated:
        raise MediaNotFoundError("Media item not found in TeleFlix catalog.", status_code=404)
    return {"ok": True}
