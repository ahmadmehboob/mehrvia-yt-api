# Local test log — Universal Video Downloader deploy bundle

Date: 2026-11-29 (PKT). All times below are PKT unless noted.
Machine: this VM (Python 3.12.3, Node 24.22.1, npm 10.9.4, ffmpeg/ffprobe 8.1.2).
Server under test: patched backend in `deploy/backend`, venv
`deploy/backend/.venv`, run with
`HOME=/tmp/uvd-test-home DOWNLOAD_PATH=/tmp/uvd-test-dl PORT=8123 uvicorn main:app --host 0.0.0.0 --port 8123`
(`HOME` pointed at an empty dir with **no** `Downloads` folder;
`DOWNLOAD_PATH` pointed at a **not-yet-existing** dir, to prove the
startup-mkdir fix.)

## 1. Frontend build

```
cd deploy/frontend && npm ci        # added 299 packages in 20s
npm run build
# FIRST ATTEMPT FAILED (pre-existing upstream bug, not caused by our patch):
#   src/App.tsx(339,17): error TS2322: Type '(el: HTMLInputElement | null) => boolean | null'
#   is not assignable to type 'Ref<HTMLInputElement> | undefined'.
# Fix: ref={(el) => { if (el) el.indeterminate = someSelected && !allSelected; }}
# + added "Save to phone" <a href={`/api/downloads/${j.id}/file`} download> on completed rows.
# SECOND ATTEMPT:
#   vite v7.3.1 building ... ✓ 88 modules transformed.
#   dist/index.html 1.03 kB, dist/assets/index-BCwVhCY3.css 5.22 kB,
#   dist/assets/index-DlcZCHv7.js 249.54 kB — ✓ built in 2.42s
# Verified in built bundle: grep "Save to phone" dist/assets/*.js → 1 hit;
# grep "/api/downloads/.../file" → "/api/downloads/${j.id}/file"
```

## 2. Backend start (download-folder proof)

```
rm -rf /tmp/uvd-test-home /tmp/uvd-test-dl && mkdir -p /tmp/uvd-test-home
# (no Downloads folder under the fake HOME; /tmp/uvd-test-dl does NOT exist yet)
HOME=/tmp/uvd-test-home DOWNLOAD_PATH=/tmp/uvd-test-dl PORT=8123 uvicorn main:app --host 0.0.0.0 --port 8123
# log: "Application startup complete. Uvicorn running on http://0.0.0.0:8123"
ls -ld /tmp/uvd-test-dl   # drwxrwx--- ... Nov 29 02:32 /tmp/uvd-test-dl  ← created by backend at startup
curl http://127.0.0.1:8123/health   # {"status":"ok"}
curl -o /dev/null -w "%{http_code}" http://127.0.0.1:8123/ready   # 200 (was 503-class before the fix when no folder exists)
```

`PORT=8123` honoured (server listened on 8123, not 8000); `BIND` is `0.0.0.0`.

## 3. YouTube extract — BLOCKED by YouTube (VM egress)

```
curl -X POST http://127.0.0.1:8123/api/extract -d '{"url":"https://www.youtube.com/watch?v=jNQXAC9IVRw"}'
# HTTP 422 in 2.46s
# {"detail":"ERROR: [youtube] jNQXAC9IVRw: Unable to download API page:
#  [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: self-signed
#  certificate in certificate chain ..."}
```

Cause: this VM's egress proxy MITMs TLS; its CA is in
`/run/hatch/egress-tls/ca-bundle.pem` (env `SSL_CERT_FILE`). Plain `urllib`
and `curl` trust it (curl youtube → 200), but **yt-dlp loads certifi's
bundle by default** (`use_certifi=True`), ignoring `SSL_CERT_FILE`.
Test-only fix (venv only, NOT the deploy bundle — Render has no such proxy):
appended the proxy CA to the venv's certifi bundle:
`cat /run/hatch/egress-tls/ca-bundle.pem >> .venv/.../certifi/cacert.pem`.

Retry after the CA fix:
```
# HTTP 422 in 2.92s
# {"detail":"ERROR: [youtube] jNQXAC9IVRw: Sign in to confirm you're not a bot.
#  Use --cookies-from-browser or --cookies for the authentication. ..."}
```
YouTube bot-checks this VM's egress IP. Confirmed directly with the venv's
`yt-dlp` CLI too (same error). This is a VM-egress limitation, not an app bug.

## 4. Vimeo fallback — login required

```
yt-dlp --no-download --print title "https://vimeo.com/76979871"
# ERROR: [vimeo] 76979871: The web client only works when logged-in. Use --cookies ...
yt-dlp ... "https://vimeo.com/1084537"   # same login-required error
curl POST /api/extract {"url":"https://vimeo.com/76979871"}  # HTTP 422 in 1.65s, same error
```

Also tried: Google sample bucket mp4 → HTTP 403 from this egress.
`https://commondatastorage.googleapis.com/gtv-videos-bucket/sample/BigBuckBunny.mp4`
→ `ERROR: [generic] BigBuckBunny: Unable to download webpage: HTTP Error 403`.

## 5. Working source — real extract + download (test-videos.co.uk, direct mp4)

