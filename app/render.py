"""Voix off, sous-titres et montage vidéo."""

from __future__ import annotations

import asyncio
import io
import logging
import math
import re
import shutil
import subprocess
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import edge_tts

from .config import FFMPEG_BIN, FFPROBE_BIN, FONTS_DIR, FONT_URL
from .options import FORMATS, THEMES

LOGGER = logging.getLogger(__name__)
FPS = 30
TICKS_PER_SECOND = 10_000_000


class RenderError(Exception):
    """Erreur dont le message peut être montré à l'utilisateur."""


@dataclass
class SpeechWord:
    key: str
    start: float
    end: float


@dataclass
class Caption:
    tokens: list[str] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)
    start: float = 0.0
    end: float = 0.0


# ---------------------------------------------------------------------------
# Voix
# ---------------------------------------------------------------------------


async def _synthesize(text: str, voice: str, audio_path: Path) -> list[tuple[str, float, float]]:
    communicate = edge_tts.Communicate(text, voice, boundary="WordBoundary")
    boundaries: list[tuple[str, float, float]] = []

    try:
        with audio_path.open("wb") as audio_file:
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    audio_file.write(chunk["data"])
                elif chunk["type"] == "WordBoundary":
                    start = float(chunk["offset"]) / TICKS_PER_SECOND
                    duration = float(chunk["duration"]) / TICKS_PER_SECOND
                    boundaries.append((str(chunk["text"]), start, start + duration))
    except Exception as exc:  # réseau, service indisponible, etc.
        raise RenderError(
            "La création de la voix a échoué. Vérifie la connexion Internet, puis réessaie."
        ) from exc

    if not audio_path.is_file() or audio_path.stat().st_size == 0:
        raise RenderError("La voix n'a produit aucun son. Réessaie avec un texte un peu plus long.")

    return boundaries


