"""Everyday comfort: progress, quiet logs, connections, the mode switch, posting by hand."""

import importlib.util
import json
import logging
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import make_video
from streamlit.testing.v1 import AppTest

from clipagent import cli, dedupe, desktop, ingest, models, quiet
from clipagent.errors import DuplicateError, PermanentError
from clipagent.pipeline import Pipeline
from clipagent.publish import service, youtube
from clipagent.publish.base import ConnectionExpired

ROOT = Path(__file__).parent.parent
CLIENT = {"installed": {"client_id": "pretend-id", "client_secret": "pretend-secret-value"}}


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def home(settings, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CLIPAGENT_HOME", str(settings.home))
    return tmp_path


@pytest.fixture
def clip(db, settings, file_auth, video):
    ingest.add_file(db, settings, video, file_auth)
    Pipeline(db, settings).worker().drain()
    return db.one("SELECT id FROM clips")["id"]


def dashboard():
    app = AppTest.from_file(str(Path(cli.__file__).with_name("dashboard.py")), default_timeout=60).run()
    assert not app.exception, app.exception
    return app


def button(app, label):
    return next(b for b in app.button if b.label == label)


def press(app, label):
    app = button(app, label).click().run()
    assert not app.exception, app.exception
    return app


# ------------------------------------------------------------------------------------------- setup and quiet logs


@pytest.mark.parametrize(
    "line,expected",
    [
        ("  Downloading opencv_python_headless-4.12.0-cp37-abi3-win_amd64.whl (38.9 MB)", "opencv-python-headless (38.9 MB)"),
        ("  Downloading idna-3.10-py3-none-any.whl (70 kB)", None),
        ("Requirement already satisfied: numpy in c:\\x", None),
        ("  WARNING: The script dotenv.exe is installed in 'C:\\x' which is not on PATH.", None),
        ("DEPRECATION: Legacy editable install of clipagent ... setup.py develop", None),
        ("Installing collected packages: a, b, c", "installing 3 parts"),
        ("ERROR: Could not install packages due to an OSError: [Errno 28] No space left on device", "No space left"),
        ("WARNING: Retrying (Retry(total=4)) after connection broken by 'NewConnectionError'", "Retrying"),
        ("error: subprocess-exited-with-error", "subprocess-exited"),
        ("ModuleNotFoundError: No module named 'x'", "ModuleNotFoundError"),
    ],
)  # fmt: skip
def test_setup_shows_progress_and_every_real_problem(line, expected):
    text = load("install_parts").shorten(line)
    assert (text is None) if expected is None else (expected in text)


def test_setup_gives_a_sign_of_life_and_reports_failure(tmp_path, monkeypatch, capsys):
    parts = load("install_parts")
    monkeypatch.chdir(tmp_path)
    fake = tmp_path / "slow.py"
    fake.write_text("import sys, time; print('Collecting x'); time.sleep(2.5); print('ERROR: it broke'); sys.exit(3)")
    real = subprocess.Popen
    monkeypatch.setattr(parts.subprocess, "Popen", lambda cmd, **kw: real([sys.executable, "-u", str(fake)], **kw))
    assert parts.run(["install"], "testing", sign_of_life=0.5) == 3
    out = capsys.readouterr().out
    assert "still working" in out and "ERROR: it broke" in out and "Collecting x" in out
    assert "it broke" in (tmp_path / "setup-log.txt").read_text()


def test_model_download_shows_progress(monkeypatch):
    from faster_whisper import utils

    def download(name, local_files_only=False):
        if local_files_only:
            raise OSError("not here")
        bar = utils.disabled_tqdm(desc="Reconstructing", total=0, unit="B", unit_scale=True, name="x")
        bar.total += 200_000_000
        for _ in range(4):
            bar.update(25_000_000)
            time.sleep(0.05)

    before = utils.disabled_tqdm
    monkeypatch.setattr(utils, "download_model", download)
    monkeypatch.setattr(models, "SAY_EVERY", 0.04)
    said = []
    models.fetch("tiny", said.append)
    assert any("of 200 MB" in s for s in said) and "ready" in said[-1]
    assert utils.disabled_tqdm is before


def test_model_progress_in_words():
    assert models.describe(400e6, 1600e6, 120) == "400 of 1600 MB (25%), about 6 minutes left"
    assert "waiting for the internet" in models.describe(0, 0, 90)


def test_only_known_harmless_messages_are_hidden():
    quiet.harmless_messages()
    hub, loop = logging.getLogger("huggingface_hub.utils._http"), logging.getLogger("asyncio")

    def passes(logger, message, error=None):
        info = (type(error), error, None) if error else None
        return bool(logger.filter(logging.LogRecord(logger.name, logging.ERROR, "", 0, message, (), info)))

    lost = "Exception in callback _ProactorBasePipeTransport._call_connection_lost(None)"
    assert not passes(hub, "You are sending unauthenticated requests to the HF Hub. Please set a HF_TOKEN ...")
    assert passes(hub, "The HF_TOKEN you gave is invalid") and passes(hub, "Rate limit reached")
    assert not passes(loop, lost, ConnectionResetError(10054, "closed"))
    assert passes(loop, lost, OSError("disk")) and passes(loop, "Task exception", ConnectionResetError(10054, "x"))
    assert os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] == "1"


