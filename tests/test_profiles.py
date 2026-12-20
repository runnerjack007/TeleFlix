from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from telethon.tl import types

from app.config import Settings
from app.main import create_app
from app.models import AuthState, AuthStatusResponse, UserSummary
from app.services.hub_store import HubStore


def _make_profile_app(tmp_path: Path):
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    app = create_app(settings)

    now = datetime(2026, 3, 1, tzinfo=timezone.utc)
    hub_channel = types.Channel(
        id=200,
        title="Family Movies",
        photo=types.ChatPhotoEmpty(),
        date=now,
        access_hash=1,
    )
    bot_user = types.User(id=777, bot=True, first_name="MovieFinder", username="MovieFinderBot")
    hub_chat_id = -1000000000200

    doc = types.Document(
        id=1001,
        access_hash=1,
        file_reference=b"r1",
        date=now,
        mime_type="video/mp4",
        size=1_000_000_000,
        dc_id=2,
        attributes=[
            types.DocumentAttributeFilename(file_name="Inception.2010.1080p.mp4"),
            types.DocumentAttributeVideo(duration=7200.0, w=1920, h=1080),
        ],
        thumbs=[],
    )
    video_msg = SimpleNamespace(
        id=11,
        out=False,
        date=now,
        media=types.MessageMediaDocument(document=doc),
        document=doc,
        message="#SciFi",
    )

    class FakeClient:
        def __init__(self) -> None:
            self.handlers: list[tuple] = []
            self.bot_msg = None

        def add_event_handler(self, callback, builder=None):
            self.handlers.append((callback, builder))

        def remove_event_handler(self, callback, builder=None):
            self.handlers = [(cb, b) for (cb, b) in self.handlers if cb != callback]

        async def _emit_new(self, msg):
            for cb, _ in list(self.handlers):
                await cb(SimpleNamespace(chat_id=777, message=msg))

        async def iter_dialogs(self):
            yield SimpleNamespace(id=777, name="MovieFinder", title="MovieFinder", entity=bot_user)
            yield SimpleNamespace(id=hub_chat_id, name="Family Movies", title="Family Movies", entity=hub_channel)

        async def get_entity(self, peer):
            if peer in ("@MovieFinderBot", "MovieFinderBot", 777):
                return bot_user
            if peer == hub_chat_id:
                return hub_channel
            raise ValueError(f"Unknown peer {peer}")

        async def iter_messages(self, entity, limit=300, min_id=0, offset_id=0):
            if entity is hub_channel and not min_id:
                yield video_msg

        async def send_message(self, entity, text: str):
            sent = SimpleNamespace(id=501, out=True)
            markup = types.ReplyInlineMarkup(
                rows=[
                    types.KeyboardInlineButtonRow(
                        buttons=[
                            types.KeyboardInlineButton(
                                text="Inception 1080p",
                                type=types.InlineButtonTypeCallback(data=b"get:1"),
                            )
                        ]
                    )
                ]
            )
            self.bot_msg = SimpleNamespace(
                id=502,
                out=False,
                date=now,
                message=f"Results for {text}",
                reply_markup=markup,
                media=None,
                document=None,
            )
            await self._emit_new(self.bot_msg)
            return sent

    fake_client = FakeClient()

    async def _auth_client():
        return fake_client

    async def _status():
        return AuthStatusResponse(
            state=AuthState.AUTHORIZED,
            has_credentials=True,
            has_session_file=True,
            phone="+15551234567",
            user=UserSummary(id=1, first_name="Owner", username="owner"),
            message="Connected",
        )

    app.state.session_manager._state = AuthState.AUTHORIZED
    app.state.session_manager.get_authorized_client = _auth_client  # type: ignore[method-assign]
    app.state.session_manager.get_status = _status  # type: ignore[method-assign]
    return app, settings


