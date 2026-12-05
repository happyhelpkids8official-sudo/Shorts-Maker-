import json
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Optional

import requests
from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse

ROOT = Path(os.getenv("DATA_DIR", "./data")).resolve()
UPLOADS = ROOT / "uploads"
OUTPUTS = ROOT / "outputs"
TMP = ROOT / "tmp"
for directory in (UPLOADS, OUTPUTS, TMP):
    directory.mkdir(parents=True, exist_ok=True)
DB = ROOT / "jobs.sqlite3"
MAX_SECONDS = 5 * 60 * 60
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", str(20 * 1024**3)))
TOKEN = os.getenv("API_TOKEN", "")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
app = FastAPI(title="Shorts Maker AI API", version="0.1.0")
worker_lock = threading.Lock()
cancelled: set[str] = set()


def connect():
    connection = sqlite3.connect(DB, timeout=30)
    connection.row_factory = sqlite3.Row
    return connection


def init_db():
    with connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY, status TEXT NOT NULL, progress REAL NOT NULL,
            message TEXT NOT NULL, video_path TEXT NOT NULL, duration REAL,
            clip_duration INTEGER NOT NULL, language TEXT NOT NULL,
            resolution INTEGER NOT NULL, clips TEXT NOT NULL DEFAULT '[]',
            error TEXT, created REAL NOT NULL)""")


init_db()


def authorize(authorization: Optional[str]):
    if TOKEN and authorization != f"Bearer {TOKEN}":
        raise HTTPException(status_code=401, detail="Invalid or missing bearer token")


def update(job_id: str, status: str, progress: float, message: str,
           clips=None, error=None):
    with connect() as db:
        db.execute("UPDATE jobs SET status=?, progress=?, message=?, clips=COALESCE(?, clips), error=? WHERE id=?",
                   (status, max(0.0, min(progress, 100.0)), message,
                    json.dumps(clips) if clips is not None else None, error, job_id))


def check_cancel(job_id: str):
    if job_id in cancelled:
        raise InterruptedError("Job cancelled by user")


def run(command, timeout=None):
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout)[-4000:])
    return result.stdout.strip()


def probe(path: Path):
    raw = run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type",
               "-of", "json", str(path)], timeout=120)
    data = json.loads(raw)
    duration = float(data.get("format", {}).get("duration", 0))
    if duration <= 0 or duration > MAX_SECONDS:
        raise ValueError("Video duration must be greater than zero and no more than 5 hours")
    if not any(stream.get("codec_type") == "video" for stream in data.get("streams", [])):
        raise ValueError("The uploaded file does not contain a video stream")
    return duration


def transcribe(path: Path, duration: float, job_id: str, language: str):
    if not OPENAI_API_KEY:
        raise RuntimeError("Server is missing OPENAI_API_KEY; transcription cannot run")
    segments = []
    chunk_seconds = 600
    chunks = max(1, int((duration + chunk_seconds - 1) // chunk_seconds))
    for index in range(chunks):
        check_cancel(job_id)
        start = index * chunk_seconds
        audio = TMP / f"{job_id}-{index}.mp3"
        chunk_duration = min(chunk_seconds, duration - start)
        run(["ffmpeg", "-nostdin", "-y", "-ss", str(start), "-i", str(path), "-t",
             str(chunk_duration), "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k", str(audio)], timeout=900)
        try:
            with audio.open("rb") as media:
                response = requests.post(
                    "https://api.openai.com/v1/audio/transcriptions",
                    headers={"Authorization": f"Bearer {OPENAI_API_KEY}"},
                    data={"model": "whisper-1", "response_format": "verbose_json",
                          "timestamp_granularities[]": "segment",
                          **({"language": {"English": "en", "Hindi": "hi", "Nepali": "ne"}[language]}
                             if language != "Auto-detect" else {})},
                    files={"file": (audio.name, media, "audio/mpeg")}, timeout=(30, 1800))
            if not response.ok:
                raise RuntimeError(f"Transcription API returned {response.status_code}: {response.text[:1000]}")
            payload = response.json()
            for segment in payload.get("segments", []):
                text = segment.get("text", "").strip()
                if text:
                    segments.append({"start": float(segment["start"]) + start,
                                     "end": float(segment["end"]) + start, "text": text})
        finally:
            audio.unlink(missing_ok=True)
        update(job_id, "transcribing", 10 + 35 * (index + 1) / chunks,
               f"Transcribed audio chunk {index + 1} of {chunks}")
    if not segments:
        raise RuntimeError("No speech was detected; cannot create transcript-based clips")
    return segments


CUES = ("?", "!", "wow", "amazing", "important", "secret", "why", "how", "best", "worst",
        "never", "always", "love", "hate", "funny", "learn", "tip", "mistake", "because",
        "incredible", "surprising", "actually", "remember", "लेकिन", "क्यों", "कैसे")


def choose_clips(segments, requested, video_duration):
    windows = []
    # Candidate windows begin at speech boundaries. Score transcript cues and avoid silent-only starts.
    for first, segment in enumerate(segments):
        start = max(0.0, float(segment["start"]) - 0.6)
        end = min(video_duration, start + requested)
        if end - start < requested * 0.6:
            continue
        included = [s for s in segments[first:] if s["start"] < end and s["end"] > start]
        if not included:
            continue
        text = " ".join(s["text"] for s in included).lower()
        cues = sum(text.count(cue) for cue in CUES)
        words = len(re.findall(r"\w+", text))
        # Prefer speech-rich windows, complete sentence endings, and explicit conversational cues.
        density = min(words / max(1, requested), 3.0)
        ending = 0.8 if included[-1]["text"].rstrip().endswith((".", "!", "?")) else 0.0
        score = cues * 1.4 + density + ending
        windows.append((score, start, end, text))
    windows.sort(reverse=True)
    selected = []
    for score, start, end, _ in windows:
        if all(end <= item["start"] or start >= item["end"] for item in selected):
            selected.append({"start": start, "end": end, "score": score})
        if len(selected) == 5:
            break
    return sorted(selected, key=lambda clip: clip["start"])


def srt_time(seconds):
    ms = max(0, int(seconds * 1000))
    hours, ms = divmod(ms, 3_600_000)
    minutes, ms = divmod(ms, 60_000)
    secs, ms = divmod(ms, 1000)
    return f"{hours:02}:{minutes:02}:{secs:02},{ms:03}"


def escape_subtitle(text):
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")


def render_clip(source, output, subtitle_file, start, end, resolution, segments, job_id):
    clip_duration = end - start
    lines = []
    for segment in segments:
        a, b = max(segment["start"], start), min(segment["end"], end)
        if b <= a:
            continue
        lines.append(f"{len(lines)+1}\n{srt_time(a-start)} --> {srt_time(b-start)}\n{segment['text']}\n")
    subtitle_file.write_text("\n".join(lines), encoding="utf-8")
    height, width = resolution, int(resolution * 9 / 16)
    # Center crop is intentionally used; no face/speaker tracking is claimed.
    filter_chain = (f"scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,"
                    f"crop={width}:{height},setsar=1,subtitles={escape_subtitle(str(subtitle_file))}:"
                    "force_style='FontName=DejaVu Sans,FontSize=22,Outline=2,Shadow=1,"
                    "Alignment=2,MarginV=70'")
    command = ["ffmpeg", "-nostdin", "-y", "-ss", f"{start:.3f}", "-i", str(source), "-t",
               f"{clip_duration:.3f}", "-vf", filter_chain, "-c:v", "libx264", "-preset", "veryfast",
               "-crf", "22", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(output)]
    run(command, timeout=max(900, int(clip_duration * 5)))
    check_cancel(job_id)


def process_job(job_id):
    if not worker_lock.acquire(blocking=False):
        update(job_id, "queued", 0, "Waiting for the single processing worker")
        # The worker is started by a thread per submission; a queued waiter obtains the lock later.
        with worker_lock:
            _process_locked(job_id)
        return
    try:
        _process_locked(job_id)
    finally:
        worker_lock.release()


def _process_locked(job_id):
    with connect() as db:
        row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not row:
        return
    try:
        check_cancel(job_id)
        source = Path(row["video_path"])
        duration = probe(source)
        with connect() as db:
            db.execute("UPDATE jobs SET duration=? WHERE id=?", (duration, job_id))
        update(job_id, "transcribing", 5, "Checking the complete video and preparing speech recognition")
        segments = transcribe(source, duration, job_id, row["language"])
        check_cancel(job_id)
        update(job_id, "analyzing", 48, "Ranking transcript moments across the full video")
        candidates = choose_clips(segments, row["clip_duration"], duration)
        if not candidates:
            raise RuntimeError("No suitable speech windows were found for the requested clip length")
        results = []
        for index, clip in enumerate(candidates):
            check_cancel(job_id)
            clip_id = str(uuid.uuid4())
            output = OUTPUTS / f"{job_id}-{clip_id}.mp4"
            subtitle = TMP / f"{job_id}-{clip_id}.srt"
            update(job_id, "rendering", 50 + 49 * index / len(candidates),
                   f"Rendering clip {index + 1} of {len(candidates)}")
            render_clip(source, output, subtitle, clip["start"], clip["end"],
                        row["resolution"], segments, job_id)
            subtitle.unlink(missing_ok=True)
            results.append({"id": clip_id, "start": round(clip["start"], 2),
                            "end": round(clip["end"], 2), "download_path": f"/jobs/{job_id}/clips/{clip_id}"})
            update(job_id, "rendering", 50 + 49 * (index + 1) / len(candidates),
                   f"Rendered clip {index + 1} of {len(candidates)}", clips=results)
        update(job_id, "completed", 100, f"Created {len(results)} vertical clips", clips=results)
    except InterruptedError as exc:
        update(job_id, "cancelled", 0, str(exc), error=str(exc))
    except Exception as exc:
        update(job_id, "failed", 0, "Processing failed", error=str(exc)[:2000])


@app.get("/health")
def health():
    return {"status": "ok", "ffmpeg": shutil.which("ffmpeg") is not None,
            "ffprobe": shutil.which("ffprobe") is not None,
            "transcription_configured": bool(OPENAI_API_KEY)}


@app.post("/jobs", status_code=202)
def create_job(authorization: Optional[str] = Header(None), video: UploadFile = File(...),
               clip_duration: int = Form(30), language: str = Form("Auto-detect"),
               resolution: int = Form(720)):
    authorize(authorization)
    if clip_duration not in (15, 30, 45, 60, 90):
        raise HTTPException(400, "clip_duration must be 15, 30, 45, 60, or 90 seconds")
    if language not in ("Auto-detect", "English", "Hindi", "Nepali"):
        raise HTTPException(400, "Unsupported language selection")
    if resolution not in (720, 1080):
        raise HTTPException(400, "resolution must be 720 or 1080")
    job_id = str(uuid.uuid4())
    destination = UPLOADS / f"{job_id}{Path(video.filename or 'video.mp4').suffix[:12]}"
    size = 0
    try:
        with destination.open("wb") as target:
            while chunk := video.file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, "Upload exceeds configured MAX_UPLOAD_BYTES")
                target.write(chunk)
        if size == 0:
            raise HTTPException(400, "Uploaded file is empty")
        duration = probe(destination)
    except HTTPException:
        destination.unlink(missing_ok=True)
        raise
    except Exception as exc:
        destination.unlink(missing_ok=True)
        raise HTTPException(400, f"Invalid or unsupported video: {str(exc)[:500]}") from exc
    with connect() as db:
        db.execute("INSERT INTO jobs(id,status,progress,message,video_path,duration,clip_duration,language,resolution,created) VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (job_id, "queued", 0, "Video uploaded; waiting for processing", str(destination), duration,
                    clip_duration, language, resolution, time.time()))
    threading.Thread(target=process_job, args=(job_id,), daemon=True).start()
    return {"id": job_id, "status": "queued", "duration": duration}


def public_job(row):
    return {"id": row["id"], "status": row["status"], "progress": row["progress"],
            "message": row["message"], "duration": row["duration"],
            "clips": json.loads(row["clips"]), "error": row["error"]}


@app.get("/jobs/{job_id}")
def get_job(job_id: str, authorization: Optional[str] = Header(None)):
    authorize(authorization)
    with connect() as db:
        row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Job not found")
    return public_job(row)


@app.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str, authorization: Optional[str] = Header(None)):
    authorize(authorization)
    with connect() as db:
        row = db.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Job not found")
    if row["status"] in ("completed", "failed", "cancelled"):
        raise HTTPException(409, "Job is already terminal")
    cancelled.add(job_id)
    return {"id": job_id, "status": "cancellation_requested"}


@app.get("/jobs/{job_id}/clips/{clip_id}")
def download_clip(job_id: str, clip_id: str, authorization: Optional[str] = Header(None)):
    authorize(authorization)
    candidate = OUTPUTS / f"{job_id}-{clip_id}.mp4"
    if not candidate.is_file():
        raise HTTPException(404, "Clip is not ready or does not exist")
    return FileResponse(candidate, media_type="video/mp4", filename=f"short-{clip_id}.mp4")
