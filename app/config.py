"""Configuration lue dans l'environnement et dans le fichier .env."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

SRC_DIR = BASE_DIR / "src"
INDEX_FILE = BASE_DIR / "index.html"
FONTS_DIR = BASE_DIR / "app" / "assets" / "fonts"
FONT_URL = (
    "https://github.com/dejavu-fonts/dejavu-fonts/releases/download/"
    "version_2_37/dejavu-fonts-ttf-2.37.zip"
)


def _env_path(name: str, default: str) -> Path:
    value = os.getenv(name, default).strip() or default
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = (BASE_DIR / path).resolve()
    return path


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _resolve_binary(env_name: str, executable: str, local_relative: str) -> str:
    """Trouve un binaire : variable d'environnement, binaire local, puis PATH."""
    configured = os.getenv(env_name, "").strip()
    if configured:
        path = Path(configured).expanduser()
        if not path.is_absolute() and (BASE_DIR / path).exists():
            return str((BASE_DIR / path).resolve())
        return configured

    local = BASE_DIR / local_relative
    if local.is_file() and os.access(local, os.X_OK):
        return str(local)

    found = shutil.which(executable)
    if found:
        return found

    return executable


DATA_DIR = _env_path("DATA_DIR", "data")
JOBS_DIR = DATA_DIR / "jobs"

FFMPEG_BIN = _resolve_binary("FFMPEG_BIN", "ffmpeg", ".tools/ffmpeg/ffmpeg")
FFPROBE_BIN = _resolve_binary("FFPROBE_BIN", "ffprobe", ".tools/ffmpeg/ffprobe")

MAX_TEXT_CHARS = max(50, _env_int("MAX_TEXT_CHARS", 2000))
JOB_RETENTION_HOURS = 24
MAX_PENDING_JOBS = 5

DEFAULT_VOICE = "fr-FR-DeniseNeural"
DEFAULT_FORMAT = "vertical"
DEFAULT_THEME = "aurore"

# Point d'extension pour un futur fond généré par IA.
# Aucun fournisseur n'est branché pour l'instant : ces variables ne déclenchent
# aucun appel tant qu'un adaptateur n'est pas ajouté dans app/render.py.
AI_VIDEO_PROVIDER = os.getenv("AI_VIDEO_PROVIDER", "").strip().lower()
AI_VIDEO_API_KEY = os.getenv("AI_VIDEO_API_KEY", "").strip()