```
yt-dlp --no-download --print "%(title)s | %(ext)s | %(filesize)s" \
  "https://test-videos.co.uk/vids/bigbuckbunny/mp4/h264/360/Big_Buck_Bunny_360_10s_1MB.mp4"
# Big_Buck_Bunny_360_10s_1MB | mp4 | NA

curl -X POST http://127.0.0.1:8123/api/extract -d '{"url":"https://test-videos.co.uk/vids/bigbuckbunny/mp4/h264/360/Big_Buck_Bunny_360_10s_1MB.mp4"}'
# HTTP 200 in 1.33s (02:32:50 PKT)
# {"title": "Big_Buck_Bunny_360_10s_1MB", "thumbnail": null, "duration": null,
#  "formats": [{"format_id": "mp4", "ext": "mp4", "resolution": null,
#               "filesize": null, "vcodec": null, "acodec": null}],
#  "playlist_entries": []}
# → title: Big_Buck_Bunny_360_10s_1MB, formats: 1
```

## 6. Download job (no download_path supplied — server must resolve its own folder)

```
curl -X POST http://127.0.0.1:8123/api/download -d \
  '{"url":"https://test-videos.co.uk/vids/bigbuckbunny/mp4/h264/360/Big_Buck_Bunny_360_10s_1MB.mp4","title":"Big_Buck_Bunny_360_10s_1MB","format_id":"mp4"}'
# HTTP 200 in 0.06s (02:32:55 PKT) — NO 503, NO ChooseFolder path
# {"job_id":"d0315847-da39-450a-8339-e7d152a6b507"}

# Poll GET /api/downloads (02:33:00, ~5s after POST):
# d0315847 completed 100.0 /tmp/uvd-test-dl/Big_Buck_Bunny_360_10s_1MB.mp4 None
# (still completed on polls at 02:33:02–02:33:10)
ls -l /tmp/uvd-test-dl/   # -rw-rw---- 991017 ... Big_Buck_Bunny_360_10s_1MB.mp4
```

## 7. New endpoint GET /api/downloads/{job_id}/file

```
curl -D headers.txt -o /tmp/uvd-fetched.mp4 \
  http://127.0.0.1:8123/api/downloads/d0315847-da39-450a-8339-e7d152a6b507/file
# HTTP 200 in 0.05s, 991017 bytes (02:33:14 PKT)
# Response headers:
#   content-type: video/mp4
#   content-disposition: attachment; filename="Big_Buck_Bunny_360_10s_1MB.mp4"
#   content-length: 991017
#   accept-ranges: bytes
md5sum /tmp/uvd-fetched.mp4 /tmp/uvd-test-dl/Big_Buck_Bunny_360_10s_1MB.mp4
# 998c59f9d2db205c1302cabfc168a18b  (both — identical)
ffprobe -v error -show_entries format=duration,size -show_entries stream=codec_type,codec_name,width,height /tmp/uvd-fetched.mp4
# codec_name=h264, codec_type=video, width=640, height=360, duration=10.000000, size=991017
# → file decodes/plays fine.

# Negative checks:
curl /api/downloads/00000000-0000-0000-0000-000000000000/file  # 404
curl "/api/downloads/..%2F..%2Fetc%2Fpasswd/file"              # 404 (traversal attempt)
```

## 8. Frontend served same-origin + SPA fallback + API intact

```
curl http://127.0.0.1:8123/                    # 200 text/html — React index.html (<!doctype html>...)
JS=$(curl -s http://127.0.0.1:8123/ | grep -o '/assets/index-[^"]*\.js')  # /assets/index-DlcZCHv7.js
curl http://127.0.0.1:8123$JS                     # 200, 249537 bytes
grep -c "Save to phone" <served JS>              # 1
grep -o '/api/downloads/${j.id}/file' <served JS> # hit — the completed-row link is in the served bundle
curl http://127.0.0.1:8123/some/spa/route         # 200, returns index.html (SPA fallback)
curl -o /dev/null -w "%{http_code}" /docs         # 200
curl -o /dev/null -w "%{http_code}" /openapi.json # 200
curl -o /dev/null -w "%{http_code}" /api/unknown  # 404 (not swallowed by SPA fallback)
curl -o /dev/null -w "%{http_code}" /api/settings # 200
```

## 9. Environment interruptions (recorded honestly)

- Mid-test the VM/service restarted once: the running uvicorn was killed and
  `/tmp` was wiped (`/tmp/uvd-test-dl` gone). `~/workspace` (deploy bundle,
  venv) survived, except the earlier certifi CA append had to be re-applied.
  Server was restarted with the same command/env and all tests above are from
  the restarted run.
- `docker` is **not installed** in this VM, so the Dockerfile could not be
  build-tested locally. `render.yaml` was validated as YAML (parses cleanly).
  Docker build + Render deploy remain unverified until actually run on Render.

## Summary of results

| Check | Result |
|---|---|
| Frontend build | PASS (after fixing 1 pre-existing TS error + adding Save to phone) |
| `GET /health` | 200 `{"status":"ok"}` |
| `GET /ready` | 200 (download folder auto-created at startup) |
| `POST /api/extract` (YouTube) | 422 — YouTube bot-check on this VM's IP (not an app bug) |
| `POST /api/extract` (Vimeo) | 422 — Vimeo login-required (not an app bug) |
| `POST /api/extract` (direct mp4) | **200, title `Big_Buck_Bunny_360_10s_1MB`, 1 format** |
| `POST /api/download` (no download_path) | **200, job `d0315847-…`, no 503** |
| Job completion | **completed, 100%, file 991,017 bytes on disk** |
| `GET /api/downloads/{id}/file` | **200, 991,017 bytes, md5 `998c59f9d2db205c1302cabfc168a18b`, ffprobe h264 640×360 10.0s** |
| 404 / traversal | 404 as specified |
| `GET /` + SPA fallback + `/docs` | 200, UI served, "Save to phone" in served bundle |
| Docker build / Render deploy | **NOT verified** (no Docker here; nothing deployed) |
