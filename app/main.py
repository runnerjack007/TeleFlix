from __future__ import annotations

import logging
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import Settings
from app.routers import auth, chats, health, hls, hub, profiles, stream
from app.services.bot_search import BotSearchService
from app.services.cache import MediaMetadataCache, ThumbnailCache
from app.services.crypto_accel import PURE_PYTHON, install_openssl_ige
from app.services.hls_manager import HlsManager
from app.services.hub_store import HubStore
from app.services.hub_sync import HubSyncService
from app.services.media_library import MediaLibraryService, MediaNotFoundError
from app.services.preview_extractor import PreviewExtractor
from app.services.streamer import TelegramVideoStreamer
from app.services.telegram_client import TelegramAuthError, TelegramSessionManager

logger = logging.getLogger(__name__)


def _resolve_static_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        bundled = Path(getattr(sys, "_MEIPASS")) / "app" / "static"
        if bundled.exists():
            return bundled
    return Path(__file__).resolve().parent / "static"


STATIC_DIR = _resolve_static_dir()


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI TeleFlix application."""
    cfg = settings or Settings()

    logging.basicConfig(
        level=logging.DEBUG if cfg.debug else logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    crypto_backend = install_openssl_ige(enabled=cfg.use_openssl_ige)
    if crypto_backend == PURE_PYTHON:
        hint = (
            "see USE_OPENSSL_IGE in .env.example"
            if sys.platform == "win32"
            else 'install cryptg: pip install -e ".[fast]"'
        )
        logger.warning("Telegram decryption is running in pure Python, which limits streaming speed (%s).", hint)
    else:
        logger.info("Telegram decryption backend: %s", crypto_backend)

    session_manager = TelegramSessionManager(cfg)
    metadata_cache = MediaMetadataCache(
        max_items=cfg.metadata_cache_max_items,
        ttl_seconds=cfg.metadata_cache_ttl_seconds,
    )
    thumbnail_cache = ThumbnailCache(max_items=cfg.thumbnail_cache_max_items)
    hub_store = HubStore(cfg.data_dir / "hub.db")
    preview_extractor = PreviewExtractor(cfg)
    hls_manager = HlsManager(cfg)
    hub_sync = HubSyncService(
        settings=cfg,
        session_manager=session_manager,
        hub_store=hub_store,
        metadata_cache=metadata_cache,
        preview_extractor=preview_extractor,
    )
    media_library = MediaLibraryService(
        settings=cfg,
        session_manager=session_manager,
        metadata_cache=metadata_cache,
        thumbnail_cache=thumbnail_cache,
    )
    bot_search = BotSearchService(
        session_manager=session_manager,
        hub_store=hub_store,
        hub_sync=hub_sync,
    )
    streamer = TelegramVideoStreamer(settings=cfg, media_library=media_library)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await session_manager.startup()
        await hub_sync.ensure_live_listener()
        if hub_sync.get_effective_tmdb_key():
            await hub_sync.enrich_pending_tmdb()
        try:
            yield
        finally:
            await hls_manager.cleanup_all()
            await session_manager.shutdown()

    app = FastAPI(
        title=cfg.app_name,
        version="0.1.0",
        lifespan=lifespan,
    )

    app.state.settings = cfg
    app.state.crypto_backend = crypto_backend
    app.state.session_manager = session_manager
    app.state.metadata_cache = metadata_cache
    app.state.thumbnail_cache = thumbnail_cache
    app.state.hub_store = hub_store
    app.state.preview_extractor = preview_extractor
    app.state.hls_manager = hls_manager
    app.state.hub_sync = hub_sync
    app.state.bot_search = bot_search
    app.state.media_library = media_library
    app.state.streamer = streamer

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "HEAD", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=["Accept-Ranges", "Content-Range", "Content-Length", "Content-Disposition", "ETag"],
    )

    @app.exception_handler(TelegramAuthError)
    async def telegram_auth_error_handler(_: Request, exc: TelegramAuthError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})

    @app.exception_handler(MediaNotFoundError)
    async def media_not_found_handler(_: Request, exc: MediaNotFoundError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})

    app.include_router(health.router)
    app.include_router(profiles.router)
    app.include_router(auth.router)
    app.include_router(chats.router)
    app.include_router(hub.router)
    app.include_router(hls.router)
    app.include_router(stream.router)

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.middleware("http")
    async def no_cache_static_ui(request: Request, call_next):
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        return response

    @app.get("/", include_in_schema=False)
    async def serve_index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    return app


app = create_app()
