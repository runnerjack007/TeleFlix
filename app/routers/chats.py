from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request, Response

from app.models import ChatListResponse, ChatType, MediaItem, MediaLibraryResponse
from app.routers.profiles import require_admin_profile

router = APIRouter(prefix="/api/chats", tags=["chats"])


@router.get("", response_model=ChatListResponse)
async def list_chats(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    search: str | None = Query(default=None, max_length=100),
    chat_type: str | None = Query(default=None, description="Comma-separated chat types: private,group,supergroup,channel,saved"),
) -> ChatListResponse:
    """List Telegram chats, groups, private channels, and Saved Messages."""
    require_admin_profile(request)
    chat_types: set[ChatType] | None = None
    if chat_type:
        try:
            chat_types = {ChatType(part.strip()) for part in chat_type.split(",") if part.strip()}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"Invalid chat_type filter: {chat_type}") from exc

    library = request.app.state.media_library
    return await library.list_chats(
        limit=limit,
        offset=offset,
        search=search,
        chat_types=chat_types or None,
    )


@router.get("/{chat_id}/media", response_model=MediaLibraryResponse)
async def list_chat_media(
    chat_id: int,
    request: Request,
    limit: int = Query(default=24, ge=1, le=100),
    offset_id: int = Query(default=0, ge=0),
    search: str | None = Query(default=None, max_length=120),
) -> MediaLibraryResponse:
    """Retrieve paginated video/document media metadata for a selected Telegram chat."""
    require_admin_profile(request)
    settings = request.app.state.settings
    bounded_limit = min(limit, settings.max_page_size)
    library = request.app.state.media_library
    return await library.get_chat_media(
        chat_id=chat_id,
        limit=bounded_limit,
        offset_id=offset_id,
        search=search,
    )


@router.get("/{chat_id}/messages/{message_id}", response_model=MediaItem)
async def get_media_item(chat_id: int, message_id: int, request: Request) -> MediaItem:
    """Retrieve metadata for a single streamable Telegram video message."""
    require_admin_profile(request)
    library = request.app.state.media_library
    record = await library.get_media_record(chat_id, message_id)
    return library._to_media_item(record.chat_id, record.chat_name, record.message, record.video)


@router.get("/{chat_id}/messages/{message_id}/thumbnail")
async def get_media_thumbnail(chat_id: int, message_id: int, request: Request) -> Response:
    """Lazily fetch and return the thumbnail image for a Telegram video message."""
    library = request.app.state.media_library
    data, media_type = await library.get_thumbnail(chat_id, message_id)
    return Response(
        content=data,
        media_type=media_type,
        headers={
            "Cache-Control": "public, max-age=86400",
            "Content-Length": str(len(data)),
        },
    )
