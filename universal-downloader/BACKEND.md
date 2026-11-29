# Universal Video Downloader — Backend strategy & deploy guide

## Strategy

Host the **whole app on Render (free tier, Docker)**: the FastAPI backend and
the built React frontend run in **one service, same origin**. The backend
serves the frontend's static files and falls back to `index.html` for SPA
routes, so the browser calls `/api/...` on the same host — no separate
frontend host, no CORS juggling in production, and the Android WebView in the
APK talks to one base URL.

- **Why not localhost:** `localhost:8000` only exists on a dev machine. The
  phone (and any user) cannot reach it. The backend must live on a public
  URL with the UI served from the same place.
- **Why not the existing `mehrvia-yt-api` `/api/alldl`:** that endpoint is a
  different contract — it returns one MP4 link + one MP3 link for a URL, with
  no format list, no download jobs, and no progress. This app needs the full
  flow: `extract` (title/thumbnail/**all formats**), a queued `download` job
  with progress over WebSocket, a downloads list, and now a way to fetch the
  finished file to the phone. Bolting that onto `/api/alldl` would mean
  rewriting it into this app anyway, so this app ships as its own service.

## What was changed vs upstream

Source (pristine, untouched): `universal-video-downloader-master/`.
All changes live in this `deploy/` copy only.

| File | Change |
|---|---|
| `backend/main.py` | CORS `allow_origins=["*"]` (was `localhost:5173` only — dev only; this is a public no-auth downloader UI). Backend creates `DOWNLOAD_PATH` at startup (see below). Serves `frontend/dist` at `/` with SPA fallback to `index.html` for non-`/api`, non-`/ws`, non-`/docs`, non-`/health`, non-`/ready` paths, mounted **last** so API/WS/docs keep working. |
| `backend/app/api/routes/downloads.py` | **New `GET /api/downloads/{job_id}/file`** — streams the completed job's file (`FileResponse`, correct filename + content-type). 404 if the job doesn't exist, isn't `completed`, or the file is gone. Serves **only** the filepath recorded for the job in the DB — the client never supplies a path, so no traversal. |
| `frontend/src/App.tsx` | (1) Fixed a pre-existing TS build error: the "Select all" checkbox `ref` callback returned a value, which React 19 types reject (`ref={(el) => { if (el) el.indeterminate = ...; }}`). (2) Added a **"Save to phone"** link on each `completed` job row: plain `<a href="/api/downloads/{id}/file" download>` (same-origin relative URL). In the Android WebView the `download` attribute hands the file to the system DownloadManager. Existing "Copy path" / "Open" buttons untouched. |
| `Dockerfile` | `python:3.11-slim` + `ffmpeg` (apt), `pip install -r backend/requirements.txt`, copies `backend/` + `frontend/dist/`, `ENV DOWNLOAD_PATH=/app/storage/downloads`, `mkdir -p` that dir, `CMD uvicorn main:app --host 0.0.0.0 --port $PORT` (shell form — `$PORT` expands; **not** hardcoded 8000). |
| `render.yaml` | One free-tier Docker web service `mehrvia-universal-downloader`, `healthCheckPath: /health`. `PORT` is injected automatically by Render; `DOWNLOAD_PATH=/app/storage/downloads` is set here. |
| `frontend/dist/` | Production build (`npm ci && npm run build`), committed — the Dockerfile copies it. |

No change to `frontend/src/services/api.ts`: it already uses relative
`baseURL: ''`, which is exactly what same-origin serving needs. The Vite dev
proxy (`localhost:8000`) is dev-only and unused in production.

## Endpoints

| Method | Path | Notes |
|---|---|---|
| GET | `/health` | `{"status":"ok"}` — Render health check |
| GET | `/ready` | 200 when a valid download folder resolves, else 503 |
| POST | `/api/extract` | `{url, cookies?}` → `{title, thumbnail, duration, formats[], playlist_entries[]}` |
| POST | `/api/download` | `{url, title?, format_id?, download_path?, cookies?, thumbnail?}` → `{job_id}` |
| GET | `/api/downloads` | List jobs (id, url, title, status, progress, filepath, format_id, error_message, thumbnail, created_at, updated_at) |
| GET | `/api/downloads/{job_id}/file` | **New.** Streams the completed file. 404 otherwise. |
| DELETE | `/api/cancel/{job_id}` | Cancel a queued/downloading job |
| DELETE | `/api/downloads/{job_id}` | Remove one job |
| DELETE | `/api/downloads` | Remove jobs (`{job_ids: []}` = all) |
| POST | `/api/pause/{job_id}`, `/api/resume/{job_id}`, `/api/retry/{job_id}` | Job controls |
| GET / PUT | `/api/settings` | Persisted settings (incl. `download_path`) |
| WS | `/ws/progress` | Live progress (`{job_id, percent, speed, eta, status}`) |
| GET | `/`, `/assets/*`, any SPA path | Built React UI (SPA fallback to `index.html`) |
| GET | `/docs`, `/openapi.json` | FastAPI docs (still work — mounted before the SPA fallback) |

## Download folder (server-side) — read this

Upstream `POST /api/download` returns **503 `no_valid_download_path`** when no
candidate folder exists, and the UI then shows a "Choose folder" modal. In
the Render container there is **no `~/Downloads` folder**, so out of the box
the app would 503 every download. Fixed two ways (belt and braces):

1. `Dockerfile` sets `ENV DOWNLOAD_PATH=/app/storage/downloads` and
   `mkdir -p`s it at image build; `render.yaml` sets the same env var.
2. `backend/main.py` startup creates `settings.DOWNLOAD_PATH` with
   `mkdir(parents=True, exist_ok=True)` if it is set — so even a fresh
   container, or a local run with a fresh `DOWNLOAD_PATH`, works without any
   manual step.

Verified locally: server started with `HOME` pointing at an empty dir (no
`Downloads`) and `DOWNLOAD_PATH` pointing at a **not-yet-existing** dir — the
dir was created at startup, `GET /ready` returned 200, and
`POST /api/download` with **no** `download_path` in the body returned 200
with a `job_id` (no 503, no ChooseFolder path). See `TEST-LOG.md`.

## ffmpeg

`yt-dlp` needs `ffmpeg` to merge separate video+audio streams and for
audio-only/MP3 post-processing. The Dockerfile installs it via apt
(`python:3.11-slim` has none). Local test VM already had ffmpeg 8.1.2.

## Ephemeral disk — Render free tier

Render's free-tier disk is **ephemeral**: files in `/app/storage/downloads`
(and the SQLite DB at `backend/storage/downloader.db`) disappear on every
deploy/restart, and the free instance sleeps after inactivity. The intended
flow is **download-then-fetch**: the server downloads the video, the phone
fetches it immediately via `GET /api/downloads/{job_id}/file` ("Save to
phone"). Do not treat the server as storage — completed files should be
fetched promptly, and old jobs/files may vanish after a restart. (A Render
persistent disk is a paid add-on and is not used here.)

## Deploy steps

1. Push **this directory** (`deploy/`) to a **new GitHub repo** (e.g.
   `mehrvia-universal-downloader`). Commit `frontend/dist/` too — the
   Dockerfile copies it from the repo. (`.gitignore` excludes `.venv/`,
   `node_modules/`, `backend/storage/`, `__pycache__`.)
2. Render Dashboard → **New → Blueprint** → pick that repo. Render reads
   `render.yaml` and creates the `mehrvia-universal-downloader` Docker web
   service (free plan).
3. Wait for the build + deploy. Check `https://<service>.onrender.com/health`
   → `{"status":"ok"}`.
4. Open `https://<service>.onrender.com/` — the React UI loads. Paste a video
   URL, extract, pick a format, download, then tap **"Save to phone"** on the
   completed row. First request after idle can take ~1 min (free tier wakes).
5. Rebuild the frontend after any UI change: `cd frontend && npm run build`,
   commit the new `dist/`, push — Render redeploys automatically.

## Config (env vars)

| Var | Default | Notes |
|---|---|---|
| `PORT` | `8000` | Set automatically by Render; backend reads it via `settings.PORT` (`BIND` defaults to `0.0.0.0`). Local test used `PORT=8123` to prove it is honoured. |
| `BIND` | `0.0.0.0` | |
| `DOWNLOAD_PATH` | unset | Set to `/app/storage/downloads` in Dockerfile + render.yaml; backend creates it at startup. |
| `DB_PATH` | `./storage/downloader.db` | Relative to the backend working dir (`/app/backend` in the image). |
| `MAX_CONCURRENT` | `2` | Set to `2` in render.yaml. |
| `FFMPEG_PATH`, `PROXY`, `COOKIES_PATH` | unset | Optional upstream settings. |

## Local verification status

Verified locally on 2026-11-29 — see `TEST-LOG.md` for exact commands,
outputs and timings. Real extract + download + `/file` fetch all passed
(title `Big_Buck_Bunny_360_10s_1MB`, 1 format, job completed, 991,017-byte
file, md5-verified, ffprobe-decodes). **Not yet verified on Render** — the
Docker build could not be run here (no Docker in this VM) and nothing has
been deployed. YouTube/Vimeo both block yt-dlp from this VM (bot-check /
login-required); that is a VM-egress limitation, not an app bug, and may not
apply on Render.

## Repo + Render status (2026-11-29)

- The bundle is committed locally in this directory (git commit `47799d3`, 77 files, clean tree) and ready to push.
- **Blocked: GitHub repo creation failed.** `create_repository` for `mehrvia-universal-downloader` returned `403 Resource not accessible by integration` — the Muse GitHub App token cannot create repositories, only work in repositories already selected for it. The user approved the attempt; GitHub itself refused.
- **To unblock (2 minutes, in the browser):**
  1. On github.com, create an **empty public** repo named `mehrvia-universal-downloader` (no README, no .gitignore — this bundle brings its own files).
  2. Add that repo to the Muse GitHub App installation (GitHub Settings → Applications → Muse → Repository access → add it), so Muse can push to it.
  3. Push this directory to it (manifest `/tmp/uvd-manifest.bin` lists the 77 files; or `git push` from here once a remote exists).
- **Then deploy on Render (Dashboard → New → Blueprint → pick the repo):** Render reads `render.yaml`, builds the Dockerfile, and gives the service URL (e.g. `https://mehrvia-universal-downloader.onrender.com`). Free tier sleeps when idle — first load takes ~1 minute.
- **Then finish the APK:** put that URL into `BACKEND_URL` in `~/workspace/android-build/downloader/src/com/mehrvia/downloader/MainActivity.java`, rebuild with `build.sh` (already v1.7 / versionCode 8), verify `Extract` + a small download live against the Render URL, and deliver the APK.

## Alternative route — no new GitHub repo needed (staged 2026-11-29)

This copy is staged at `universal-downloader/` inside the existing
`mehrvia-yt-api` repo (already connected to the Muse GitHub app), so Ahmad
does NOT need to create `mehrvia-universal-downloader` or add it to the app.

- Push this folder as-is (81 files incl. `frontend/dist/` — see dist fix below).
  Existing files (`app.py`, `requirements.txt`, `Dockerfile`, `DEPLOY.md`) are
  untouched, so the live blog API service is not changed by the push. One
  side-effect: the push may trigger one rebuild of that service (same code).
- Render Dashboard → **New → Web Service** → pick `mehrvia-yt-api` →
  **Root Directory: `universal-downloader`** → Runtime: **Docker** →
  Health check path `/health` → env vars `DOWNLOAD_PATH=/app/storage/downloads`,
  `MAX_CONCURRENT=2` (free plan). Render's monorepo docs confirm a service can
  point at a subdirectory and Docker services build from that root.
  (Do NOT use Blueprint here: `render.yaml` is not at the repo root.)
- Then finish the APK: put the new service URL into `BACKEND_URL` in
  `~/workspace/android-build/downloader/src/com/mehrvia/downloader/MainActivity.java`,
  rebuild v1.7 with `build.sh`, verify Extract + a small download live, deliver.

### dist fix (found while staging)

`frontend/.gitignore` (Vite default) ignored `dist/`, so the original 77-file
commit did NOT include the prebuilt frontend and the Dockerfile's
`COPY frontend/dist/` would have failed on Render. Fixed here only:
`frontend/.gitignore` now has `!dist` and the 4 built files
(`index.html`, `vite.svg`, `index-*.css`, `index-*.js` with "Save to phone")
are included — 81 files total. The same one-line fix applies if the
separate-repo route is used instead.
