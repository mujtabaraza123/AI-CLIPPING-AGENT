import subprocess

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