@pytest.mark.asyncio
async def test_legacy_hub_db_migrates_state_into_default_admin_profile(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "hub.db"
    store = HubStore(db_path)
    store.upsert_media_items(
        [
            {
                "chat_id": -100,
                "message_id": 5,
                "chat_name": "Movies",
                "file_name": "Test.2024.mp4",
                "clean_title": "Test",
                "release_year": 2024,
                "quality": "1080p",
                "tags_json": "[]",
                "file_size": 1000,
                "mime_type": "video/mp4",
                "resolved_mime_type": "video/mp4",
                "upload_date": "2026-01-01T00:00:00+00:00",
                "duration_seconds": 3600.0,
                "width": 1920,
                "height": 1080,
                "caption": None,
                "has_thumbnail": 0,
                "is_document": 0,
                "browser_playable": 1,
                "streaming_note": None,
            }
        ]
    )
    store.update_watch_progress(-100, 5, 420.0, 3600.0, profile_id=1)
    store.set_watchlist(-100, 5, True, profile_id=1)

    reopened = HubStore(db_path)
    profiles = reopened.list_profiles()
    assert len(profiles) == 1
    assert profiles[0]["is_admin"] is True

    admin_item = reopened.get_media_item(-100, 5, profile_id=1)
    assert admin_item is not None
    assert admin_item["watch_position_seconds"] == 420.0
    assert admin_item["in_watchlist"] is True


@pytest.mark.asyncio
async def test_multi_profile_isolation_pins_and_non_admin_search_only(tmp_path: Path) -> None:
    app, _ = _make_profile_app(tmp_path)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        # Initially single un-PINned Admin works without header
        r_setup = await client.post("/api/hub/setup", json={"source_ids": [-1000000000200]})
        assert r_setup.status_code == 200

        r_bot_cfg = await client.put(
            "/api/hub/bot-config",
            json={"bot_peer": "@MovieFinderBot", "target_chat_id": -1000000000200},
        )
        assert r_bot_cfg.status_code == 200

        # Admin sets optional PIN on Admin and creates Sister (no PIN) & Brother (with PIN)
        admin_upd = await client.put("/api/profiles/1", json={"name": "Me", "pin": "1234"})
        assert admin_upd.status_code == 200
        assert admin_upd.json()["has_pin"] is True

        # Now profile selection is required without a valid token
        no_tok = await client.get("/api/hub/library")
        assert no_tok.status_code == 401

        # Wrong PIN rejected
        bad_pin = await client.post("/api/profiles/1/select", json={"pin": "0000"})
        assert bad_pin.status_code == 403

        # Unlock Admin
        admin_sel = await client.post("/api/profiles/1/select", json={"pin": "1234"})
        assert admin_sel.status_code == 200
        admin_headers = {"X-Profile-Token": admin_sel.json()["profile_token"]}

        sister = await client.post(
            "/api/profiles",
            json={"name": "Sister", "avatar_color": "#ec4899"},
            headers=admin_headers,
        )
        assert sister.status_code == 200
        sister_id = sister.json()["id"]
        assert sister.json()["is_admin"] is False
        assert sister.json()["has_pin"] is False

        brother = await client.post(
            "/api/profiles",
            json={"name": "Brother", "avatar_color": "#3b82f6", "pin": "5678"},
            headers=admin_headers,
        )
        assert brother.status_code == 200
        brother_id = brother.json()["id"]
        assert brother.json()["has_pin"] is True

        # Admin saves progress & watchlist
        await client.post(
            "/api/hub/media/-1000000000200/11/progress",
            json={"position_seconds": 900.0, "duration_seconds": 7200.0},
            headers=admin_headers,
        )
        await client.post(
            "/api/hub/media/-1000000000200/11/watchlist",
            json={"in_watchlist": True},
            headers=admin_headers,
        )

        # Select Sister (no PIN)
        sister_sel = await client.post(f"/api/profiles/{sister_id}/select", json={})
        assert sister_sel.status_code == 200
        sister_headers = {"X-Profile-Token": sister_sel.json()["profile_token"]}

        # Sister sees the shared movie, but with her own clean watch progress & My List
        sister_lib = await client.get("/api/hub/library", headers=sister_headers)
        assert sister_lib.status_code == 200
        s_data = sister_lib.json()
        assert s_data["total"] == 1
        assert s_data["continue_watching"] == []
        assert s_data["watchlist"] == []
        assert s_data["items"][0]["watch_position_seconds"] == 0.0

        # Sister saves her own progress & audio track
        await client.post(
            "/api/hub/media/-1000000000200/11/progress",
            json={"position_seconds": 150.0, "duration_seconds": 7200.0},
            headers=sister_headers,
        )
        await client.post(
            "/api/hub/media/-1000000000200/11/tracks",
            json={"audio_idx": 2, "subtitle_idx": 0},
            headers=sister_headers,
        )

        # Verify Admin's progress is completely unaffected
        admin_lib = await client.get("/api/hub/library", headers=admin_headers)
        a_item = admin_lib.json()["items"][0]
        assert a_item["watch_position_seconds"] == 900.0
        assert a_item["in_watchlist"] is True
        assert a_item["selected_audio_idx"] == 0

        # Sister CAN search movies using the preconfigured bot, without channel titles leaked
        s_search = await client.post(
            "/api/hub/bot-search",
            json={"query": "Inception"},
            headers=sister_headers,
        )
        assert s_search.status_code == 200
        assert s_search.json()["status"] == "options"
        assert s_search.json()["target_chat_title"] == "Library"

        # Sister CANNOT override bot/channel, list Telegram chats, change channels, sync, manage profiles, or sign out
        assert (await client.post("/api/hub/bot-search", json={"query": "x", "bot_peer": "@Other"}, headers=sister_headers)).status_code == 403
        assert (await client.get("/api/hub/bots", headers=sister_headers)).status_code == 403
        assert (await client.get("/api/hub/bot-config", headers=sister_headers)).status_code == 403
        assert (await client.put("/api/hub/bot-config", json={"bot_peer": "@Other"}, headers=sister_headers)).status_code == 403
        assert (await client.get("/api/chats", headers=sister_headers)).status_code == 403
        assert (await client.put("/api/hub/sources", json={"source_ids": []}, headers=sister_headers)).status_code == 403
        assert (await client.post("/api/hub/sync", headers=sister_headers)).status_code == 403
        assert (await client.put("/api/hub/settings", json={"tmdb_api_key": "x"}, headers=sister_headers)).status_code == 403
        assert (await client.post("/api/auth/logout", headers=sister_headers)).status_code == 403
        assert (await client.post("/api/profiles", json={"name": "Hack"}, headers=sister_headers)).status_code == 403
        assert (await client.delete(f"/api/profiles/{brother_id}", headers=sister_headers)).status_code == 403

        # Brother unlocks with PIN; Admin cannot be deleted, Brother can be deleted
        assert (await client.post(f"/api/profiles/{brother_id}/select", json={"pin": "5678"})).status_code == 200
        assert (await client.delete("/api/profiles/1", headers=admin_headers)).status_code == 400
        assert (await client.delete(f"/api/profiles/{brother_id}", headers=admin_headers)).status_code == 200
