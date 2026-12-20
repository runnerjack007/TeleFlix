from __future__ import annotations

import asyncio
import json
import logging
from typing import Any
from urllib.parse import quote

from telethon import errors, events
from telethon.tl import types

from app.config import Settings
from app.models import (
    ChatType,
    HubLibraryResponse,
    HubMediaItem,
    HubRow,
    HubSource,
    HubStateResponse,
    HubSyncResponse,
)
from app.services.cache import MediaMetadataCache
from app.services.hub_store import HubStore
from app.services.media_inspector import inspect_video_message
from app.services.media_library import MediaNotFoundError
from app.services.preview_extractor import PreviewExtractor
from app.services.telegram_client import TelegramAuthError, TelegramSessionManager
from app.services.title_parser import parse_media_title
from app.services.tmdb import TmdbClient

logger = logging.getLogger(__name__)


class HubSyncService:
    """Synchronizes selected Telegram channels/chats into the local SQLite TeleFlix catalog."""

    def __init__(
        self,
        settings: Settings,
        session_manager: TelegramSessionManager,
        hub_store: HubStore,
        metadata_cache: MediaMetadataCache,
        preview_extractor: PreviewExtractor | None = None,
        tmdb_client: TmdbClient | None = None,
    ) -> None:
        self.settings = settings
        self.session_manager = session_manager
        self.hub_store = hub_store
        self.metadata_cache = metadata_cache
        self.preview_extractor = preview_extractor or PreviewExtractor(settings)
        self.tmdb_client = tmdb_client or TmdbClient()
        self._sync_lock = asyncio.Lock()
        self._syncing = False
        self._listener_client_id: int | None = None
        self._recent_photo_by_chat: dict[int, tuple[int, Any, int | None]] = {}

    def get_effective_tmdb_key(self) -> str | None:
        return self.settings.tmdb_api_key or self.hub_store.get_config("tmdb_api_key")

    @staticmethod
    def _classify_entity(entity: object, chat_id: int) -> tuple[str, ChatType, str | None]:
        if isinstance(entity, types.User):
            if getattr(entity, "is_self", False):
                return ("Saved Messages", ChatType.SAVED, getattr(entity, "username", None))
            full_name = " ".join(
                p for p in (getattr(entity, "first_name", None), getattr(entity, "last_name", None)) if p
            ).strip()
            title = full_name or getattr(entity, "username", None) or f"User {chat_id}"
            return (title, ChatType.PRIVATE, getattr(entity, "username", None))
        if isinstance(entity, types.Chat):
            return (getattr(entity, "title", None) or f"Group {chat_id}", ChatType.GROUP, None)
        if isinstance(entity, types.Channel):
            ctype = ChatType.SUPERGROUP if getattr(entity, "megagroup", False) else ChatType.CHANNEL
            title = getattr(entity, "title", None) or getattr(entity, "username", None) or f"Channel {chat_id}"
            return (title, ctype, getattr(entity, "username", None))
        return (f"Chat {chat_id}", ChatType.PRIVATE, None)

    def _build_record_dict(
        self,
        chat_id: int,
        chat_name: str,
        message: Any,
        poster_message_id: int | None = None,
    ) -> dict[str, Any] | None:
        inspected = inspect_video_message(message)
        if inspected is None:
            return None

        caption = getattr(message, "message", None) or getattr(message, "text", None) or None
        if isinstance(caption, str):
            caption = caption.strip() or None

        parsed = parse_media_title(inspected.file_name, caption)
        self.metadata_cache.set(chat_id, inspected.message_id, chat_name, message, inspected)

        upload_dt = getattr(message, "date", None)
        upload_iso = upload_dt.isoformat() if upload_dt else ""

        return {
            "chat_id": chat_id,
            "message_id": inspected.message_id,
            "chat_name": chat_name,
            "file_name": inspected.file_name,
            "clean_title": parsed.clean_title,
            "release_year": parsed.release_year,
            "quality": parsed.quality,
            "tags_json": json.dumps(parsed.tags),
            "file_size": inspected.file_size,
            "mime_type": inspected.mime_type,
            "resolved_mime_type": inspected.resolved_mime_type,
            "upload_date": upload_iso,
            "duration_seconds": inspected.duration_seconds,
            "width": inspected.width,
            "height": inspected.height,
            "caption": caption,
            "has_thumbnail": 1 if inspected.has_thumbnail else 0,
            "is_document": 1 if inspected.is_document else 0,
            "browser_playable": 1 if inspected.browser_playable else 0,
            "streaming_note": inspected.streaming_note,
            "poster_message_id": poster_message_id,
        }

    @staticmethod
    def _is_photo_message(message: Any) -> bool:
        return isinstance(getattr(message, "media", None), types.MessageMediaPhoto)

    @classmethod
    def _match_adjacent_posters(cls, messages: list[Any]) -> dict[int, int]:
        """Link nearby Telegram photo messages (posters) to video messages in the same chat."""
        ordered = sorted(messages, key=lambda m: int(m.id))
        poster_map: dict[int, int] = {}

        for idx, msg in enumerate(ordered):
            if inspect_video_message(msg) is None:
                continue
            vid_id = int(msg.id)
            vid_group = getattr(msg, "grouped_id", None)
            vid_date = getattr(msg, "date", None)

            # Check immediate neighbors (preceding first, then following)
            for neighbor_idx in (idx - 1, idx + 1):
                if neighbor_idx < 0 or neighbor_idx >= len(ordered):
                    continue
                nb = ordered[neighbor_idx]
                if not cls._is_photo_message(nb):
                    continue
                nb_group = getattr(nb, "grouped_id", None)
                if vid_group is not None and nb_group == vid_group:
                    poster_map[vid_id] = int(nb.id)
                    break
                nb_date = getattr(nb, "date", None)
                id_diff = abs(vid_id - int(nb.id))
                time_diff = abs((vid_date - nb_date).total_seconds()) if (vid_date and nb_date) else 0
                if id_diff <= 2 and time_diff <= 180:
                    poster_map[vid_id] = int(nb.id)
                    break

        return poster_map

    def _row_to_hub_item(self, row: dict[str, Any]) -> HubMediaItem:
        chat_id = int(row["chat_id"])
        msg_id = int(row["message_id"])
        file_name = row["file_name"]
        safe_name = quote(file_name, safe="._-")
        token_suffix = f"?token={quote(self.settings.stream_token)}" if self.settings.stream_token else ""

        pos = float(row.get("watch_position_seconds") or 0.0)
        dur = row.get("watch_duration_seconds") or row.get("duration_seconds")
        dur_f = float(dur) if dur else None
        pct = min(100.0, round((pos / dur_f) * 100.0, 1)) if dur_f and dur_f > 0 and pos > 0 else 0.0

        has_thumb = bool(row.get("has_thumbnail"))
        poster_msg_id = row.get("poster_message_id")
        can_preview = bool(has_thumb or poster_msg_id or self.preview_extractor.ffmpeg_available)
        preview_url = f"/api/hub/media/{chat_id}/{msg_id}/preview" if can_preview else None

        return HubMediaItem(
            chat_id=chat_id,
            message_id=msg_id,
            chat_name=row["chat_name"],
            file_name=file_name,
            clean_title=row["clean_title"],
            release_year=row.get("release_year"),
            quality=row.get("quality"),
            tags=list(row.get("tags") or []),
            file_size=int(row["file_size"]),
            mime_type=row["mime_type"],
            resolved_mime_type=row["resolved_mime_type"],
            upload_date=row["upload_date"],
            duration_seconds=row.get("duration_seconds"),
            width=row.get("width"),
            height=row.get("height"),
            caption=row.get("caption"),
            has_thumbnail=has_thumb,
            thumbnail_url=f"/api/chats/{chat_id}/messages/{msg_id}/thumbnail" if has_thumb else None,
            poster_message_id=poster_msg_id,
            tmdb_id=row.get("tmdb_id"),
            tmdb_poster_url=row.get("tmdb_poster_url"),
            tmdb_backdrop_url=row.get("tmdb_backdrop_url"),
            tmdb_overview=row.get("tmdb_overview"),
            tmdb_rating=row.get("tmdb_rating"),
            tmdb_genres=list(row.get("tmdb_genres") or []),
            preview_url=preview_url,
            browser_playable=bool(row.get("browser_playable")),
            streaming_note=row.get("streaming_note"),
            stream_url=f"/api/stream/{chat_id}/{msg_id}{token_suffix}",
            external_stream_url=f"/stream/{chat_id}/{msg_id}/{safe_name}{token_suffix}",
            is_document=bool(row.get("is_document")),
            watch_position_seconds=pos,
            watch_duration_seconds=dur_f,
            progress_percent=pct,
            last_watched_at=row.get("last_watched_at"),
            in_watchlist=bool(row.get("in_watchlist")),
            selected_audio_idx=int(row.get("selected_audio_idx") or 0),
            selected_subtitle_idx=row.get("selected_subtitle_idx"),
        )

    async def ensure_live_listener(self) -> None:
        """Attach Telethon NewMessage/MessageDeleted listeners once per authorized client."""
        try:
            client = await self.session_manager.get_authorized_client()
        except TelegramAuthError:
            return

        cid = id(client)
        if self._listener_client_id == cid:
            return

        async def _on_new_message(event: events.NewMessage.Event) -> None:
            chat_id = event.chat_id
            if chat_id is None:
                return
            cid_int = int(chat_id)
            source = self.hub_store.get_source(cid_int)
            if source is None:
                return

            if self._is_photo_message(event.message):
                self._recent_photo_by_chat[cid_int] = (
                    int(event.message.id),
                    getattr(event.message, "date", None),
                    getattr(event.message, "grouped_id", None),
                )
                return

            poster_msg_id: int | None = None
            recent_photo = self._recent_photo_by_chat.get(cid_int)
            if recent_photo:
                p_id, p_date, p_group = recent_photo
                v_group = getattr(event.message, "grouped_id", None)
                v_date = getattr(event.message, "date", None)
                if (v_group is not None and p_group == v_group) or (
                    abs(int(event.message.id) - p_id) <= 2
                    and (not (p_date and v_date) or abs((v_date - p_date).total_seconds()) <= 180)
                ):
                    poster_msg_id = p_id

            record = self._build_record_dict(cid_int, source["title"], event.message, poster_message_id=poster_msg_id)
            if record is not None:
                self.hub_store.upsert_media_items([record])
                self.hub_store.update_source_sync_cursor(
                    cid_int,
                    last_synced_msg_id=int(event.message.id),
                )
                await self.enrich_pending_tmdb()
                logger.info(
                    "Live-indexed new video msg_id=%s in hub source chat_id=%s",
                    event.message.id,
                    chat_id,
                )

        async def _on_deleted(event: events.MessageDeleted.Event) -> None:
            deleted_ids = [int(mid) for mid in getattr(event, "deleted_ids", []) or []]
            if not deleted_ids:
                return
            chat_id = getattr(event, "chat_id", None)
            self.hub_store.delete_media_messages(int(chat_id) if chat_id is not None else None, deleted_ids)

        client.add_event_handler(_on_new_message, events.NewMessage())
        client.add_event_handler(_on_deleted, events.MessageDeleted())
        self._listener_client_id = cid

    async def get_state(self) -> HubStateResponse:
        sources_raw = self.hub_store.list_sources()
        sources = [HubSource(**s) for s in sources_raw]
        total_items = sum(s.item_count for s in sources)
        last_synced = max((s.last_synced_at for s in sources if s.last_synced_at), default=None)
        return HubStateResponse(
            setup_completed=self.hub_store.is_setup_completed(),
            sources=sources,
            total_items=total_items,
            syncing=self._syncing,
            last_synced_at=last_synced,
            tmdb_configured=bool(self.get_effective_tmdb_key()),
            ffmpeg_available=self.preview_extractor.ffmpeg_available,
        )

    async def index_forwarded_message(self, chat_id: int, chat_name: str, message: Any) -> HubMediaItem | None:
        """Immediately index a newly copied/forwarded video message into the hub catalog."""
        record = self._build_record_dict(int(chat_id), chat_name, message)
        if record is None:
            return None
        self.hub_store.upsert_media_items([record])
        self.hub_store.update_source_sync_cursor(int(chat_id), last_synced_msg_id=int(message.id))
        await self.enrich_pending_tmdb()
        row = self.hub_store.get_media_item(int(chat_id), int(message.id))
        return self._row_to_hub_item(row) if row else None

    async def configure_sources(self, source_ids: list[int], *, require_non_empty: bool = False) -> HubSyncResponse:
        """Update selected TeleFlix channels/chats and immediately sync the library."""
        unique_ids = list(dict.fromkeys(int(cid) for cid in source_ids))
        if require_non_empty and not unique_ids:
            raise MediaNotFoundError("Select at least one channel or chat for TeleFlix.", status_code=400)

        client = await self.session_manager.get_authorized_client()
        await self.ensure_live_listener()

        inaccessible_errors = (
            ValueError,
            errors.PeerIdInvalidError,
            errors.ChannelPrivateError,
            errors.ChatForbiddenError,
            errors.UserBannedInChannelError,
            errors.ChannelInvalidError,
        )
        resolved_sources: list[dict[str, Any]] = []
        skipped_ids: list[int] = []
        for chat_id in unique_ids:
            try:
                entity = await client.get_entity(chat_id)
            except inaccessible_errors as exc:
                logger.warning("Skipping inaccessible chat_id=%s while configuring sources: %s", chat_id, exc)
                skipped_ids.append(chat_id)
                continue
            title, chat_type, username = self._classify_entity(entity, chat_id)
            resolved_sources.append(
                {
                    "chat_id": chat_id,
                    "title": title,
                    "chat_type": chat_type.value,
                    "username": username,
                }
            )

        if unique_ids and not resolved_sources:
            raise MediaNotFoundError(
                "None of the selected channels or chats are currently accessible.",
                status_code=404,
            )

        self.hub_store.replace_sources(resolved_sources)
        return await self.sync_all(load_older=False)

    async def _sync_single_source(
        self,
        client: Any,
        source: dict[str, Any],
        *,
        load_older: bool = False,
        initial_scan_limit: int = 300,
    ) -> int:
        chat_id = int(source["chat_id"])
        chat_name = source["title"]
        last_synced = int(source.get("last_synced_msg_id") or 0)
        oldest_scanned = int(source.get("oldest_scanned_msg_id") or 0)

        try:
            entity = await client.get_entity(chat_id)
        except (
            ValueError,
            errors.PeerIdInvalidError,
            errors.ChannelPrivateError,
            errors.ChatForbiddenError,
            errors.UserBannedInChannelError,
            errors.ChannelInvalidError,
        ) as exc:
            logger.warning("Skipping inaccessible hub source chat_id=%s: %s", chat_id, exc)
            return 0

        iter_kwargs: dict[str, Any] = {"limit": initial_scan_limit}
        if load_older and oldest_scanned > 0:
            iter_kwargs["offset_id"] = oldest_scanned
        elif not load_older and last_synced > 0:
            iter_kwargs["min_id"] = last_synced

        scanned_messages: list[Any] = []
        max_seen = last_synced
        min_seen = oldest_scanned if oldest_scanned > 0 else 0

        try:
            async for message in client.iter_messages(entity, **iter_kwargs):
                mid = int(message.id)
                if mid > max_seen:
                    max_seen = mid
                if min_seen == 0 or mid < min_seen:
                    min_seen = mid
                scanned_messages.append(message)
        except errors.FloodWaitError as exc:
            raise TelegramAuthError(
                f"Telegram rate limit hit while syncing '{chat_name}'. Retry in {exc.seconds}s.",
                status_code=429,
            ) from exc

        poster_map = self._match_adjacent_posters(scanned_messages)
        records: list[dict[str, Any]] = []
        for message in scanned_messages:
            rec = self._build_record_dict(
                chat_id,
                chat_name,
                message,
                poster_message_id=poster_map.get(int(message.id)),
            )
            if rec is not None:
                records.append(rec)

        upserted = self.hub_store.upsert_media_items(records)
        self.hub_store.update_source_sync_cursor(
            chat_id,
            last_synced_msg_id=max_seen if max_seen > 0 else None,
            oldest_scanned_msg_id=min_seen if min_seen > 0 else None,
        )
        return upserted

    async def enrich_pending_tmdb(self, limit: int = 50) -> int:
        """Enrich un-checked TeleFlix items with TMDB posters, backdrops, ratings, and genres."""
        api_key = self.get_effective_tmdb_key()
        if not api_key:
            return 0

        pending = [r for r in self.hub_store.list_media() if not r.get("tmdb_checked")][:limit]
        if not pending:
            return 0

        sem = asyncio.Semaphore(4)
        enriched = 0

        async def _enrich_one(row: dict[str, Any]) -> None:
            nonlocal enriched
            async with sem:
                meta = await self.tmdb_client.lookup(
                    api_key,
                    row["clean_title"],
                    row.get("release_year"),
                )
            if meta is not None:
                self.hub_store.update_tmdb_metadata(
                    int(row["chat_id"]),
                    int(row["message_id"]),
                    tmdb_id=meta.tmdb_id,
                    tmdb_media_type=meta.media_type,
                    tmdb_poster_url=meta.poster_url,
                    tmdb_backdrop_url=meta.backdrop_url,
                    tmdb_overview=meta.overview,
                    tmdb_rating=meta.rating,
                    tmdb_genres=meta.genres,
                )
                enriched += 1
            else:
                self.hub_store.update_tmdb_metadata(
                    int(row["chat_id"]),
                    int(row["message_id"]),
                    tmdb_id=None,
                    tmdb_media_type=None,
                    tmdb_poster_url=None,
                    tmdb_backdrop_url=None,
                    tmdb_overview=None,
                    tmdb_rating=None,
                    tmdb_genres=[],
                )

        await asyncio.gather(*(_enrich_one(r) for r in pending))
        return enriched

    async def sync_all(self, *, load_older: bool = False) -> HubSyncResponse:
        """Incrementally sync all configured TeleFlix channels/chats."""
        async with self._sync_lock:
            self._syncing = True
            try:
                client = await self.session_manager.get_authorized_client()
                await self.ensure_live_listener()
                sources = self.hub_store.list_sources()
                total_new = 0
                for src in sources:
                    total_new += await self._sync_single_source(client, src, load_older=load_older)

                await self.enrich_pending_tmdb()

                updated_sources = [HubSource(**s) for s in self.hub_store.list_sources()]
                total_items = sum(s.item_count for s in updated_sources)
                return HubSyncResponse(
                    synced_sources=len(updated_sources),
                    new_items_indexed=total_new,
                    total_items=total_items,
                    sources=updated_sources,
                )
            finally:
                self._syncing = False

    async def get_library(
        self,
        *,
        profile_id: int = 1,
        chat_id: int | None = None,
        search: str | None = None,
        quality: str | None = None,
        watchlist_only: bool = False,
    ) -> HubLibraryResponse:
        """Build Netflix-style TeleFlix payload from the local SQLite catalog."""
        await self.ensure_live_listener()
        if self.get_effective_tmdb_key():
            await self.enrich_pending_tmdb()
        setup_completed = self.hub_store.is_setup_completed()
        sources = [HubSource(**s) for s in self.hub_store.list_sources()]

        raw_all = self.hub_store.list_media(profile_id=profile_id)
        all_items = [self._row_to_hub_item(r) for r in raw_all]

        # Filtered flat items for search/filter views
        if chat_id is None and not search and not quality and not watchlist_only:
            filtered_items = all_items
        else:
            raw_filtered = self.hub_store.list_media(
                profile_id=profile_id,
                chat_id=chat_id,
                search=search,
                quality=quality,
                watchlist_only=watchlist_only,
            )
            filtered_items = [self._row_to_hub_item(r) for r in raw_filtered]

        # Hero: newest item with TMDB backdrop or thumbnail, fallback to newest item
        hero = next(
            (item for item in all_items if item.tmdb_backdrop_url or item.tmdb_poster_url or item.preview_url),
            all_items[0] if all_items else None,
        )

        continue_watching = sorted(
            [
                item
                for item in all_items
                if item.watch_position_seconds >= 5.0 and item.progress_percent < 95.0 and item.last_watched_at
            ],
            key=lambda i: i.last_watched_at or "",
            reverse=True,
        )[:20]

        watchlist = [item for item in all_items if item.in_watchlist]
        recent = all_items[:24]

        rows: list[HubRow] = []
        if continue_watching:
            rows.append(HubRow(key="continue", title="Continue Watching", items=continue_watching))
        if watchlist:
            rows.append(HubRow(key="watchlist", title="My List", items=watchlist))
        if recent:
            rows.append(HubRow(key="recent", title="Recently Added", items=recent))

        # Per-source channel rows when multiple sources exist (or show single source row if helpful)
        if len(sources) > 1:
            for src in sources:
                src_items = [item for item in all_items if item.chat_id == src.chat_id][:24]
                if src_items:
                    rows.append(HubRow(key=f"source:{src.chat_id}", title=src.title, items=src_items))

        # Quality / player buckets
        uhd_items = [item for item in all_items if (item.quality or "").lower() in {"4k", "2160p", "1080p"}][:24]
        if uhd_items and len(all_items) > 4:
            rows.append(HubRow(key="hd", title="HD & 4K Movies", items=uhd_items))

        # TMDB genre + caption hashtag rows
        tag_groups: dict[str, list[HubMediaItem]] = {}
        for item in all_items:
            seen_genres: set[str] = set()
            for g in item.tmdb_genres:
                seen_genres.add(g)
                tag_groups.setdefault(g, []).append(item)
            for t in item.tags:
                if t.startswith("#"):
                    name = t[1:]
                    if name not in seen_genres:
                        tag_groups.setdefault(name, []).append(item)
        for tag_name, tag_items in sorted(tag_groups.items()):
            if len(tag_items) >= 1:
                rows.append(HubRow(key=f"tag:{tag_name}", title=tag_name, items=tag_items[:24]))

        return HubLibraryResponse(
            setup_completed=setup_completed,
            sources=sources,
            hero=hero,
            continue_watching=continue_watching,
            watchlist=watchlist,
            recent=recent,
            rows=rows,
            items=filtered_items,
            total=len(filtered_items),
        )
