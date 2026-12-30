"""Cut a clip and turn it into a 9:16 video with captions and even loudness."""

from __future__ import annotations

import logging
import shutil
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import captions, media
from .config import RenderSettings
from .errors import ClipAgentError
from .transcribe import Word

log = logging.getLogger("clipagent.render")

FACE_FRAMES = 16


@dataclass(frozen=True)
class RenderResult:
    path: Path
    thumbnail: Path
    srt: Path | None
    layout: str


def find_face(video: Path, start: float, duration: float, info: media.MediaInfo) -> float | None:
    """Horizontal centre (0 to 1) of a face that stays in place for most of the clip, else None."""
    try:
        import cv2

        detector = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        if detector.empty():
            return None
    except (ImportError, AttributeError):
        log.warning("OpenCV 4 is not available: smart cropping is off")
        return None
    height = 360
    width = max(2, round(info.width / info.height * height / 2) * 2)
    frames = media.sample_frames(video, start, duration, FACE_FRAMES, width, height)
    centers = []
    for frame in frames:
        faces = detector.detectMultiScale(frame, scaleFactor=1.1, minNeighbors=6, minSize=(36, 36))
        if len(faces):
            x, _, w, _ = max(faces, key=lambda f: f[2] * f[3])
            centers.append((x + w / 2) / width)
    if len(centers) < max(3, 0.6 * len(frames)):
        return None
    center = float(np.median(centers))
    # Several speakers or a moving person: a fixed crop would lose someone.
    if np.mean(np.abs(np.array(centers) - center) < 0.08) < 0.85:
        return None
    return center


def choose_layout(
    video: Path, start: float, duration: float, info: media.MediaInfo, settings: RenderSettings
) -> tuple[str, float]:
    """Return ("crop", horizontal centre) or ("blur", 0.5)."""
    target = settings.width / settings.height
    if info.width / info.height <= target * 1.1:
        return ("crop", 0.5) if info.width / info.height >= target * 0.9 else ("blur", 0.5)
    if settings.layout == "blur":
        return "blur", 0.5
    face = find_face(video, start, duration, info)
    if face is not None:
        return "crop", face
    return ("crop", 0.5) if settings.layout == "crop" else ("blur", 0.5)


def _video_filter(layout: str, center: float, settings: RenderSettings, burn: bool) -> str:
    w, h = settings.width, settings.height
    square = "scale=trunc(iw*sar/2)*2:trunc(ih/2)*2,setsar=1"
    tail = f"fps={settings.fps}" + (",ass=captions.ass" if burn else "") + ",format=yuv420p[v]"
    if layout == "crop":
        return (
            f"[0:v:0]{square},scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={w}:{h}:'min(max(iw*{center:.4f}-{w}/2,0),iw-{w})':(ih-{h})/2,setsar=1,{tail}"
        )
    # The background is blurred at a quarter of the size: it looks the same and is much faster.
    sw, sh = w // 8 * 2, h // 8 * 2
    return (
        f"[0:v:0]{square},split[a][b];"
        f"[a]scale={sw}:{sh}:force_original_aspect_ratio=increase,crop={sw}:{sh},boxblur=12:2,"
        f"eq=brightness=-0.12,scale={w}:{h},setsar=1[bg];"
        f"[b]scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos,setsar=1[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2,{tail}"
    )


def render_clip(
    source: Path,
    start: float,
    end: float,
    words: list[Word],
    target: Path,
    settings: RenderSettings,
    title: str = "",
) -> RenderResult:
    """Render to `target`. Files appear under their final names only when they are complete."""
    source, target = Path(source).resolve(), Path(target).resolve()
    info = media.probe(source)
    duration = min(end, info.duration) - start
    if duration < 1:
        raise ClipAgentError("The clip lies outside the video")
    layout, center = choose_layout(source, start, duration, info, settings)
    spoken = captions.clip_words(words, start, start + duration)
    if settings.urdu_script == "roman":
        spoken = captions.in_latin_letters(spoken)
    burn = bool((settings.captions and spoken) or (settings.hook_title and title))
    target.parent.mkdir(parents=True, exist_ok=True)
    # ffmpeg runs in this folder, so filter arguments never contain a user's path. Its name is fixed, so what a
    # killed attempt left behind is removed by the next one.
    work = target.parent / f".render-{target.stem}"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    try:
        script = captions.build_ass(spoken, settings, title, title_low=layout == "crop")
        (work / "captions.ass").write_text(script, encoding="utf-8")
        length = f"{duration:.3f}"
        fade = f"afade=t=in:d=0.05,afade=t=out:st={max(0, duration - 0.15):.3f}:d=0.15"
        args = ["-ss", f"{start:.3f}", "-t", length, "-i", str(source)]
        if info.has_audio:
            audio = f"[0:a:0]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000,{fade},apad[a_out]"
        else:  # both platforms handle a silent track better than a missing one
            args += ["-f", "lavfi", "-t", length, "-i", "anullsrc=r=48000:cl=stereo"]
            audio = "[1:a:0]anull[a_out]"
        media.ffmpeg(
            [
                *args,
                "-filter_complex",
                f"{_video_filter(layout, center, settings, burn)};{audio}",
                "-map",
                "[v]",
                "-map",
                "[a_out]",
                "-t",
                length,
                "-map_metadata",
                "-1",
                "-c:v",
                "libx264",
                "-preset",
                settings.preset,
                "-crf",
                str(settings.crf),
                "-profile:v",
                "high",
                "-maxrate",
                "12M",
                "-bufsize",
                "24M",
                "-g",
                str(settings.fps * 2),
                "-c:a",
                "aac",
                "-b:a",
                "160k",
                "-ac",
                "2",
                "-movflags",
                "+faststart",
                "-use_editlist",  # Meta's Reels specification: no edit lists
                "0",
                "out.mp4",
            ],
            cwd=work,
            timeout=max(600, duration * 60),
        )
        result = media.probe(work / "out.mp4")
        if (
            (result.width, result.height) != (settings.width, settings.height)
            or not result.has_audio
            or abs(result.duration - duration) > 1
        ):
            raise ClipAgentError(f"The rendered file is not as expected: {result}")
        media.ffmpeg(
            ["-ss", f"{min(1.5, duration / 2):.2f}", "-i", "out.mp4", "-frames:v", "1", "-q:v", "3", "thumb.jpg"],
            cwd=work,
            timeout=120,
        )
        srt = None
        if spoken:
            srt = target.with_suffix(".srt")
            (work / "out.srt").write_text(captions.build_srt(spoken), encoding="utf-8")
            shutil.move(work / "out.srt", srt)
        thumbnail = target.with_suffix(".jpg")
        shutil.move(work / "thumb.jpg", thumbnail)
        shutil.move(work / "out.mp4", target)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return RenderResult(target, thumbnail, srt, layout)
