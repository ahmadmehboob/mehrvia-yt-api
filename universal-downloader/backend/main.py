import logging
import mimetypes
import shutil
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import api_router, health_router_instance as health_router
from app.api.websocket import register_progress_callback, router as ws_router
from app.core.config import settings
from app.downloader.manager import start_manager

logger = logging.getLogger(__name__)

app = FastAPI(title="Universal Video Downloader", version="0.1.0")

# --- Mehrvia deploy patch: public no-auth downloader UI served same-origin,
# --- so CORS is opened to all origins (was localhost:5173 only, dev only).
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)
app.include_router(health_router)
app.include_router(ws_router)


@app.on_event("startup")
async def startup():
    # Enable debug logging for entire app (every file in the flow)
    _debug_loggers = (
        "app.core.config",
        "app.database.session",
        "app.database.repositories",
        "app.services.disk",
        "app.downloader.queue",
        "app.downloader.manager",
        "app.downloader.ytdlp_wrapper",
        "app.api.routes.extract",
        "app.api.routes.downloads",
        "app.api.routes.health",
        "app.api.routes.settings",
        "app.api.websocket",
    )
    for name in _debug_loggers:
        logging.getLogger(name).setLevel(logging.DEBUG)
    # --- Mehrvia deploy patch: on a server (e.g. Render) there is no
    # --- ~/Downloads folder, so POST /api/download would 503 with
    # --- no_valid_download_path. Ensure the configured DOWNLOAD_PATH
    # --- exists at startup so downloads work out of the box.
    if settings.DOWNLOAD_PATH:
        try:
            Path(settings.DOWNLOAD_PATH).mkdir(parents=True, exist_ok=True)
            logger.info("Download folder ready: %s", settings.DOWNLOAD_PATH)
        except Exception as e:
            logger.warning("Could not create DOWNLOAD_PATH %s: %s", settings.DOWNLOAD_PATH, e)
    # Validate FFmpeg
    ffmpeg = shutil.which("ffmpeg") or (settings.FFMPEG_PATH if settings.FFMPEG_PATH else None)
    if not ffmpeg and settings.FFMPEG_PATH:
        ffmpeg = str(Path(settings.FFMPEG_PATH).resolve()) if Path(settings.FFMPEG_PATH).exists() else None
    if not ffmpeg:
        logger.warning("FFmpeg not found on PATH or FFMPEG_PATH; some downloads may fail.")
    # Validate yt-dlp
    try:
        import yt_dlp  # noqa: F401
    except ImportError:
        raise RuntimeError("yt-dlp not installed. Run: pip install yt-dlp")
    await start_manager()
    register_progress_callback()


# --- Mehrvia deploy patch: serve the built React frontend same-origin.
# --- Mounted LAST so /api, /ws, /docs, /health, /ready keep working.
# --- DIST = deploy/frontend/dist (built with `npm run build`).
_DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"

if _DIST.is_dir() and (_DIST / "index.html").is_file():
    _RESERVED_PREFIXES = ("api/", "ws", "docs", "health", "ready", "openapi.json", "redoc")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def _spa_fallback(full_path: str):
        # Real static files (JS/CSS/assets) are served as-is;
        # every other non-API path falls back to the SPA entry point.
        if not full_path:
            return FileResponse(_DIST / "index.html", media_type="text/html")
        if not any(
            full_path == p.rstrip("/") or full_path.startswith(p) for p in _RESERVED_PREFIXES
        ):
            candidate = (_DIST / full_path).resolve()
            if candidate.is_file() and str(candidate).startswith(str(_DIST.resolve())):
                return FileResponse(candidate, media_type=mimetypes.guess_type(candidate.name)[0])
            return FileResponse(_DIST / "index.html", media_type="text/html")
        from fastapi import HTTPException

        raise HTTPException(status_code=404, detail="Not Found")

    app.mount("/", StaticFiles(directory=_DIST, html=True), name="frontend")
    logger.info("Serving frontend from %s", _DIST)
else:
    logger.warning("Frontend dist not found at %s; serving API only.", _DIST)


if __name__ == "__main__":
    uvicorn.run("main:app", host=settings.BIND, port=settings.PORT, reload=True)
