from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.models import ChatType


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _hash_pin(pin: str) -> str:
    clean = pin.strip()
    if not clean.isdigit() or not (4 <= len(clean) <= 8):
        raise ValueError("PIN must be 4 to 8 digits.")
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", clean.encode("utf-8"), salt, 120_000)
    return f"{salt.hex()}${digest.hex()}"


def _verify_pin(pin: str | None, stored_hash: str | None) -> bool:
    if not stored_hash:
        return True
    if not pin:
        return False
    clean = pin.strip()
    try:
        salt_hex, digest_hex = stored_hash.split("$", 1)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
    except ValueError:
        return False
    actual = hashlib.pbkdf2_hmac("sha256", clean.encode("utf-8"), salt, 120_000)
    return secrets.compare_digest(actual, expected)


class HubStore:
    """SQLite persistence layer for TeleFlix selected sources, catalog metadata, and watch progress."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS hub_config (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS hub_sources (
                    chat_id INTEGER PRIMARY KEY,
                    title TEXT NOT NULL,
                    chat_type TEXT NOT NULL,
                    username TEXT,
                    last_synced_msg_id INTEGER NOT NULL DEFAULT 0,
                    oldest_scanned_msg_id INTEGER NOT NULL DEFAULT 0,
                    added_at TEXT NOT NULL,
                    last_synced_at TEXT
                );

                CREATE TABLE IF NOT EXISTS hub_media (
                    chat_id INTEGER NOT NULL,
                    message_id INTEGER NOT NULL,
                    chat_name TEXT NOT NULL,
                    file_name TEXT NOT NULL,
                    clean_title TEXT NOT NULL,
                    release_year INTEGER,
                    quality TEXT,
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    file_size INTEGER NOT NULL,
                    mime_type TEXT NOT NULL,
                    resolved_mime_type TEXT NOT NULL,
                    upload_date TEXT NOT NULL,
                    duration_seconds REAL,
                    width INTEGER,
                    height INTEGER,
                    caption TEXT,
                    has_thumbnail INTEGER NOT NULL DEFAULT 0,
                    is_document INTEGER NOT NULL DEFAULT 0,
                    browser_playable INTEGER NOT NULL DEFAULT 1,
                    streaming_note TEXT,
                    watch_position_seconds REAL NOT NULL DEFAULT 0,
                    watch_duration_seconds REAL,
                    last_watched_at TEXT,
                    in_watchlist INTEGER NOT NULL DEFAULT 0,
                    poster_message_id INTEGER,
                    tmdb_id INTEGER,
                    tmdb_media_type TEXT,
                    tmdb_poster_url TEXT,
                    tmdb_backdrop_url TEXT,
                    tmdb_overview TEXT,
                    tmdb_rating REAL,
                    tmdb_genres_json TEXT NOT NULL DEFAULT '[]',
                    tmdb_checked INTEGER NOT NULL DEFAULT 0,
                    selected_audio_idx INTEGER NOT NULL DEFAULT 0,
                    selected_subtitle_idx INTEGER,
                    PRIMARY KEY (chat_id, message_id)
                );

                CREATE INDEX IF NOT EXISTS idx_hub_media_upload ON hub_media(upload_date DESC);
                CREATE INDEX IF NOT EXISTS idx_hub_media_watched ON hub_media(last_watched_at DESC);

                CREATE TABLE IF NOT EXISTS hub_profiles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    avatar_color TEXT NOT NULL DEFAULT '#e50914',
                    pin_hash TEXT,
                    is_admin INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS profile_media_state (
                    profile_id INTEGER NOT NULL,
                    chat_id INTEGER NOT NULL,
                    message_id INTEGER NOT NULL,
                    watch_position_seconds REAL NOT NULL DEFAULT 0,
                    watch_duration_seconds REAL,
                    last_watched_at TEXT,
                    in_watchlist INTEGER NOT NULL DEFAULT 0,
                    selected_audio_idx INTEGER NOT NULL DEFAULT 0,
                    selected_subtitle_idx INTEGER,
                    PRIMARY KEY (profile_id, chat_id, message_id),
                    FOREIGN KEY (profile_id) REFERENCES hub_profiles(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_profile_media_watched
                    ON profile_media_state(profile_id, last_watched_at DESC);

                CREATE TABLE IF NOT EXISTS profile_sessions (
                    token TEXT PRIMARY KEY,
                    profile_id INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (profile_id) REFERENCES hub_profiles(id) ON DELETE CASCADE
                );
                """
            )
            # Safe schema migration for existing hub.db databases
            existing_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(hub_media)").fetchall()
            }
            migrations = {
                "poster_message_id": "INTEGER",
                "tmdb_id": "INTEGER",
                "tmdb_media_type": "TEXT",
                "tmdb_poster_url": "TEXT",
                "tmdb_backdrop_url": "TEXT",
                "tmdb_overview": "TEXT",
                "tmdb_rating": "REAL",
                "tmdb_genres_json": "TEXT NOT NULL DEFAULT '[]'",
                "tmdb_checked": "INTEGER NOT NULL DEFAULT 0",
                "selected_audio_idx": "INTEGER NOT NULL DEFAULT 0",
                "selected_subtitle_idx": "INTEGER",
            }
            for col_name, col_def in migrations.items():
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE hub_media ADD COLUMN {col_name} {col_def}")

            # Ensure default Admin profile exists and migrate legacy single-user state once
            profile_count = conn.execute("SELECT COUNT(*) FROM hub_profiles").fetchone()[0]
            if profile_count == 0:
                conn.execute(
                    """
                    INSERT INTO hub_profiles(id, name, avatar_color, pin_hash, is_admin, created_at)
                    VALUES (1, 'Admin', '#e50914', NULL, 1, ?)
                    """,
                    (_utc_now_iso(),),
                )

            migrated_row = conn.execute(
                "SELECT value FROM hub_config WHERE key = 'profiles_migrated_v1'"
            ).fetchone()
            if not migrated_row:
                admin_row = conn.execute(
                    "SELECT id FROM hub_profiles WHERE is_admin = 1 ORDER BY id ASC LIMIT 1"
                ).fetchone()
                admin_id = int(admin_row["id"]) if admin_row else 1
                conn.execute(
                    """
                    INSERT OR IGNORE INTO profile_media_state(
                        profile_id, chat_id, message_id,
                        watch_position_seconds, watch_duration_seconds, last_watched_at,
                        in_watchlist, selected_audio_idx, selected_subtitle_idx
                    )
                    SELECT ?, chat_id, message_id,
                           watch_position_seconds, watch_duration_seconds, last_watched_at,
                           in_watchlist, selected_audio_idx, selected_subtitle_idx
                    FROM hub_media
                    WHERE watch_position_seconds > 0
                       OR in_watchlist = 1
                       OR selected_audio_idx != 0
                       OR selected_subtitle_idx IS NOT NULL
                    """,
                    (admin_id,),
                )
                conn.execute(
                    """
                    INSERT INTO hub_config(key, value) VALUES('profiles_migrated_v1', '1')
                    ON CONFLICT(key) DO UPDATE SET value = '1'
                    """
                )
        try:
            os.chmod(self.db_path, 0o600)
        except OSError:
            pass

    def get_config(self, key: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM hub_config WHERE key = ?", (key,)).fetchone()
            return str(row["value"]) if row else None

    def set_config(self, key: str, value: str | None) -> None:
        with self._connect() as conn:
            if value is None or value == "":
                conn.execute("DELETE FROM hub_config WHERE key = ?", (key,))
            else:
                conn.execute(
                    """
                    INSERT INTO hub_config(key, value) VALUES(?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (key, value),
                )

    def is_setup_completed(self) -> bool:
        return self.get_config("setup_completed") == "1"

    def mark_setup_completed(self, completed: bool = True) -> None:
        self.set_config("setup_completed", "1" if completed else "0")

    def list_sources(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT s.*, COUNT(m.message_id) AS item_count
                FROM hub_sources s
                LEFT JOIN hub_media m ON m.chat_id = s.chat_id
                GROUP BY s.chat_id
                ORDER BY s.added_at ASC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def get_source(self, chat_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM hub_sources WHERE chat_id = ?",
                (chat_id,),
            ).fetchone()
            return dict(row) if row else None

    def replace_sources(self, sources: list[dict[str, Any]]) -> tuple[list[int], list[int]]:
        """Replace configured hub sources.

        Returns `(added_chat_ids, removed_chat_ids)`. Automatically removes
        indexed media items belonging to deselected channels.
        """
        now = _utc_now_iso()
        desired_ids = [int(s["chat_id"]) for s in sources]

        with self._connect() as conn:
            existing_rows = conn.execute("SELECT chat_id FROM hub_sources").fetchall()
            existing_ids = {int(r["chat_id"]) for r in existing_rows}
            desired_set = set(desired_ids)

            removed_ids = sorted(existing_ids - desired_set)
            added_ids = [cid for cid in desired_ids if cid not in existing_ids]

            if removed_ids:
                placeholders = ",".join("?" for _ in removed_ids)
                conn.execute(f"DELETE FROM profile_media_state WHERE chat_id IN ({placeholders})", removed_ids)
                conn.execute(f"DELETE FROM hub_media WHERE chat_id IN ({placeholders})", removed_ids)
                conn.execute(f"DELETE FROM hub_sources WHERE chat_id IN ({placeholders})", removed_ids)

            for src in sources:
                chat_type = src["chat_type"]
                if isinstance(chat_type, ChatType):
                    chat_type = chat_type.value
                conn.execute(
                    """
                    INSERT INTO hub_sources(chat_id, title, chat_type, username, added_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(chat_id) DO UPDATE SET
                        title = excluded.title,
                        chat_type = excluded.chat_type,
                        username = excluded.username
                    """,
                    (
                        int(src["chat_id"]),
                        src["title"],
                        str(chat_type),
                        src.get("username"),
                        now,
                    ),
                )

            conn.execute(
                """
                INSERT INTO hub_config(key, value) VALUES('setup_completed', '1')
                ON CONFLICT(key) DO UPDATE SET value = '1'
                """
            )

        return added_ids, removed_ids

    def update_source_sync_cursor(
        self,
        chat_id: int,
        *,
        last_synced_msg_id: int | None = None,
        oldest_scanned_msg_id: int | None = None,
    ) -> None:
        now = _utc_now_iso()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT last_synced_msg_id, oldest_scanned_msg_id FROM hub_sources WHERE chat_id = ?",
                (chat_id,),
            ).fetchone()
            if not row:
                return
            cur_last = int(row["last_synced_msg_id"])
            cur_oldest = int(row["oldest_scanned_msg_id"])

            new_last = max(cur_last, last_synced_msg_id) if last_synced_msg_id else cur_last
            if oldest_scanned_msg_id and oldest_scanned_msg_id > 0:
                new_oldest = (
                    min(cur_oldest, oldest_scanned_msg_id) if cur_oldest > 0 else oldest_scanned_msg_id
                )
            else:
                new_oldest = cur_oldest

            conn.execute(
                """
                UPDATE hub_sources
                SET last_synced_msg_id = ?, oldest_scanned_msg_id = ?, last_synced_at = ?
                WHERE chat_id = ?
                """,
                (new_last, new_oldest, now, chat_id),
            )

    def upsert_media_items(self, items: list[dict[str, Any]]) -> int:
        """Insert or refresh media metadata while preserving watch progress and watchlist state."""
        if not items:
            return 0
        normalized = [
            {
                "poster_message_id": None,
                **item,
            }
            for item in items
        ]
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO hub_media(
                    chat_id, message_id, chat_name, file_name, clean_title,
                    release_year, quality, tags_json, file_size, mime_type,
                    resolved_mime_type, upload_date, duration_seconds, width, height,
                    caption, has_thumbnail, is_document, browser_playable, streaming_note,
                    poster_message_id
                )
                VALUES (
                    :chat_id, :message_id, :chat_name, :file_name, :clean_title,
                    :release_year, :quality, :tags_json, :file_size, :mime_type,
                    :resolved_mime_type, :upload_date, :duration_seconds, :width, :height,
                    :caption, :has_thumbnail, :is_document, :browser_playable, :streaming_note,
                    :poster_message_id
                )
                ON CONFLICT(chat_id, message_id) DO UPDATE SET
                    chat_name = excluded.chat_name,
                    file_name = excluded.file_name,
                    clean_title = excluded.clean_title,
                    release_year = excluded.release_year,
                    quality = excluded.quality,
                    tags_json = excluded.tags_json,
                    file_size = excluded.file_size,
                    mime_type = excluded.mime_type,
                    resolved_mime_type = excluded.resolved_mime_type,
                    upload_date = excluded.upload_date,
                    duration_seconds = excluded.duration_seconds,
                    width = excluded.width,
                    height = excluded.height,
                    caption = excluded.caption,
                    has_thumbnail = excluded.has_thumbnail,
                    is_document = excluded.is_document,
                    browser_playable = excluded.browser_playable,
                    streaming_note = excluded.streaming_note,
                    poster_message_id = COALESCE(excluded.poster_message_id, hub_media.poster_message_id)
                """,
                normalized,
            )
        return len(items)

    def update_tmdb_metadata(
        self,
        chat_id: int,
        message_id: int,
        *,
        tmdb_id: int | None,
        tmdb_media_type: str | None,
        tmdb_poster_url: str | None,
        tmdb_backdrop_url: str | None,
        tmdb_overview: str | None,
        tmdb_rating: float | None,
        tmdb_genres: list[str],
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE hub_media
                SET tmdb_id = ?,
                    tmdb_media_type = ?,
                    tmdb_poster_url = ?,
                    tmdb_backdrop_url = ?,
                    tmdb_overview = ?,
                    tmdb_rating = ?,
                    tmdb_genres_json = ?,
                    tmdb_checked = 1
                WHERE chat_id = ? AND message_id = ?
                """,
                (
                    tmdb_id,
                    tmdb_media_type,
                    tmdb_poster_url,
                    tmdb_backdrop_url,
                    tmdb_overview,
                    tmdb_rating,
                    json.dumps(tmdb_genres),
                    chat_id,
                    message_id,
                ),
            )

    def reset_tmdb_checks(self) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE hub_media SET tmdb_checked = 0 WHERE tmdb_id IS NULL")

    def get_media_item(self, chat_id: int, message_id: int, *, profile_id: int = 1) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT m.*,
                       COALESCE(pms.watch_position_seconds, 0) AS pms_watch_position_seconds,
                       pms.watch_duration_seconds AS pms_watch_duration_seconds,
                       pms.last_watched_at AS pms_last_watched_at,
                       COALESCE(pms.in_watchlist, 0) AS pms_in_watchlist,
                       COALESCE(pms.selected_audio_idx, 0) AS pms_selected_audio_idx,
                       pms.selected_subtitle_idx AS pms_selected_subtitle_idx
                FROM hub_media m
                LEFT JOIN profile_media_state pms
                    ON pms.chat_id = m.chat_id AND pms.message_id = m.message_id AND pms.profile_id = ?
                WHERE m.chat_id = ? AND m.message_id = ?
                """,
                (profile_id, chat_id, message_id),
            ).fetchone()
            if not row:
                return None
            return self._hydrate_row(row)

    @staticmethod
    def _hydrate_row(r: sqlite3.Row) -> dict[str, Any]:
        d = dict(r)
        if "pms_watch_position_seconds" in d:
            d["watch_position_seconds"] = float(d.pop("pms_watch_position_seconds") or 0.0)
            d["watch_duration_seconds"] = d.pop("pms_watch_duration_seconds")
            d["last_watched_at"] = d.pop("pms_last_watched_at")
            d["in_watchlist"] = bool(d.pop("pms_in_watchlist"))
            d["selected_audio_idx"] = int(d.pop("pms_selected_audio_idx") or 0)
            d["selected_subtitle_idx"] = d.pop("pms_selected_subtitle_idx")
        else:
            d["in_watchlist"] = bool(d["in_watchlist"])
        d["tags"] = json.loads(d.pop("tags_json", "[]") or "[]")
        d["tmdb_genres"] = json.loads(d.pop("tmdb_genres_json", "[]") or "[]")
        d["has_thumbnail"] = bool(d["has_thumbnail"])
        d["is_document"] = bool(d["is_document"])
        d["browser_playable"] = bool(d["browser_playable"])
        d["tmdb_checked"] = bool(d.get("tmdb_checked", 0))
        return d

    def delete_media_messages(self, chat_id: int | None, message_ids: list[int]) -> None:
        if not message_ids:
            return
        with self._connect() as conn:
            placeholders = ",".join("?" for _ in message_ids)
            if chat_id is not None:
                conn.execute(
                    f"DELETE FROM profile_media_state WHERE chat_id = ? AND message_id IN ({placeholders})",
                    [chat_id, *message_ids],
                )
                conn.execute(
                    f"DELETE FROM hub_media WHERE chat_id = ? AND message_id IN ({placeholders})",
                    [chat_id, *message_ids],
                )
            else:
                conn.execute(
                    f"DELETE FROM profile_media_state WHERE message_id IN ({placeholders})",
                    message_ids,
                )
                conn.execute(
                    f"DELETE FROM hub_media WHERE message_id IN ({placeholders})",
                    message_ids,
                )

    def list_media(
        self,
        *,
        profile_id: int = 1,
        chat_id: int | None = None,
        search: str | None = None,
        quality: str | None = None,
        watchlist_only: bool = False,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = [profile_id]

        if chat_id is not None:
            clauses.append("m.chat_id = ?")
            params.append(chat_id)
        if quality:
            clauses.append("LOWER(m.quality) = ?")
            params.append(quality.strip().lower())
        if watchlist_only:
            clauses.append("COALESCE(pms.in_watchlist, 0) = 1")
        if search and search.strip():
            like = f"%{search.strip().lower()}%"
            clauses.append(
                "(LOWER(m.clean_title) LIKE ? OR LOWER(m.file_name) LIKE ? OR LOWER(COALESCE(m.caption, '')) LIKE ? OR LOWER(m.tags_json) LIKE ?)"
            )
            params.extend([like, like, like, like])

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT m.*,
                   COALESCE(pms.watch_position_seconds, 0) AS pms_watch_position_seconds,
                   pms.watch_duration_seconds AS pms_watch_duration_seconds,
                   pms.last_watched_at AS pms_last_watched_at,
                   COALESCE(pms.in_watchlist, 0) AS pms_in_watchlist,
                   COALESCE(pms.selected_audio_idx, 0) AS pms_selected_audio_idx,
                   pms.selected_subtitle_idx AS pms_selected_subtitle_idx
            FROM hub_media m
            LEFT JOIN profile_media_state pms
                ON pms.chat_id = m.chat_id AND pms.message_id = m.message_id AND pms.profile_id = ?
            {where}
            ORDER BY m.upload_date DESC, m.message_id DESC
        """

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [self._hydrate_row(r) for r in rows]

    def update_watch_progress(
        self,
        chat_id: int,
        message_id: int,
        position_seconds: float,
        duration_seconds: float | None = None,
        *,
        profile_id: int = 1,
    ) -> bool:
        now = _utc_now_iso()
        with self._connect() as conn:
            media_row = conn.execute(
                "SELECT duration_seconds FROM hub_media WHERE chat_id = ? AND message_id = ?",
                (chat_id, message_id),
            ).fetchone()
            if not media_row:
                return False
            fallback_dur = duration_seconds if duration_seconds is not None else media_row["duration_seconds"]
            conn.execute(
                """
                INSERT INTO profile_media_state(
                    profile_id, chat_id, message_id,
                    watch_position_seconds, watch_duration_seconds, last_watched_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(profile_id, chat_id, message_id) DO UPDATE SET
                    watch_position_seconds = excluded.watch_position_seconds,
                    watch_duration_seconds = COALESCE(?, profile_media_state.watch_duration_seconds, excluded.watch_duration_seconds),
                    last_watched_at = excluded.last_watched_at
                """,
                (
                    profile_id,
                    chat_id,
                    message_id,
                    max(0.0, position_seconds),
                    fallback_dur,
                    now,
                    duration_seconds,
                ),
            )
            return True

    def set_watchlist(
        self,
        chat_id: int,
        message_id: int,
        in_watchlist: bool,
        *,
        profile_id: int = 1,
    ) -> bool:
        with self._connect() as conn:
            exists = conn.execute(
                "SELECT 1 FROM hub_media WHERE chat_id = ? AND message_id = ?",
                (chat_id, message_id),
            ).fetchone()
            if not exists:
                return False
            conn.execute(
                """
                INSERT INTO profile_media_state(profile_id, chat_id, message_id, in_watchlist)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(profile_id, chat_id, message_id) DO UPDATE SET
                    in_watchlist = excluded.in_watchlist
                """,
                (profile_id, chat_id, message_id, 1 if in_watchlist else 0),
            )
            return True

    def update_track_preferences(
        self,
        chat_id: int,
        message_id: int,
        *,
        audio_idx: int | None = None,
        subtitle_idx: int | None = None,
        profile_id: int = 1,
    ) -> bool:
        if audio_idx is None and subtitle_idx is None:
            return True
        with self._connect() as conn:
            exists = conn.execute(
                "SELECT 1 FROM hub_media WHERE chat_id = ? AND message_id = ?",
                (chat_id, message_id),
            ).fetchone()
            if not exists:
                return False
            conn.execute(
                """
                INSERT INTO profile_media_state(profile_id, chat_id, message_id, selected_audio_idx, selected_subtitle_idx)
                VALUES (?, ?, ?, COALESCE(?, 0), ?)
                ON CONFLICT(profile_id, chat_id, message_id) DO UPDATE SET
                    selected_audio_idx = COALESCE(?, profile_media_state.selected_audio_idx),
                    selected_subtitle_idx = CASE WHEN ? IS NOT NULL THEN ? ELSE profile_media_state.selected_subtitle_idx END
                """,
                (
                    profile_id,
                    chat_id,
                    message_id,
                    audio_idx,
                    subtitle_idx,
                    audio_idx,
                    subtitle_idx,
                    subtitle_idx,
                ),
            )
            return True

    # ---------- Profile Management ----------

    @staticmethod
    def _hydrate_profile(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "name": str(row["name"]),
            "avatar_color": str(row["avatar_color"]),
            "is_admin": bool(row["is_admin"]),
            "has_pin": bool(row["pin_hash"]),
        }

    def list_profiles(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, name, avatar_color, pin_hash, is_admin FROM hub_profiles ORDER BY is_admin DESC, id ASC"
            ).fetchall()
            return [self._hydrate_profile(r) for r in rows]

    def get_profile(self, profile_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, name, avatar_color, pin_hash, is_admin FROM hub_profiles WHERE id = ?",
                (profile_id,),
            ).fetchone()
            return self._hydrate_profile(row) if row else None

    def verify_profile_pin(self, profile_id: int, pin: str | None) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT pin_hash FROM hub_profiles WHERE id = ?",
                (profile_id,),
            ).fetchone()
            if not row:
                return False
            return _verify_pin(pin, row["pin_hash"])

    def create_profile(
        self,
        name: str,
        avatar_color: str = "#e50914",
        pin: str | None = None,
    ) -> dict[str, Any]:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Profile name cannot be empty.")
        clean_color = (avatar_color or "#e50914").strip() or "#e50914"
        pin_hash = _hash_pin(pin) if (pin and pin.strip()) else None
        now = _utc_now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO hub_profiles(name, avatar_color, pin_hash, is_admin, created_at)
                VALUES (?, ?, ?, 0, ?)
                """,
                (clean_name, clean_color, pin_hash, now),
            )
            pid = int(cur.lastrowid)
            row = conn.execute(
                "SELECT id, name, avatar_color, pin_hash, is_admin FROM hub_profiles WHERE id = ?",
                (pid,),
            ).fetchone()
            assert row is not None
            return self._hydrate_profile(row)

    def update_profile(
        self,
        profile_id: int,
        *,
        name: str | None = None,
        avatar_color: str | None = None,
        pin: str | None = None,
        clear_pin: bool = False,
        except_token: str | None = None,
    ) -> dict[str, Any] | None:
        updates: list[str] = []
        params: list[Any] = []
        pin_changed = False

        if name is not None:
            clean_name = name.strip()
            if not clean_name:
                raise ValueError("Profile name cannot be empty.")
            updates.append("name = ?")
            params.append(clean_name)
        if avatar_color is not None:
            clean_color = avatar_color.strip()
            if clean_color:
                updates.append("avatar_color = ?")
                params.append(clean_color)
        if clear_pin:
            updates.append("pin_hash = NULL")
            pin_changed = True
        elif pin is not None and pin.strip():
            updates.append("pin_hash = ?")
            params.append(_hash_pin(pin))
            pin_changed = True

        with self._connect() as conn:
            existing = conn.execute(
                "SELECT id FROM hub_profiles WHERE id = ?",
                (profile_id,),
            ).fetchone()
            if not existing:
                return None

            if updates:
                params.append(profile_id)
                conn.execute(
                    f"UPDATE hub_profiles SET {', '.join(updates)} WHERE id = ?",
                    params,
                )

            if pin_changed:
                if except_token:
                    conn.execute(
                        "DELETE FROM profile_sessions WHERE profile_id = ? AND token != ?",
                        (profile_id, except_token),
                    )
                else:
                    conn.execute(
                        "DELETE FROM profile_sessions WHERE profile_id = ?",
                        (profile_id,),
                    )

            row = conn.execute(
                "SELECT id, name, avatar_color, pin_hash, is_admin FROM hub_profiles WHERE id = ?",
                (profile_id,),
            ).fetchone()
            return self._hydrate_profile(row) if row else None

    def delete_profile(self, profile_id: int) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT is_admin FROM hub_profiles WHERE id = ?",
                (profile_id,),
            ).fetchone()
            if not row:
                return False
            if bool(row["is_admin"]):
                raise ValueError("Cannot delete the admin profile.")
            conn.execute("DELETE FROM profile_sessions WHERE profile_id = ?", (profile_id,))
            conn.execute("DELETE FROM profile_media_state WHERE profile_id = ?", (profile_id,))
            conn.execute("DELETE FROM hub_profiles WHERE id = ?", (profile_id,))
            return True

    def create_profile_session(self, profile_id: int) -> str:
        token = secrets.token_urlsafe(32)
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO profile_sessions(token, profile_id, created_at) VALUES (?, ?, ?)",
                (token, profile_id, _utc_now_iso()),
            )
        return token

    def get_profile_by_token(self, token: str | None) -> dict[str, Any] | None:
        if not token:
            return None
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT p.id, p.name, p.avatar_color, p.pin_hash, p.is_admin
                FROM profile_sessions s
                JOIN hub_profiles p ON p.id = s.profile_id
                WHERE s.token = ?
                """,
                (token,),
            ).fetchone()
            return self._hydrate_profile(row) if row else None

    def clear_all(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                DELETE FROM profile_media_state;
                DELETE FROM hub_media;
                DELETE FROM hub_sources;
                DELETE FROM hub_config;
                """
            )
