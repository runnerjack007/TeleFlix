from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from pydantic import BaseModel, Field


class AuthState(StrEnum):
    UNCONFIGURED = "unconfigured"
    DISCONNECTED = "disconnected"
    AWAITING_CODE = "awaiting_code"
    AWAITING_PASSWORD = "awaiting_password"
    AUTHORIZED = "authorized"


class UserSummary(BaseModel):
    id: int
    first_name: str | None = None
    last_name: str | None = None
    username: str | None = None
    phone: str | None = None


class AuthStatusResponse(BaseModel):
    state: AuthState
    has_credentials: bool
    has_session_file: bool
    phone: str | None = None
    user: UserSummary | None = None
    message: str | None = None


class StartAuthRequest(BaseModel):
    api_id: int | None = Field(default=None, gt=0)
    api_hash: str | None = Field(default=None, min_length=10)
    phone: str = Field(..., min_length=5, description="Phone number in international format, e.g. +15551234567")


class VerifyCodeRequest(BaseModel):
    code: str = Field(..., min_length=3, max_length=16)


class VerifyPasswordRequest(BaseModel):
    password: str = Field(..., min_length=1)


class ChatType(StrEnum):
    PRIVATE = "private"
    GROUP = "group"
    SUPERGROUP = "supergroup"
    CHANNEL = "channel"
    SAVED = "saved"


class ChatSummary(BaseModel):
    id: int
    title: str
    chat_type: ChatType
    username: str | None = None
    unread_count: int = 0
    is_creator: bool = False
    is_verified: bool = False
    participants_count: int | None = None
    last_message_date: datetime | None = None


class ChatListResponse(BaseModel):
    items: list[ChatSummary]
    total: int
    limit: int
    offset: int
    has_more: bool


class MediaItem(BaseModel):
    message_id: int
    chat_id: int
    chat_name: str
    file_name: str
    file_size: int
    mime_type: str
    resolved_mime_type: str
    upload_date: datetime
    duration_seconds: float | None = None
    width: int | None = None
    height: int | None = None
    caption: str | None = None
    has_thumbnail: bool = False
    thumbnail_url: str | None = None
    streamable: bool = True
    browser_playable: bool = True
    streaming_note: str | None = None
    stream_url: str
    external_stream_url: str
    is_document: bool = False


class MediaLibraryResponse(BaseModel):
    chat_id: int
    chat_name: str
    items: list[MediaItem]
    limit: int
    offset_id: int
    next_offset_id: int | None = None
    has_more: bool
    scanned_messages: int


class HubSource(BaseModel):
    chat_id: int
    title: str
    chat_type: str
    username: str | None = None
    last_synced_msg_id: int = 0
    oldest_scanned_msg_id: int = 0
    item_count: int = 0
    added_at: str
    last_synced_at: str | None = None


class HubSourcesUpdateRequest(BaseModel):
    source_ids: list[int] = Field(default_factory=list)


class HubStateResponse(BaseModel):
    setup_completed: bool
    sources: list[HubSource]
    total_items: int
    syncing: bool = False
    last_synced_at: str | None = None
    tmdb_configured: bool = False
    ffmpeg_available: bool = False


class HubSettingsRequest(BaseModel):
    tmdb_api_key: str | None = None


class HubMediaItem(BaseModel):
    chat_id: int
    message_id: int
    chat_name: str
    file_name: str
    clean_title: str
    release_year: int | None = None
    quality: str | None = None
    tags: list[str] = Field(default_factory=list)
    file_size: int
    mime_type: str
    resolved_mime_type: str
    upload_date: str
    duration_seconds: float | None = None
    width: int | None = None
    height: int | None = None
    caption: str | None = None
    has_thumbnail: bool = False
    thumbnail_url: str | None = None
    poster_message_id: int | None = None
    tmdb_id: int | None = None
    tmdb_poster_url: str | None = None
    tmdb_backdrop_url: str | None = None
    tmdb_overview: str | None = None
    tmdb_rating: float | None = None
    tmdb_genres: list[str] = Field(default_factory=list)
    preview_url: str | None = None
    browser_playable: bool = True
    streaming_note: str | None = None
    stream_url: str
    external_stream_url: str
    is_document: bool = False
    watch_position_seconds: float = 0.0
    watch_duration_seconds: float | None = None
    progress_percent: float = 0.0
    last_watched_at: str | None = None
    in_watchlist: bool = False
    selected_audio_idx: int = 0
    selected_subtitle_idx: int | None = None


