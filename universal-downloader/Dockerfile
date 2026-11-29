# Universal Video Downloader — Render deploy (Docker, free tier)
# FastAPI backend + built React frontend served same-origin by uvicorn.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    # Server-side download folder. Render's free disk is ephemeral and there
    # is no ~/Downloads in the container, so downloads go here; the backend
    # also creates this directory at startup if it is missing.
    DOWNLOAD_PATH=/app/storage/downloads

WORKDIR /app

# yt-dlp needs ffmpeg to merge separate video+audio streams (and for
# bestaudio/mp3 post-processing).
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /app/storage/downloads

# Backend deps first (better layer caching).
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt

# App code + prebuilt frontend (built locally with `npm run build`).
COPY backend/ /app/backend/
COPY frontend/dist/ /app/frontend/dist/

WORKDIR /app/backend

# Render injects $PORT at runtime; shell form expands it (do NOT hardcode 8000).
CMD uvicorn main:app --host 0.0.0.0 --port $PORT