def _probe_duration(audio_path: Path) -> float:
    command = [
        FFPROBE_BIN,
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=nw=1:nk=1",
        str(audio_path),
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=30)
    except FileNotFoundError as exc:
        raise RenderError(
            "ffprobe est introuvable. Installe ffmpeg complet ou règle FFPROBE_BIN dans .env."
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise RenderError("L'analyse de l'audio a pris trop de temps. Réessaie.") from exc

    if result.returncode != 0:
        LOGGER.error("ffprobe a échoué : %s", (result.stderr or "")[-1500:])
        raise RenderError("Le fichier audio n'a pas pu être analysé. Vérifie l'installation de ffprobe.")

    try:
        duration = float(result.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError) as exc:
        raise RenderError("La durée de l'audio n'a pas pu être lue.") from exc

    if not math.isfinite(duration) or duration <= 0.2:
        raise RenderError("L'audio obtenu est trop court. Ajoute un peu de texte.")

    return duration


# ---------------------------------------------------------------------------
# Sous-titres
# ---------------------------------------------------------------------------


def _normalize(token: str) -> str:
    """Clé de comparaison : minuscules, sans ponctuation ni espaces."""
    return re.sub(r"[\W_]+", "", token.lower(), flags=re.UNICODE)


_OPENERS = set("«“\"'([{")
_SENTENCE_END = re.compile(r"[.!?…][»”\"')\]]*$", re.UNICODE)


def _expand_boundaries(boundaries: list[tuple[str, float, float]]) -> list[SpeechWord]:
    """Transforme les événements edge-tts en mots horodatés.

    Un événement peut contenir plusieurs mots (par exemple « 3 formats »).
    On répartit alors sa durée au prorata de la longueur des mots.
    """
    words: list[SpeechWord] = []
    for text, start, end in boundaries:
        parts = [part for part in text.split() if _normalize(part)]
        if not parts:
            continue
        weights = [max(len(_normalize(part)), 1) for part in parts]
        total = sum(weights)
        duration = max(0.0, end - start)
        cursor = start
        for part, weight in zip(parts, weights):
            part_duration = duration * weight / total
            words.append(SpeechWord(_normalize(part), cursor, cursor + part_duration))
            cursor += part_duration
    return words


def _tokenize_paragraphs(text: str) -> list[list[str]]:
    """Découpe le texte en paragraphes puis en mots, sans perdre la ponctuation."""
    paragraphs: list[list[str]] = []
    for block in re.split(r"\n+", text):
        raw_tokens = re.findall(r"\S+", block)
        tokens: list[str] = []
        for token in raw_tokens:
            if not _normalize(token):
                if tokens and token[0] not in _OPENERS:
                    tokens[-1] = f"{tokens[-1]} {token}"
                elif tokens:
                    tokens.append(token)
            else:
                tokens.append(token)
        if tokens:
            paragraphs.append(tokens)
    return paragraphs


def _wrap(tokens: list[str], max_chars: int) -> list[str] | None:
    """Découpe des mots en lignes. Retourne None s'il faut plus de deux lignes."""
    lines: list[str] = []
    current = ""
    for token in tokens:
        candidate = f"{current} {token}".strip() if current else token
        if current and len(candidate) > max_chars:
            lines.append(current)
            current = token
        else:
            current = candidate
    if current:
        lines.append(current)
    if len(lines) > 2:
        return None
    return lines


def _make_caption(tokens: list[str], max_chars: int) -> Caption:
    lines = _wrap(tokens, max_chars)
    if lines is None:
        lines = [" ".join(tokens)]
    return Caption(tokens=list(tokens), lines=lines)


def _build_captions(paragraphs: list[list[str]], max_chars: int) -> list[Caption]:
    captions: list[Caption] = []

    for tokens in paragraphs:
        current: list[str] = []

        for token in tokens:
            candidate = current + [token]
            if current and _wrap(candidate, max_chars) is None:
                captions.append(_make_caption(current, max_chars))
                current = [token]
            else:
                current = candidate

            if _SENTENCE_END.search(token):
                captions.append(_make_caption(current, max_chars))
                current = []

        if current:
            captions.append(_make_caption(current, max_chars))

    return captions


def _align_words(
    source_tokens: list[str],
    speech_words: list[SpeechWord],
    duration: float,
) -> tuple[list[float], list[float]]:
    """Associe chaque mot du texte à une plage de temps."""
    count = len(source_tokens)
    starts: list[float | None] = [None] * count
    ends: list[float | None] = [None] * count
    weights = [max(len(_normalize(token)), 1) for token in source_tokens]

    cursor = 0
    matched = 0
    for index, token in enumerate(source_tokens):
        key = _normalize(token)
        if not key:
            continue
        found: int | None = None
        limit = min(len(speech_words), cursor + 16)
        for position in range(cursor, limit):
            if speech_words[position].key == key:
                found = position
                break
        if found is not None:
            starts[index] = speech_words[found].start
            ends[index] = speech_words[found].end
            cursor = found + 1
            matched += 1

    if matched == 0:
        # Aucun horodatage exploitable : on répartit sur la durée de l'audio.
        total = sum(weights) or 1
        span = max(duration - 0.1, 0.5)
        cursor_time = 0.0
        for index, weight in enumerate(weights):
            word_duration = span * weight / total
            starts[index] = cursor_time
            ends[index] = cursor_time + word_duration
            cursor_time += word_duration
        return [float(value) for value in starts], [float(value) for value in ends]

    index = 0
    while index < count:
        if starts[index] is not None:
            index += 1
            continue

        run_end = index
        while run_end < count and starts[run_end] is None:
            run_end += 1

        previous_end = (
            ends[index - 1]
            if index > 0 and ends[index - 1] is not None
            else 0.0
        )
        next_start = (
            starts[run_end]
            if run_end < count and starts[run_end] is not None
            else duration
        )
        previous_end = float(previous_end)
        next_start = float(next_start)

        if next_start <= previous_end:
            next_start = previous_end + 0.25 * (run_end - index)

        run_weights = weights[index:run_end]
        total = sum(run_weights) or 1
        span = max(next_start - previous_end, 0.05)
        cursor_time = previous_end
        for position in range(index, run_end):
            word_duration = span * run_weights[position - index] / total
            starts[position] = cursor_time
            ends[position] = cursor_time + word_duration
            cursor_time += word_duration

        index = run_end

    # On borne les temps et on les rend monotones.
    previous = 0.0
    for index in range(count):
        start = max(previous, min(float(starts[index]), duration))
        end = max(start, min(float(ends[index]), duration))
        starts[index] = start
        ends[index] = end
        previous = end

    return [float(value) for value in starts], [float(value) for value in ends]


def _assign_times(
    captions: list[Caption],
    starts: list[float],
    ends: list[float],
) -> None:
    position = 0
    for caption in captions:
        size = len(caption.tokens)
        caption.start = min(starts[position : position + size])
        caption.end = max(ends[position : position + size])
        position += size


def _smooth_times(captions: list[Caption], duration: float) -> None:
    """Évite les clignotements et les chevauchements entre deux sous-titres."""
    raw = [(caption.start, caption.end) for caption in captions]
    previous_end = 0.0

    for index, caption in enumerate(captions):
        raw_start, raw_end = raw[index]
        next_raw_start = raw[index + 1][0] if index + 1 < len(captions) else duration

        start = max(0.0, raw_start - 0.03)
        if index > 0:
            start = max(start, previous_end + 0.04)

        # Un petit blanc entre deux cartes évite un changement brutal d'une
        # image à l'autre lorsque les phrases s'enchaînent sans pause.
        limit = next_raw_start - 0.08 if index + 1 < len(captions) else duration - 0.05
        if limit <= start + 0.08:
            limit = start + 0.08

        end = max(raw_end + 0.2, start + 0.35)
        end = min(end, limit)
        if end <= start:
            end = start + 0.08

        caption.start = round(start, 3)
        caption.end = round(end, 3)
        previous_end = caption.end


def _srt_time(seconds: float) -> str:
    milliseconds = max(0, int(round(seconds * 1000)))
    hours, milliseconds = divmod(milliseconds, 3_600_000)
    minutes, milliseconds = divmod(milliseconds, 60_000)
    seconds_int, milliseconds = divmod(milliseconds, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds_int:02d},{milliseconds:03d}"


def _write_srt(captions: list[Caption], path: Path) -> None:
    blocks: list[str] = []
    for index, caption in enumerate(captions, start=1):
        blocks.append(
            f"{index}\n"
            f"{_srt_time(caption.start)} --> {_srt_time(caption.end)}\n"
            f"{chr(10).join(caption.lines)}\n"
        )
    path.write_text("\n".join(blocks), encoding="utf-8")


def _ass_time(seconds: float) -> str:
    centiseconds = max(0, int(round(seconds * 100)))
    hours, centiseconds = divmod(centiseconds, 360_000)
    minutes, centiseconds = divmod(centiseconds, 6000)
    seconds_int, centiseconds = divmod(centiseconds, 100)
    return f"{hours}:{minutes:02d}:{seconds_int:02d}.{centiseconds:02d}"


def _ass_escape(text: str) -> str:
    return text.replace("\\", "/").replace("{", "(").replace("}", ")")


def _write_ass(captions: list[Caption], path: Path, format_id: str) -> None:
    fmt = FORMATS[format_id]
    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {fmt['width']}\n"
        f"PlayResY: {fmt['height']}\n"
        "WrapStyle: 0\n"
        "ScaledBorderAndShadow: yes\n"
        "\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, "
        "ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding\n"
        f"Style: Default,DejaVu Sans,{fmt['font_size']},&H00FFFFFF,&H000000FF,"
        f"&H00141414,&H96000000,-1,0,0,0,100,100,0,0,1,{fmt['outline']},"
        f"{fmt['shadow']},2,{fmt['margin_lr']},{fmt['margin_lr']},{fmt['margin_v']},1\n"
        "\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )

    events: list[str] = []
    for caption in captions:
        text = r"\N".join(_ass_escape(line) for line in caption.lines)
        events.append(
            f"Dialogue: 0,{_ass_time(caption.start)},{_ass_time(caption.end)},"
            f"Default,,0,0,0,,{text}"
        )

    path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Montage
# ---------------------------------------------------------------------------


def _ensure_font() -> Path:
    """Télécharge la police DejaVu une seule fois si elle n'est pas présente."""
    target = FONTS_DIR / "DejaVuSans-Bold.ttf"
    if target.is_file() and target.stat().st_size > 10_000:
        return target

    try:
        FONTS_DIR.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(FONT_URL, timeout=60) as response:
            archive = response.read()
        with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
            member = next(
                name for name in bundle.namelist() if name.endswith("ttf/DejaVuSans-Bold.ttf")
            )
            font_bytes = bundle.read(member)
        if len(font_bytes) < 10_000:
            raise ValueError("Fichier de police trop petit")
        partial = target.with_suffix(".part")
        partial.write_bytes(font_bytes)
        partial.replace(target)
    except Exception as exc:
        LOGGER.warning("Téléchargement de la police impossible : %s", exc)
        raise RenderError(
            "La police des sous-titres n'a pas pu être téléchargée. "
            "Vérifie la connexion Internet, puis réessaie."
        ) from exc

    return target


def _render_video(job_dir: Path, format_id: str, theme_id: str, duration: float) -> Path:
    fmt = FORMATS[format_id]
    theme = THEMES[theme_id]
    colors = theme["colors"]
    width, height = fmt["width"], fmt["height"]

    font_source = _ensure_font()
    fonts_target = job_dir / "fonts"
    fonts_target.mkdir(exist_ok=True)
    shutil.copy2(font_source, fonts_target / "DejaVuSans-Bold.ttf")

    # Fond dégradé animé. Point d'extension IA : remplacer cette source par
    # l'image ou la vidéo produite par le fournisseur choisi (AI_VIDEO_PROVIDER
    # et AI_VIDEO_API_KEY dans app/config.py).
    gradient = (
        f"gradients=s={width}x{height}:r={FPS}:"
        f"c0={colors[0]}:c1={colors[1]}:c2={colors[2]}:"
        f"nb_colors={len(colors)}:speed=0.008:d={duration:.3f}"
    )

    command = [
        FFMPEG_BIN,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        gradient,
        "-i",
        "voice.mp3",
        "-filter_complex",
        "[0:v]subtitles=subtitles.ass:fontsdir=fonts[v]",
        "-map",
        "[v]",
        "-map",
        "1:a:0",
        "-t",
        f"{duration:.3f}",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "23",
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(FPS),
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-ar",
        "44100",
        "-ac",
        "2",
        "-movflags",
        "+faststart",
        "video.mp4",
    ]

    try:
        result = subprocess.run(
            command,
            cwd=str(job_dir),
            capture_output=True,
            text=True,
            timeout=600,
        )
    except FileNotFoundError as exc:
        raise RenderError(
            "ffmpeg est introuvable. Installe ffmpeg ou règle FFMPEG_BIN dans .env."
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise RenderError("Le montage a pris trop de temps. Essaie avec un texte plus court.") from exc

    if result.returncode != 0:
        LOGGER.error("ffmpeg a échoué : %s", (result.stderr or "")[-2500:])
        raise RenderError(
            "Le montage de la vidéo a échoué. Vérifie l'installation de ffmpeg, puis réessaie."
        )

    video_path = job_dir / "video.mp4"
    if not video_path.is_file() or video_path.stat().st_size == 0:
        raise RenderError("Le fichier vidéo n'a pas été créé. Réessaie.")

    return video_path


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------


def produce_video(
    text: str,
    voice: str,
    format_id: str,
    theme_id: str,
    job_dir: Path,
    on_stage: Callable[[str], None],
) -> float:
    """Crée la voix, les sous-titres et la vidéo. Retourne la durée en secondes."""
    job_dir.mkdir(parents=True, exist_ok=True)

    on_stage("voice")
    audio_path = job_dir / "voice.mp3"
    boundaries = asyncio.run(_synthesize(text, voice, audio_path))

    on_stage("subtitles")
    duration = _probe_duration(audio_path)
    speech_words = _expand_boundaries(boundaries)
    paragraphs = _tokenize_paragraphs(text)
    fmt = FORMATS[format_id]
    captions = _build_captions(paragraphs, fmt["line_chars"])

    source_tokens = [token for paragraph in paragraphs for token in paragraph]
    if not captions or not source_tokens:
        raise RenderError("Le texte ne contient pas assez de mots pour créer des sous-titres.")

    starts, ends = _align_words(source_tokens, speech_words, duration)
    _assign_times(captions, starts, ends)
    _smooth_times(captions, duration)

    _write_srt(captions, job_dir / "subtitles.srt")
    _write_ass(captions, job_dir / "subtitles.ass", format_id)

    on_stage("render")
    _render_video(job_dir, format_id, theme_id, duration)

    return duration