class HubRow(BaseModel):
    key: str
    title: str
    items: list[HubMediaItem]


class HubLibraryResponse(BaseModel):
    setup_completed: bool
    sources: list[HubSource]
    hero: HubMediaItem | None = None
    continue_watching: list[HubMediaItem] = Field(default_factory=list)
    watchlist: list[HubMediaItem] = Field(default_factory=list)
    recent: list[HubMediaItem] = Field(default_factory=list)
    rows: list[HubRow] = Field(default_factory=list)
    items: list[HubMediaItem] = Field(default_factory=list)
    total: int = 0


class HubSyncResponse(BaseModel):
    synced_sources: int
    new_items_indexed: int
    total_items: int
    sources: list[HubSource]


class WatchProgressRequest(BaseModel):
    position_seconds: float = Field(..., ge=0)
    duration_seconds: float | None = Field(default=None, ge=0)


class WatchlistRequest(BaseModel):
    in_watchlist: bool


class TrackPreferencesRequest(BaseModel):
    audio_idx: int | None = Field(default=None, ge=0)
    subtitle_idx: int | None = Field(default=None, ge=-1)


class HlsAudioTrack(BaseModel):
    index: int
    stream_index: int
    codec: str
    language: str | None = None
    title: str | None = None
    channels: int | None = None
    label: str


class HlsSubtitleTrack(BaseModel):
    index: int
    stream_index: int
    codec: str
    language: str | None = None
    title: str | None = None
    is_text: bool
    label: str


class HlsTracksResponse(BaseModel):
    chat_id: int
    message_id: int
    duration_seconds: float
    video_codec: str | None = None
    ffmpeg_available: bool
    hls_master_url: str
    audio_tracks: list[HlsAudioTrack] = Field(default_factory=list)
    subtitle_tracks: list[HlsSubtitleTrack] = Field(default_factory=list)


class BotButtonKind(StrEnum):
    CALLBACK = "callback"
    START_LINK = "start_link"
    URL = "url"
    COMMAND = "command"


class BotButtonOption(BaseModel):
    row: int = 0
    col: int = 0
    text: str
    kind: BotButtonKind
    url: str | None = None
    command: str | None = None


class BotSearchMessage(BaseModel):
    chat_id: int
    message_id: int
    text: str
    buttons: list[BotButtonOption] = Field(default_factory=list)


class BotDialogSummary(BaseModel):
    id: int
    title: str
    username: str | None = None
    kind: str


class BotSearchConfigResponse(BaseModel):
    bot_peer: str | None = None
    bot_title: str | None = None
    target_chat_id: int | None = None
    target_chat_title: str | None = None


class BotSearchConfigRequest(BaseModel):
    bot_peer: str | None = None
    target_chat_id: int | None = None


class BotSearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=200)
    bot_peer: str | None = None
    target_chat_id: int | None = None


class BotClickRequest(BaseModel):
    chat_id: int
    message_id: int
    row: int = Field(default=0, ge=0)
    col: int = Field(default=0, ge=0)
    kind: BotButtonKind = BotButtonKind.CALLBACK
    url: str | None = None
    command: str | None = None
    target_chat_id: int | None = None


class BotSearchActionResponse(BaseModel):
    status: str
    callback_notice: str | None = None
    message: BotSearchMessage | None = None
    saved_items: list[HubMediaItem] = Field(default_factory=list)
    target_chat_id: int | None = None
    target_chat_title: str | None = None


class ProfileSummary(BaseModel):
    id: int
    name: str
    avatar_color: str = "#e50914"
    is_admin: bool = False
    has_pin: bool = False


class ProfileListResponse(BaseModel):
    profiles: list[ProfileSummary]
    active_profile: ProfileSummary | None = None
    selection_required: bool = False


class ProfileCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=32)
    avatar_color: str = Field(default="#e50914", max_length=20)
    pin: str | None = Field(default=None, max_length=12)


class ProfileUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=32)
    avatar_color: str | None = Field(default=None, max_length=20)
    pin: str | None = Field(default=None, max_length=12)
    clear_pin: bool = False


class ProfileSelectRequest(BaseModel):
    pin: str | None = Field(default=None, max_length=12)


class ProfileSelectResponse(BaseModel):
    profile: ProfileSummary
    profile_token: str
