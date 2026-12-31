"""`clipagent doctor`: checks everything and explains problems in simple words."""

from __future__ import annotations

import importlib
import platform
import shutil
import tempfile
from pathlib import Path

from . import media
from .config import Settings
from .db import Database
from .errors import ClipAgentError
from .jobs import OPEN_FAILURES
from .models import fetch, is_present
from .publish import service

SETUP = "Run the setup script again."
WANTED_GB = 10


def _caption_test() -> None:
    """Make a one-second video with a caption: the surest proof that rendering works."""
    with tempfile.TemporaryDirectory() as folder:
        from .captions import build_ass
        from .config import RenderSettings
        from .transcribe import Word

        look = RenderSettings(width=180, height=320)
        Path(folder, "t.ass").write_text(build_ass([Word(0, 0.9, "Test")], look), encoding="utf-8")
        media.run(
            ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=180x320:d=1", "-f", "lavfi", "-i",
             "sine=d=1", "-vf", "ass=t.ass", "-af", "loudnorm", "-c:v", "libx264", "-c:a", "aac", "t.mp4"],
            cwd=folder,
            timeout=120,
        )  # fmt: skip


def cmd_doctor(args, db: Database, settings: Settings) -> int:
    problems = 0

    def good(text: str) -> None:
        print(f"[OK]      {text}")

    def note(text: str, advice: str) -> None:
        print(f"[NOTE]    {text}\n          {advice}")

    def problem(text: str, advice: str) -> None:
        nonlocal problems
        problems += 1
        print(f"[PROBLEM] {text}\n          What to do: {advice}")

    print(f"Clip agent check ({platform.system()} {platform.release()})\n")

    version = platform.python_version()
    if platform.machine().lower() in ("x86", "i386", "i686"):
        problem("This is 32-bit Python, which cannot run speech recognition.", "Install 64-bit Python 3.13.")
    else:
        good(f"Python {version}")

    try:
        media.require_ffmpeg()
        _caption_test()
        good("FFmpeg can make videos with captions")
    except (ClipAgentError, OSError) as exc:
        if shutil.which("ffmpeg") and shutil.which("ffprobe"):
            problem(f"FFmpeg is installed but cannot make a video with captions. ({str(exc)[-200:]})", SETUP)
        else:
            problem("FFmpeg, the video tool, is not installed.", SETUP)

    for module, name in (
        ("yt_dlp", "The YouTube downloader"),
        ("faster_whisper", "Speech recognition"),
        ("cv2", "Face detection"),
        ("streamlit", "The dashboard"),
        ("google_auth_oauthlib", "The YouTube connection tool"),
    ):
        try:
            importlib.import_module(module)
            good(f"{name} is installed")
        except Exception as exc:  # a broken binary package can raise anything
            problem(f"{name} does not work. ({type(exc).__name__}: {exc})", SETUP)

    model, urdu = settings.transcribe.whisper_model, settings.transcribe.urdu_model
    if is_present(model):
        good("The speech model is downloaded")
    else:
        note(
            "The speech model is not downloaded yet.",
            "This happens by itself with the first video, or run: clipagent models",
        )
    if urdu and urdu != model:
        if is_present(urdu):
            good("The Urdu speech model is downloaded")
        else:
            note(
                "The Urdu speech model (1.6 GB) is not downloaded yet.",
                "Needed only for Urdu videos. To get it now, run: clipagent models --urdu",
            )

    try:
        with tempfile.NamedTemporaryFile(dir=settings.home):
            pass
        good(f"Your videos and clips are kept in {settings.home}")
    except OSError:
        problem(
            f"The folder {settings.home} cannot be written to.",
            "Move the program to a folder that belongs to you, such as Documents.",
        )
    free = shutil.disk_usage(settings.home).free / 1e9
    if free < 2:
        problem(f"Only {free:.1f} GB of disk space is left.", "Delete files you no longer need.")
    elif free < WANTED_GB:
        note(
            f"{free:.0f} GB of disk space is left.",
            f"That is enough for short videos. {WANTED_GB} GB or more is better for long ones.",
        )
    else:
        good(f"{free:.0f} GB of disk space is free")

    if shutil.which("deno"):
        good("Deno is installed")
    else:
        note("Deno is not installed.", "Only some YouTube videos need it. It is free: https://deno.com")

    youtube = service.make_publisher("youtube", settings)
    state = (db.preference(service.YOUTUBE_STATE) or {}).get("state")
    if youtube.missing():
        note("YouTube is not connected.", "Needed only for real posting. See docs/PUBLISHING.md")
    elif state == "expired":
        note("The YouTube connection has ended.", "Press 'Reconnect YouTube' in the dashboard.")
    else:
        good("YouTube is connected")
    if service.make_publisher("instagram", settings).missing():
        good("Instagram: you post by hand. The dashboard helps with the folder, the caption and the record")
    else:
        good("Instagram is connected for automatic posting")

    mode = service.current_mode(db, settings)
    print("\n" + {
        "dry_run": "Mode: DRY RUN. Nothing is ever posted.",
        "off": "Mode: publishing is off.",
        "live": "Mode: LIVE. Clips you approve are really posted.",
    }[mode])  # fmt: skip
    failed = db.one(f"SELECT COUNT(*) AS n FROM jobs WHERE {OPEN_FAILURES}")["n"]
    if failed:
        print(f"{failed} jobs failed. Open the dashboard, page 'Jobs and logs', to see why.")
    print(
        "\nEverything needed is working." if not problems else f"\n{problems} problem(s) found. See PROBLEM above."
    )
    return 1 if problems else 0


def cmd_models(args, db: Database, settings: Settings) -> int:
    names = [settings.transcribe.whisper_model]
    if args.urdu and settings.transcribe.urdu_model:
        names.append(settings.transcribe.urdu_model)
    for name in names:
        try:
            fetch(name, lambda text: print(f"  {text}", flush=True))
        except Exception as exc:  # the hub client raises many unrelated types
            print(f"The download failed: {type(exc).__name__}: {str(exc)[:300]}")
            print("Check your internet connection. The agent tries again by itself with the first video.")
            return 1
    print("The speech models are ready.")
    return 0
