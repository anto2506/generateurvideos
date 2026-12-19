"""Serveur local du générateur de vidéos."""

from __future__ import annotations

import logging
import os
import re
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .config import (
    AI_VIDEO_API_KEY,
    AI_VIDEO_PROVIDER,
    DATA_DIR,
    DEFAULT_FORMAT,
    DEFAULT_THEME,
    DEFAULT_VOICE,
    FFMPEG_BIN,
    FFPROBE_BIN,
    INDEX_FILE,
    JOBS_DIR,
    JOB_RETENTION_HOURS,
    MAX_PENDING_JOBS,
    MAX_TEXT_CHARS,
    SRC_DIR,
)
from .options import FORMATS, THEME_IDS, THEMES, VOICE_IDS, VOICES
from .render import RenderError, produce_video

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s : %(message)s",
)
LOGGER = logging.getLogger("generateurvideos")

_jobs: dict[str, dict[str, Any]] = {}
_jobs_lock = threading.Lock()
_executor: ThreadPoolExecutor | None = None

PENDING_STATUSES = {"queued", "voice", "subtitles", "render"}
STAGE_MESSAGES = {
    "voice": "Création de la voix off…",
    "subtitles": "Préparation des sous-titres…",
    "render": "Montage de la vidéo…",
}


def _binary_ready(binary: str) -> bool:
    if os.sep in binary or (os.altsep and os.altsep in binary):
        path = Path(binary)
        return path.is_file() and os.access(path, os.X_OK)
    return shutil.which(binary) is not None


def _cleanup_old_jobs() -> None:
    if not JOBS_DIR.is_dir():
        return
    cutoff = time.time() - JOB_RETENTION_HOURS * 3600
    for entry in JOBS_DIR.iterdir():
        try:
            if entry.is_dir() and entry.stat().st_mtime < cutoff:
                shutil.rmtree(entry, ignore_errors=True)
        except OSError:
            continue


@asynccontextmanager
async def lifespan(_: FastAPI):
    global _executor

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    _cleanup_old_jobs()
    _executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="video")

    if not _binary_ready(FFMPEG_BIN) or not _binary_ready(FFPROBE_BIN):
        LOGGER.warning(
            "ffmpeg ou ffprobe est introuvable. Les rendus échoueront jusqu'à son installation "
            "ou jusqu'au réglage de FFMPEG_BIN / FFPROBE_BIN dans .env."
        )

    LOGGER.info("Serveur prêt. Ouvre http://localhost:8000 dans ton navigateur.")
    try:
        yield
    finally:
        _executor.shutdown(wait=False, cancel_futures=True)


app = FastAPI(
    title="Générateur de vidéos",
    description="Voix off et sous-titres incrustés, en local.",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
)
app.mount("/src", StaticFiles(directory=str(SRC_DIR)), name="src")


class JobRequest(BaseModel):
    text: str = ""
    voice: str = DEFAULT_VOICE
    format: str = DEFAULT_FORMAT
    theme: str = DEFAULT_THEME


def _clean_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _update_job(job_id: str, **changes: Any) -> None:
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job is not None:
            job.update(changes)


def _snapshot_job(job_id: str) -> dict[str, Any] | None:
    with _jobs_lock:
        job = _jobs.get(job_id)
        return dict(job) if job is not None else None


def _public_job(job: dict[str, Any]) -> dict[str, Any]:
    done = job["status"] == "done"
    return {
        "id": job["id"],
        "status": job["status"],
        "message": job["message"],
        "format": job["format"],
        "theme": job["theme"],
        "voice": job["voice"],
        "duration": job.get("duration"),
        "video_url": f"/api/jobs/{job['id']}/video" if done else None,
        "srt_url": f"/api/jobs/{job['id']}/subtitles" if done else None,
    }


def _run_job(job_id: str, text: str, voice: str, format_id: str, theme_id: str) -> None:
    job_dir = JOBS_DIR / job_id

    def on_stage(stage: str) -> None:
        _update_job(job_id, status=stage, message=STAGE_MESSAGES[stage])

    try:
        duration = produce_video(text, voice, format_id, theme_id, job_dir, on_stage)
    except RenderError as exc:
        LOGGER.warning("Travail %s en erreur : %s", job_id, exc, exc_info=True)
        _update_job(job_id, status="error", message=str(exc))
    except Exception:
        LOGGER.exception("Travail %s : erreur inattendue", job_id)
        _update_job(
            job_id,
            status="error",
            message="Une erreur inattendue est survenue. Réessaie avec un texte plus court.",
        )
    else:
        LOGGER.info("Travail %s terminé (%.1f s).", job_id, duration)
        _update_job(
            job_id,
            status="done",
            message="Ta vidéo est prête.",
            duration=round(duration, 2),
        )


