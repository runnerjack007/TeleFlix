from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_app_root() -> Path:
    """Return writable user app-data directory when frozen as an executable; `.` otherwise."""
    if getattr(sys, "frozen", False):
        if sys.platform == "win32":
            base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
            return base / "TeleFlix"
        return Path.home() / ".teleflix"
    return Path(".")


class Settings(BaseSettings):
    """Application settings loaded from environment variables and .env."""

    model_config = SettingsConfigDict(
        env_file=str(_default_app_root() / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "TeleFlix"
    host: str = "0.0.0.0"
    port: int = 8000
    debug: bool = False

    # Optional pre-configured Telegram API credentials (can also be provided via Web UI)
    tg_api_id: int | None = Field(default=None, alias="TG_API_ID")
    tg_api_hash: str | None = Field(default=None, alias="TG_API_HASH")
    tg_phone: str | None = Field(default=None, alias="TG_PHONE")

    # Storage paths
    data_dir: Path = Field(default_factory=lambda: _default_app_root() / "data")
    session_name: str = "telegram_streamer"

    # Streaming & caching settings
    stream_chunk_size: int = 512 * 1024  # 512 KiB (multiple of 4096)
    metadata_cache_ttl_seconds: int = 300
    metadata_cache_max_items: int = 1000
    thumbnail_cache_max_items: int = 500
    default_page_size: int = 24
    max_page_size: int = 100

    # Telegram decryption: when cryptg isn't available, use the OpenSSL bundled with Python (Windows)
    use_openssl_ige: bool = True

    # Optional stream token for protecting stream URLs when exposed beyond localhost
    stream_token: str | None = Field(default=None, alias="STREAM_TOKEN")

    # Optional TMDB API key for movie/TV poster & metadata enrichment
    tmdb_api_key: str | None = Field(default=None, alias="TMDB_API_KEY")

    @field_validator("tg_api_id", "tg_api_hash", "tg_phone", "stream_token", "tmdb_api_key", mode="before")
    @classmethod
    def _empty_str_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and value.strip() == "":
            return None
        return value

    cors_origins: list[str] = ["*"]

    @property
    def session_dir(self) -> Path:
        return self.data_dir / "sessions"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def thumbs_cache_dir(self) -> Path:
        return self.cache_dir / "thumbs"

    @property
    def session_path(self) -> Path:
        return self.session_dir / self.session_name

    @property
    def session_file(self) -> Path:
        return self.session_dir / f"{self.session_name}.session"

    @property
    def credentials_file(self) -> Path:
        return self.session_dir / "credentials.json"

    def ensure_directories(self) -> None:
        """Create required runtime directories with restrictive permissions."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.session_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.thumbs_cache_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.session_dir, 0o700)
        except OSError:
            pass

    def secure_session_permissions(self) -> None:
        """Ensure session and credential files are readable/writable only by owner."""
        for path in (self.session_file, self.credentials_file):
            if path.exists():
                try:
                    os.chmod(path, 0o600)
                except OSError:
                    pass

    def load_saved_credentials(self) -> dict[str, Any]:
        """Load persisted API credentials from disk if present."""
        if not self.credentials_file.exists():
            return {}
        try:
            data = json.loads(self.credentials_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, json.JSONDecodeError):
            return {}
        return {}

    def save_credentials(self, api_id: int, api_hash: str, phone: str | None = None) -> None:
        """Persist API credentials securely for seamless session reconnects across restarts."""
        self.ensure_directories()
        payload = {
            "api_id": int(api_id),
            "api_hash": api_hash.strip(),
            "phone": phone.strip() if phone else None,
        }
        self.credentials_file.write_text(
            json.dumps(payload, indent=2),
            encoding="utf-8",
        )
        self.secure_session_permissions()

    def clear_saved_credentials(self) -> None:
        """Remove saved credentials file."""
        if self.credentials_file.exists():
            self.credentials_file.unlink()

    def get_effective_credentials(self) -> tuple[int | None, str | None, str | None]:
        """Return (api_id, api_hash, phone) preferring environment vars over saved credentials."""
        saved = self.load_saved_credentials()
        api_id = self.tg_api_id or saved.get("api_id")
        api_hash = self.tg_api_hash or saved.get("api_hash")
        phone = self.tg_phone or saved.get("phone")
        return (int(api_id) if api_id else None, api_hash, phone)
