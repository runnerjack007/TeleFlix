from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from app.config import Settings

logger = logging.getLogger(__name__)


def windows_subprocess_kwargs() -> dict[str, Any]:
    """Suppress flashing console windows when spawning FFmpeg from a Windows GUI app."""
    if sys.platform == "win32":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def _find_media_binary(name: str) -> str | None:
    """Locate ffmpeg/ffprobe in bundled frozen directories, PATH, or common Unix locations."""
    exe_name = f"{name}.exe" if sys.platform == "win32" else name
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates = [exe_dir / "bin" / exe_name, exe_dir / exe_name]
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            mp = Path(meipass)
            candidates.extend([mp / "bin" / exe_name, mp / exe_name])
        for cand in candidates:
            if cand.exists():
                return str(cand)

    found = shutil.which(name)
    if found:
        return found

    candidates: list[str] = []
    prefix = os.environ.get("PREFIX")
    if prefix:
        candidates.append(str(Path(prefix) / "bin" / name))
    candidates.extend(
        [
            f"/data/data/com.termux/files/usr/bin/{name}",
            f"/opt/homebrew/bin/{name}",
            f"/opt/homebrew/opt/ffmpeg/bin/{name}",
            f"/usr/local/bin/{name}",
            f"/usr/bin/{name}",
        ]
    )
    for candidate in candidates:
        if Path(candidate).exists():
            return candidate
    return None


def find_ffmpeg() -> str | None:
    """Locate ffmpeg binary."""
    return _find_media_binary("ffmpeg")


def find_ffprobe() -> str | None:
    """Locate ffprobe binary."""
    return _find_media_binary("ffprobe")


class PreviewExtractor:
    """Manages disk-cached preview thumbnails and optional ffmpeg frame extraction."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._semaphore = asyncio.Semaphore(2)
        self._failed_keys: set[tuple[int, int]] = set()

    @property
    def ffmpeg_available(self) -> bool:
        return find_ffmpeg() is not None

    def _cache_path(self, chat_id: int, message_id: int) -> Path:
        return self.settings.thumbs_cache_dir / f"{chat_id}_{message_id}.jpg"

    def get_cached_preview(self, chat_id: int, message_id: int) -> bytes | None:
        path = self._cache_path(chat_id, message_id)
        if path.exists() and path.is_file():
            try:
                data = path.read_bytes()
                if data:
                    return data
            except OSError:
                return None
        return None

    def save_cached_preview(self, chat_id: int, message_id: int, data: bytes) -> None:
        if not data:
            return
        self.settings.ensure_directories()
        path = self._cache_path(chat_id, message_id)
        try:
            path.write_bytes(data)
        except OSError as exc:
            logger.debug("Failed to write preview cache %s: %s", path, exc)

    async def extract_frame_from_stream(
        self,
        chat_id: int,
        message_id: int,
        stream_url: str,
        duration_seconds: float | None = None,
    ) -> bytes | None:
        """Use ffmpeg to grab a single JPEG frame over HTTP Range streaming without downloading the file."""
        key = (chat_id, message_id)
        if key in self._failed_keys:
            return None

        ffmpeg_bin = find_ffmpeg()
        if not ffmpeg_bin:
            return None

        seek_candidates = [
            min(90, max(5, int(duration_seconds * 0.1))) if duration_seconds and duration_seconds > 10 else 12,
            1,
        ]

        async with self._semaphore:
            # Re-check cache in case a concurrent request just finished it
            cached = self.get_cached_preview(chat_id, message_id)
            if cached:
                return cached

            for seek_sec in seek_candidates:
                data = await self._run_ffmpeg(ffmpeg_bin, stream_url, seek_sec)
                if data:
                    self.save_cached_preview(chat_id, message_id, data)
                    return data

        self._failed_keys.add(key)
        return None

    @staticmethod
    async def _run_ffmpeg(ffmpeg_bin: str, stream_url: str, seek_seconds: int) -> bytes | None:
        cmd = [
            ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            str(seek_seconds),
            "-i",
            stream_url,
            "-frames:v",
            "1",
            "-vf",
            "scale=640:-2",
            "-q:v",
            "4",
            "-f",
            "image2pipe",
            "-vcodec",
            "mjpeg",
            "pipe:1",
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                **windows_subprocess_kwargs(),
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=15.0)
            if proc.returncode == 0 and stdout and stdout.startswith(b"\xff\xd8"):
                return stdout
            if stderr:
                logger.debug("ffmpeg preview stderr: %s", stderr.decode(errors="ignore").strip())
        except asyncio.TimeoutError:
            logger.debug("ffmpeg preview timed out for %s", stream_url)
            try:
                proc.kill()
            except Exception:
                pass
        except Exception as exc:
            logger.debug("ffmpeg preview failed: %s", exc)
        return None