def _css_gradient(colors: list[str]) -> str:
    stops = ", ".join(f"#{color[-6:].lower()}" for color in colors)
    return f"linear-gradient(135deg, {stops})"


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(
        INDEX_FILE,
        media_type="text/html; charset=utf-8",
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/api/health")
def health() -> dict[str, Any]:
    ffmpeg_ok = _binary_ready(FFMPEG_BIN)
    ffprobe_ok = _binary_ready(FFPROBE_BIN)
    return {
        "status": "ok" if ffmpeg_ok and ffprobe_ok else "degraded",
        "ffmpeg": ffmpeg_ok,
        "ffprobe": ffprobe_ok,
    }


@app.get("/api/options")
def options() -> dict[str, Any]:
    return {
        "max_text_chars": MAX_TEXT_CHARS,
        "voices": VOICES,
        "defaults": {
            "voice": DEFAULT_VOICE,
            "format": DEFAULT_FORMAT,
            "theme": DEFAULT_THEME,
        },
        "formats": [
            {
                "id": format_id,
                "label": fmt["label"],
                "hint": fmt["hint"],
            }
            for format_id, fmt in FORMATS.items()
        ],
        "themes": [
            {
                "id": theme_id,
                "label": theme["label"],
                "gradient": _css_gradient(theme["colors"]),
            }
            for theme_id, theme in THEMES.items()
        ],
        # Aucun fournisseur IA n'est branché pour l'instant. La clé est prévue
        # dans .env pour plus tard (voir README).
        "ai_background": {
            "configured": bool(AI_VIDEO_PROVIDER and AI_VIDEO_API_KEY),
            "ready": False,
        },
    }


@app.post("/api/jobs", status_code=202)
def create_job(payload: JobRequest) -> dict[str, Any]:
    global _executor

    text = _clean_text(payload.text)
    if not text:
        raise HTTPException(status_code=400, detail="Écris un texte avant de générer la vidéo.")
    if not re.search(r"\w", text, flags=re.UNICODE):
        raise HTTPException(status_code=400, detail="Le texte doit contenir au moins un mot.")
    if len(text) > MAX_TEXT_CHARS:
        limit = f"{MAX_TEXT_CHARS:,}".replace(",", " ")
        raise HTTPException(
            status_code=400,
            detail=f"Le texte est trop long ({len(text)} caractères). Limite : {limit} caractères.",
        )
    if payload.voice not in VOICE_IDS:
        raise HTTPException(status_code=400, detail="Cette voix n'est pas disponible.")
    if payload.format not in FORMATS:
        raise HTTPException(status_code=400, detail="Ce format de vidéo n'est pas disponible.")
    if payload.theme not in THEME_IDS:
        raise HTTPException(status_code=400, detail="Ce fond animé n'est pas disponible.")

    if _executor is None:
        raise HTTPException(status_code=503, detail="Le serveur démarre encore. Réessaie dans un instant.")

    job_id = uuid.uuid4().hex
    with _jobs_lock:
        pending = sum(1 for job in _jobs.values() if job["status"] in PENDING_STATUSES)
        if pending >= MAX_PENDING_JOBS:
            raise HTTPException(
                status_code=429,
                detail="Le serveur a déjà plusieurs vidéos en attente. Réessaie dans quelques minutes.",
            )
        job = {
            "id": job_id,
            "status": "queued",
            "message": "En attente de ton tour…",
            "format": payload.format,
            "theme": payload.theme,
            "voice": payload.voice,
            "duration": None,
            "created_at": time.time(),
        }
        _jobs[job_id] = job

    try:
        _executor.submit(_run_job, job_id, text, payload.voice, payload.format, payload.theme)
    except RuntimeError as exc:
        _update_job(job_id, status="error", message="Le serveur est en cours d'arrêt.")
        raise HTTPException(status_code=503, detail="Le serveur est en cours d'arrêt.") from exc

    LOGGER.info("Travail %s créé (%s, %s, %s).", job_id, payload.format, payload.theme, payload.voice)
    return _public_job(job)


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, Any]:
    job = _snapshot_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Ce travail est introuvable. Relance la génération.")
    return _public_job(job)


@app.get("/api/jobs/{job_id}/video")
def get_video(job_id: str, download: bool = Query(default=False)) -> FileResponse:
    job = _snapshot_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Cette vidéo est introuvable. Relance la génération.")
    if job["status"] != "done":
        raise HTTPException(status_code=409, detail="La vidéo n'est pas encore prête.")
    path = JOBS_DIR / job_id / "video.mp4"
    if not path.is_file():
        raise HTTPException(
            status_code=404,
            detail="Le fichier vidéo n'est plus disponible. Relance la génération.",
        )
    base_name = f"video-{job['format']}-{job_id[:8]}.mp4" if download else f"video-{job['format']}.mp4"
    return FileResponse(
        path,
        media_type="video/mp4",
        filename=base_name,
        content_disposition_type="attachment" if download else "inline",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/jobs/{job_id}/subtitles")
def get_subtitles(job_id: str) -> FileResponse:
    job = _snapshot_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Ce travail est introuvable. Relance la génération.")
    if job["status"] != "done":
        raise HTTPException(status_code=409, detail="Les sous-titres ne sont pas encore prêts.")
    path = JOBS_DIR / job_id / "subtitles.srt"
    if not path.is_file():
        raise HTTPException(
            status_code=404,
            detail="Le fichier de sous-titres n'est plus disponible. Relance la génération.",
        )
    return FileResponse(
        path,
        media_type="application/x-subrip; charset=utf-8",
        filename=f"sous-titres-{job_id[:8]}.srt",
        headers={"Cache-Control": "no-store"},
    )
