import shutil
import subprocess
from pathlib import Path

import pytest

from clipagent import rights
from clipagent.config import Settings
from clipagent.db import Database

CHANNEL = "UC" + "a" * 22


@pytest.fixture
def settings(tmp_path):
    s = Settings(home=tmp_path / "data")
    s.render.preset = "ultrafast"
    s.ensure_dirs()
    return s


@pytest.fixture
def db(settings):
    return Database(settings.db_path)


@pytest.fixture
def file_auth(db):
    return rights.add_authorization(db, "own_file", "Tester", "Synthetic test video")


@pytest.fixture
def channel_auth(db):
    return rights.add_authorization(db, "own_channel", "Me", "I own this channel", channel_id=CHANNEL, watch=True)


def make_video(path, seconds=20, size="640x360", audio=True, pattern="testsrc2", extra=()):
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"{pattern}=s={size}:r=25"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=f=300:d={seconds}", "-c:a", "aac"]
    subprocess.run(
        [
            *cmd,
            *extra,
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-t",
            str(seconds),
            str(path),
        ],
        check=True,
    )
    return path


@pytest.fixture(scope="session")
def video(tmp_path_factory):
    return make_video(tmp_path_factory.mktemp("media") / "sample.mp4")


def spoken(text: str, folder: Path) -> list[str]:
    """FFmpeg input options for a synthesized voice: FFmpeg's own, or the voice every Mac has."""
    (folder / "speech.txt").write_text(text)
    flite = ["-f", "lavfi", "-i", "flite=textfile=speech.txt:voice=slt"]
    if not subprocess.run(["ffmpeg", "-v", "error", *flite, "-t", "1", "-f", "null", "-"], cwd=folder, capture_output=True).returncode:
        return flite
    if shutil.which("say"):
        subprocess.run(["say", "-v", "Samantha", "-f", "speech.txt", "-o", "speech.aiff"], cwd=folder, check=True)
        return ["-i", "speech.aiff"]
    pytest.skip("no speech synthesizer on this computer")