# ------------------------------------------------------------------------------------------- the YouTube connection


@pytest.mark.parametrize("name", ["youtube-client.json", "YouTube client.json", "youtube_client.json.json",
                                  "client_secret_12-ab.apps.googleusercontent.com.json", "youtube_client.json.txt"])  # fmt: skip
def test_wrong_file_name_is_found_and_fixed(settings, home, name, capsys, monkeypatch, db):
    (home / "secrets").mkdir()
    (home / "secrets" / name).write_text(json.dumps(CLIENT))
    app = dashboard()
    assert any(name.split(".")[0].split("_")[0] in w.value for w in app.warning)
    assert "pretend-secret-value" not in str(app) and cli.main(["connect", "youtube"]) == 2
    assert name in capsys.readouterr().err
    press(app, "Fix the file name")
    assert json.loads((home / "secrets" / "youtube_client.json").read_text()) == CLIENT
    assert not (home / "secrets" / name).exists()
    assert any(b.label == "Connect YouTube" for b in dashboard().button)


def test_file_in_the_program_folder_is_found_but_other_files_are_not(settings, home):
    publisher = youtube.YouTubePublisher(settings)
    (home / "secrets").mkdir()
    (home / "client_secret_1.json").write_text('{"something": "else"}')
    (home / "secrets" / "youtube_token.json").write_text('{"refresh_token": "x"}')
    assert publisher.misnamed_client() is None
    (home / "client_secret_2.json").write_text(json.dumps(CLIENT))
    assert publisher.misnamed_client().name == "client_secret_2.json"


def test_wrong_kind_of_client_is_explained(settings, home):
    publisher = youtube.YouTubePublisher(settings)
    publisher.client_path.parent.mkdir()
    for content, text in (({"web": CLIENT["installed"]}, "Desktop app"), ({"a": 1}, "not the client file")):
        publisher.client_path.write_text(json.dumps(content))
        with pytest.raises(PermanentError, match=text) as exc:
            publisher.connect()
        assert "pretend" not in str(exc.value)


def connected(home, expires=0):
    (home / "secrets").mkdir(exist_ok=True)
    (home / "secrets" / "youtube_client.json").write_text(json.dumps(CLIENT))
    token = {"token": "t", "refresh_token": "r", "client_id": "c", "client_secret": "s"}
    (home / "secrets" / "youtube_token.json").write_text(json.dumps(token))


def test_ended_connection_is_noticed_and_can_be_renewed(db, settings, home, monkeypatch):
    from google.auth.exceptions import RefreshError, TransportError
    from google.oauth2.credentials import Credentials

    connected(home)
    answers, asked = [None, TransportError("offline"), RefreshError("invalid_grant")], []

    def refresh(self, request):
        asked.append(1)
        if error := answers.pop(0):
            raise error

    monkeypatch.setattr(Credentials, "refresh", refresh)
    pipeline = Pipeline(db, settings)

    def state():
        return db.preference(service.YOUTUBE_STATE)["state"]

    def later(seconds):
        saved = db.preference(service.YOUTUBE_STATE)
        db.prefer(service.YOUTUBE_STATE, saved | {"at": saved["at"] - seconds})
        old = time.time() - 10 * 86400
        os.utime(home / "secrets" / "youtube_token.json", (old, old))

    pipeline.check_connection()
    pipeline.check_connection()
    assert state() == "ok" and len(asked) == 1  # not at every tick
    later(7 * 3600)
    pipeline.check_connection()
    assert state() == "unknown"  # offline is not the same as ended
    assert not any("has ended" in e.value for e in dashboard().error)
    later(1000)
    pipeline.check_connection()
    assert state() == "expired" and not answers
    later(86400)
    pipeline.check_connection()
    assert len(asked) == 3  # Google is not asked again until there is a new connection
    started = []
    monkeypatch.setattr(desktop, "connect_youtube", lambda: started.append(1))
    app = dashboard()
    assert any("YouTube connection has ended" in e.value for e in app.error)
    app = press(app, "Reconnect YouTube")
    assert started and any("Google's page" in i.value for i in app.info)


