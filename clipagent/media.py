"""Thin, checked wrappers around ffmpeg and ffprobe."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .errors import ClipAgentError, PermanentError

AUDIO_RATE = 16_000


@dataclass(frozen=True)
class MediaInfo:
    duration: float
    width: int  # as displayed: rotation and pixel aspect ratio are already applied
    height: int
    has_audio: bool


def require_ffmpeg() -> None:
    missing = [tool for tool in ("ffmpeg", "ffprobe") if not shutil.which(tool)]
    if missing:
        raise PermanentError(f"{' and '.join(missing)} not found. Install FFmpeg (free): https://ffmpeg.org")


def run(cmd: Sequence[str], *, cwd: Path | None = None, timeout: float = 3600) -> subprocess.CompletedProcess:
    require_ffmpeg()
    try:
        result = subprocess.run(cmd, cwd=cwd, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as exc:
        raise ClipAgentError(f"{cmd[0]} took longer than {timeout:.0f}s") from exc
    if result.returncode:
        tail = result.stderr.decode(errors="replace").strip()[-1500:]
        raise ClipAgentError(f"{cmd[0]} failed ({result.returncode}): {tail}")
    return result


def ffmpeg(args: Sequence[str], **kwargs) -> subprocess.CompletedProcess:
    return run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *args], **kwargs)


CONTAINERS = "mov,mp4,matroska,webm,avi,mpegts,mpeg,flv,ogg,asf,wav"


def _ratio(value: str | None) -> float:
    try:
        num, den = (value or "1:1").split(":")
        return float(num) / float(den) or 1.0
    except (ValueError, ZeroDivisionError):
        return 1.0


def probe(path: Path) -> MediaInfo:
    try:
        out = run(
            # Only real video containers and local files. Playlists can make FFmpeg open other files or addresses.
            [
                "ffprobe",
                "-v",
                "error",
                "-format_whitelist",
                CONTAINERS,
                "-protocol_whitelist",
                "file",
                "-of",
                "json",
                "-show_format",
                "-show_streams",
                str(Path(path).resolve()),
            ],
            timeout=120,
        )
    except ClipAgentError as exc:
        if isinstance(exc, PermanentError):
            raise
        raise PermanentError(f"Not a readable media file: {Path(path).name}") from exc
    data = json.loads(out.stdout)
    streams = data.get("streams", [])
    video = next(
        (
            s
            for s in streams
            if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")
        ),
        None,
    )
    if video is None:
        raise PermanentError(f"{Path(path).name} has no video stream")
    try:
        duration = float(data["format"].get("duration") or video.get("duration") or 0)
    except ValueError:
        duration = 0
    if duration <= 0:
        raise PermanentError(f"{Path(path).name} has no usable duration")
    width = round(int(video["width"]) * _ratio(video.get("sample_aspect_ratio")))
    height = int(video["height"])
    rotation = next((d["rotation"] for d in video.get("side_data_list", []) if "rotation" in d), 0)
    if abs(int(rotation)) % 180 == 90:
        width, height = height, width
    return MediaInfo(duration, width, height, any(s.get("codec_type") == "audio" for s in streams))


def extract_audio(video: Path, target: Path) -> Path:
    """Decode to mono 16 kHz PCM: the input format of both speech recognisers."""
    part = target.with_suffix(".part.wav")
    ffmpeg(
        [
            "-i",
            str(Path(video).resolve()),
            "-vn",
            "-ac",
            "1",
            "-ar",
            str(AUDIO_RATE),
            "-c:a",
            "pcm_s16le",
            str(part.resolve()),
        ]
    )
    part.replace(target)
    return target


def loudness_curve(wav: Path, step: float = 0.1) -> np.ndarray:
    """RMS level in dBFS for every `step` seconds, read in blocks to keep memory flat."""
    import wave

    levels = []
    size = int(AUDIO_RATE * step)
    with wave.open(str(wav)) as handle:
        while raw := handle.readframes(size * 600):
            samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768
            samples = np.pad(samples, (0, -len(samples) % size)).reshape(-1, size)
            levels.append(np.sqrt((samples**2).mean(axis=1)))
    rms = np.concatenate(levels) if levels else np.zeros(1, dtype=np.float32)
    return 20 * np.log10(np.maximum(rms, 1e-4))


def sample_frames(
    video: Path, start: float, duration: float, count: int, width: int, height: int, pixel_format: str = "gray"
) -> np.ndarray:
    """`count` evenly spaced frames, scaled to width x height, as a uint8 array."""
    channels = {"gray": 1, "bgr24": 3}[pixel_format]
    out = ffmpeg(
        [
            "-ss",
            f"{start:.3f}",
            "-t",
            f"{duration:.3f}",
            "-i",
            str(Path(video).resolve()),
            "-an",
            "-vf",
            f"fps={count / duration:.6f},scale={width}:{height}",
            "-frames:v",
            str(count),
            "-f",
            "rawvideo",
            "-pix_fmt",
            pixel_format,
            "-",
        ],
        timeout=600,
    ).stdout
    size = width * height * channels
    frames = len(out) // size
    shape = (frames, height, width) if channels == 1 else (frames, height, width, channels)
    return np.frombuffer(out[: frames * size], dtype=np.uint8).reshape(shape)


def sha256(path: Path) -> str:
    with open(path, "rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()
