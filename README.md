# Shorts Maker AI

Shorts Maker AI is a native Android client and self-hosted processing backend for turning creator-owned video files into captioned vertical clips. This repository implements a real upload → full-video transcription → moment ranking → FFmpeg rendering → download workflow. It does **not** download videos from social platforms, bypass DRM, or claim to perform face tracking. Use only videos you own or are authorized to process.

## What works

- Android app (Kotlin, Jetpack Compose): choose a local video with Android's file picker, select clip length/language/resolution, upload to your backend, observe real upload and server job states, and save completed MP4 clips to Downloads.
- Backend (FastAPI): validates videos with `ffprobe`, enforces the five-hour limit, transcribes audio in bounded chunks through the OpenAI Audio Transcriptions API, ranks transcript windows, creates vertical 9:16 clips with burned-in SRT subtitles using FFmpeg, and serves job status and clip downloads.
- Processing status is based on actual stages and FFmpeg progress. A job fails clearly if required tools/credentials are missing; there is no simulated completion.

## Backend setup

Requirements: Python 3.11+, FFmpeg/ffprobe on `PATH`, and an OpenAI API key with transcription access.

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export OPENAI_API_KEY="your-key"
# Optional: set a long random token; clients must send it as Bearer authorization.
export API_TOKEN="your-private-token"
uvicorn app:app --host 0.0.0.0 --port 8000
```

Set `DATA_DIR` to persistent storage before deployment. The API binds without TLS in this local-development command; deploy behind HTTPS and a trusted reverse proxy. Configure firewall and storage limits, restrict access, and review privacy/retention obligations before accepting user media. SQLite job records survive restarts, but active jobs are not automatically resumed. The worker currently handles one job at a time. `API_TOKEN` is a shared deployment token, **not** a user account system; do not expose a shared-token server as a public multi-user service.

API endpoints: `GET /health`, `POST /jobs` (multipart `video`, `clip_duration`, `language`, `resolution`), `GET /jobs/{id}`, `POST /jobs/{id}/cancel`, and `GET /jobs/{id}/clips/{clip_id}`. Set `API_TOKEN` to require bearer authentication. Uploads are limited by the five-hour duration check and server configuration; set proxy/body-size and disk quotas appropriate to your deployment.

## Android build

Open `android/` in Android Studio (JDK 17, Android SDK 35). For an emulator, the default backend URL is `http://10.0.2.2:8000`; for a device, pass your reachable HTTPS API URL and optional token:

```bash
cd android
./gradlew assembleDebug -PapiBaseUrl=https://your-api.example.com -PapiToken=your-private-token
```

Install `app/build/outputs/apk/debug/app-debug.apk`. Do not put a production shared API token in a distributed APK; use an authenticated per-user backend before public release. The app requires network permission and only reads a video after the user selects it through the system picker.

## Current limitations (not represented as implemented features)

This is a working processing MVP, not the full product specification. It has no Firebase/email account system, social-platform URL integrations, resumable/chunked uploads, cloud object storage, durable distributed queue, project sync, pause/resume, push notifications, editor timeline, face/speaker tracking, animated word highlighting, Hindi/Nepali transcription guarantees, or release-signed APK. The transcription API's supported languages and quality depend on the provider. Vertical framing uses a centered crop; inspect results when the subject moves. The backend retains source and output files under `DATA_DIR`; configure a retention policy and cleanup before production. API cancellation is cooperative between processing steps and does not promise to interrupt every active FFmpeg/API call.

## Tests

Run backend checks with `cd backend && python -m unittest -v`. End-to-end transcription/render tests require FFmpeg and a valid API key; they incur API charges. Android compilation can be checked with `cd android && ./gradlew assembleDebug` in an Android SDK environment.