def test_result_of_connecting_is_remembered(db, settings, home, monkeypatch, capsys):
    def refuse(self):
        raise PermanentError("Google did not allow the connection (AccessDeniedError). Try again")

    monkeypatch.setattr(youtube.YouTubePublisher, "connect", refuse)
    assert cli.main(["connect", "youtube"]) == 2
    assert any("did not allow" in e.value for e in dashboard().error)
    monkeypatch.setattr(youtube.YouTubePublisher, "connect", lambda self: None)
    assert cli.main(["connect", "youtube"]) == 0
    assert db.preference(service.YOUTUBE_STATE)["state"] == "ok"


def test_post_that_meets_an_ended_connection_says_so(db, settings, home, clip, monkeypatch):
    connected(home)
    service.switch_mode(db, settings, "live", confirmed=True)
    service.approve(db, settings, clip, "youtube")

    class Ended(youtube.YouTubePublisher):
        def publish(self, *a):
            raise ConnectionExpired("YouTube no longer accepts the saved connection.")

    with pytest.raises(ConnectionExpired):
        service.publish_job(db, settings, 1, Ended(settings))
    assert any("connection has ended" in e.value for e in dashboard().error)


# ------------------------------------------------------------------------------------------- privacy and mode


def test_privacy_starts_private_and_public_needs_a_tick(db, settings, home, clip):
    (home / "config.toml").write_text("[publishing]\nyoutube_privacy = 'public'")  # even then
    app = dashboard()
    choice = next(r for r in app.radio if "Who can see it" in r.label)
    assert choice.value == "private" and not button(app, "Approve (dry run)").disabled
    app = choice.set_value("unlisted").run()
    assert not button(app, "Approve (dry run)").disabled
    app = next(r for r in app.radio if "Who can see it" in r.label).set_value("public").run()
    assert button(app, "Approve (dry run)").disabled
    app = next(c for c in app.checkbox if "everyone" in c.label).check().run()
    press(app, "Approve (dry run)")
    assert db.one("SELECT privacy FROM publications")["privacy"] == "public"


def test_mode_switch(db, settings, home, clip, monkeypatch):
    config = home / "config.toml"
    config.write_text("[publishing]\nmode = 'dry_run'\n# mine")
    monkeypatch.setattr(youtube.YouTubePublisher, "missing", lambda self: None)
    service.approve(db, settings, clip, "youtube")  # a rehearsal
    app = dashboard()
    assert button(app, "Switch to LIVE now").disabled
    app = next(c for c in app.checkbox if "post for real" in c.label).check().run()
    app = press(app, "Switch to LIVE now")
    assert any("LIVE MODE" in e.value for e in app.error)
    Pipeline(db, settings).worker().drain()
    assert db.one("SELECT mode, status FROM publications")["status"] == "dry_run_ok"  # it stayed a rehearsal
    assert config.read_text().endswith("# mine")
    app = press(app, "Switch to DRY RUN")
    assert any("DRY RUN" in w.value for w in app.warning)
    with pytest.raises(PermanentError, match="confirmed"):
        service.switch_mode(db, settings, "live")


def test_config_file_keeps_the_last_word_on_modes(db, settings):
    service.switch_mode(db, settings, "live", confirmed=True)
    assert service.current_mode(db, settings) == "live"
    settings.publishing.mode = "off"
    assert service.current_mode(db, settings) == "off"
    with pytest.raises(PermanentError, match="switched off"):
        service.switch_mode(db, settings, "live", confirmed=True)
    settings.publishing.mode = "live"  # edited later: the old choice in the dashboard no longer counts
    service.switch_mode(db, settings, "dry_run")
    settings.publishing.mode = "dry_run"
    assert service.current_mode(db, settings) == "dry_run"


def test_live_on_the_command_line_needs_a_typed_yes(db, home, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", open(os.devnull))
    assert cli.main(["mode", "live"]) == 1 and cli.main(["mode"]) == 0
    assert "Mode: dry_run" in capsys.readouterr().out


# ------------------------------------------------------------------------------------------- Instagram by hand


def test_posting_by_hand(db, settings, home, clip, monkeypatch, video, tmp_path):
    opened = []
    monkeypatch.setattr(desktop, "show_in_folder", opened.append)
    app = dashboard()
    assert not any("not connected" in c.value and "Instagram" in c.value for c in app.caption)
    assert not any(e.value for e in app.error)
    app = press(app, "Open clip folder")
    assert opened and opened[0].exists()
    assert any("#reels" in c.value for c in app.code)
    next(t for t in app.text_input if "Link to the post" in t.label).set_value(
        "https://www.instagram.com/reel/AbC123/?igsh=tracking"
    )
    app = press(app, "Save")
    post = db.one("SELECT * FROM publications")
    assert (post["platform"], post["status"], post["by_hand"]) == ("instagram", "published", 1)
    assert post["remote_url"] == "https://www.instagram.com/reel/AbC123" and time.time() - post["published_at"] < 60
    with pytest.raises(DuplicateError):  # never a second time, not by the program and not by hand
        service.approve(db, settings, clip, "instagram")
    with pytest.raises(DuplicateError):
        service.posted_by_hand(db, clip, "instagram", time.time())
    with pytest.raises(PermanentError):
        service.reject(db, clip)
    # The same moment from another copy of the video is recognised as a repeat of the posted clip.
    twin = make_video(tmp_path / "twin.mp4", size="320x180")
    row = db.one("SELECT * FROM clips WHERE id=?", clip)
    copy = {"source_id": 99, "start": row["start"], "end": row["end"], "text": row["text"]}
    copy["frame_hashes"] = dedupe.frame_hashes(twin, row["start"], row["end"] - row["start"])
    assert dedupe.find_duplicate(copy, db.all("SELECT * FROM clips")) == clip
    press(dashboard(), "Undo: it was not posted")
    assert not db.all("SELECT * FROM publications")


def test_by_hand_records_are_checked(db, settings, home, clip, capsys):
    for url in ("https://evil.example/reel/x", "https://www.instagram.com/", "javascript:alert(1)"):
        with pytest.raises(PermanentError, match="not a link"):
            service.posted_by_hand(db, clip, "instagram", time.time(), url)
    with pytest.raises(PermanentError, match="future"):
        service.posted_by_hand(db, clip, "instagram", time.time() + 86400)
    service.approve(db, settings, clip, "instagram")  # a rehearsal that waits is replaced
    assert cli.main(["posted", str(clip), "instagram", "--date", "2026-12-01"]) == 0
    row = db.one("SELECT * FROM publications")
    assert row["by_hand"] == 1 and row["status"] == "published"
    assert db.one("SELECT status FROM jobs WHERE kind='publish'")["status"] == "cancelled"
    db.run("UPDATE publications SET by_hand=0")
    with pytest.raises(PermanentError):  # an upload of this program cannot be erased from the record
        service.undo_by_hand(db, row["id"])


def test_folder_command_on_each_system(monkeypatch):
    path = Path("/x y/clip.mp4")
    for system, part in (("win32", "/select,"), ("darwin", "-R"), ("linux", "xdg-open")):
        monkeypatch.setattr(desktop.sys, "platform", system)
        assert part in desktop.folder_command(path)


def test_count_data_only_reads(tmp_path):
    dump = (Path(__file__).parent / "samples" / "database_v2.sql").read_text(encoding="utf-8")
    con = sqlite3.connect(tmp_path / "a b.db")
    con.executescript(dump)
    con.close()
    before = (tmp_path / "a b.db").read_bytes()
    out = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "count_data.py"), str(tmp_path / "a b.db")], capture_output=True, text=True
    )
    assert out.stdout.strip() == "3 videos, 1 clips, 2 posts, 2 permissions"
    assert (tmp_path / "a b.db").read_bytes() == before
