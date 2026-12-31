"""The whole path on real media: synthesized speech in, captioned vertical clips out."""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import CHANNEL, make_video, spoken
from streamlit.testing.v1 import AppTest

from clipagent import cleanup, cli, ingest, media, rights, transcribe
from clipagent.db import Database
from clipagent.errors import PermanentError
from clipagent.jobs import enqueue
from clipagent.pipeline import Pipeline
from clipagent.publish import service

SPEECH = (
    "Nobody tells you the truth about success. You will fail many times before you win. "
    "I was afraid and I lost everything. But never stop believing in your dream, because it can change your life. "
    "What if a computer could write the code for you. Imagine a robot that can learn. "
    "It is changing everything about software and data and the internet today."
)


@pytest.fixture(scope="session")
def talk(tmp_path_factory):
    folder = tmp_path_factory.mktemp("talk")
    out = folder / "talk.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=25", *spoken(SPEECH, folder),
         "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(out)],
        cwd=folder, check=True)
    return out


@pytest.fixture
def pipeline(db, settings, monkeypatch):
    settings.render.width, settings.render.height = 270, 480  # test_render.py covers the full size
    settings.highlights.clips_per_source = 2
    def offline(name):
        raise OSError("offline")

    monkeypatch.setattr(transcribe, "_load_whisper", offline)
    settings.transcribe.language = "en"
    settings.highlights.min_seconds, settings.highlights.max_seconds = 8, 16
    settings.highlights.min_score = 0.1
    return Pipeline(db, settings)


def test_speech_to_clips(db, settings, pipeline, file_auth, talk):
    ingest.add_file(db, settings, talk, file_auth, "Test talk")
    pipeline.worker().drain()
    assert db.one("SELECT * FROM sources")["status"] == "ready"
    assert db.one("SELECT * FROM transcripts")["backend"] == "pocketsphinx"
    clips = db.all("SELECT * FROM clips WHERE status='rendered'")
    assert clips
    for clip in clips:
        info = media.probe(Path(clip["path"]))
        assert (info.width, info.height) == (270, 480)
        assert Path(clip["srt"]).read_text().count("-->") >= 3 and Path(clip["thumbnail"]).exists()
    assert not list(settings.work_dir.glob("audio_*"))

    # Running every stage again changes nothing.
    before = [tuple(r) for r in db.all("SELECT * FROM clips")]
    pipeline.transcribe(1)
    pipeline.worker().drain()
    assert [tuple(r) for r in db.all("SELECT * FROM clips")] == before

    # The same talk in another file is recognised by its words.
    copy = settings.home / "reupload.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(talk), "-vf", "hflip,scale=480:270", "-c:v", "libx264", "-preset", "ultrafast", str(copy)], check=True)
    ingest.add_file(db, settings, copy, file_auth)
    pipeline.worker().drain()
    again = db.all("SELECT * FROM clips WHERE source_id=2")
    assert again and all(c["status"] == "duplicate" for c in again)

    service.approve(db, settings, clips[0]["id"], "youtube")
    pipeline.worker().drain()
    assert db.one("SELECT * FROM publications")["status"] == "dry_run_ok"


def test_subtitle_file_and_silent_video(db, settings, pipeline, file_auth, tmp_path):
    subtitled = make_video(tmp_path / "a.mp4", seconds=24)
    lines = SPEECH.replace(". ", ".|").split("|")
    subtitled.with_suffix(".srt").write_text("\n\n".join(
        f"{i}\n00:00:{i * 3:02},000 --> 00:00:{i * 3 + 3:02},000\n{t}" for i, t in enumerate(lines)))
    silent = make_video(tmp_path / "b.mp4", seconds=15, audio=False, pattern="mandelbrot")
    ingest.add_file(db, settings, subtitled, file_auth)
    ingest.add_file(db, settings, silent, file_auth)
    pipeline.worker().drain()
    assert [r["backend"] for r in db.all("SELECT * FROM transcripts ORDER BY source_id")] == ["subtitles", "none"]
    assert {r["source_id"] for r in db.all("SELECT * FROM clips WHERE status='rendered'")} == {1, 2}


def test_failures_reach_the_source_and_clip(db, settings, pipeline, file_auth, video):
    source = ingest.add_file(db, settings, video, file_auth)
    rights.revoke(db, file_auth)
    pipeline.worker().drain()
    row = db.one("SELECT * FROM sources WHERE id=?", source)
    assert row["status"] == "failed" and "revoked" in row["error"]


def test_revoking_stops_rendering(db, settings, pipeline, file_auth, video):
    ingest.add_file(db, settings, video, file_auth)
    worker = pipeline.worker()
    [worker.run_one() for _ in range(3)]
    assert db.one("SELECT * FROM clips")["status"] == "proposed"
    rights.revoke(db, file_auth)
    worker.drain()
    clip = db.one("SELECT * FROM clips")
    assert clip["status"] == "failed" and clip["path"] is None


def test_discovery_is_scheduled_once_per_period(db, pipeline, channel_auth):
    pipeline.schedule_discovery()
    pipeline.schedule_discovery()
    assert len(db.all("SELECT * FROM jobs WHERE kind='discover'")) == 1
    db.run("UPDATE jobs SET status='done', updated_at=0")
    pipeline.schedule_discovery()
    assert len(db.all("SELECT * FROM jobs WHERE kind='discover'")) == 2


@pytest.fixture
def home(settings, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CLIPAGENT_HOME", str(settings.home))
    return tmp_path


def test_command_line(db, home, settings, tmp_path, capsys, monkeypatch):
    video = make_video(tmp_path / "silent.mp4", audio=False)
    assert cli.main(["authorize", "own_file", "--holder", "Me", "--evidence", "I filmed it myself"]) == 0
    assert cli.main(["add", str(video), "--auth", "1"]) == 0
    assert cli.main(["worker", "--once"]) == 0
    assert cli.main(["clips"]) == 0 and cli.main(["status"]) == 0 and cli.main(["authorizations"]) == 0
    assert "rendered" in capsys.readouterr().out
    assert cli.main(["approve", "1", "youtube"]) == 0
    assert cli.main(["worker", "--once"]) == 0
    assert db.one("SELECT * FROM publications")["status"] == "dry_run_ok"
    assert cli.main(["add", str(video), "--auth", "1"]) == 2
    assert cli.main(["add", "https://example.com", "--auth", "1"]) == 2
    assert "neither a file nor a YouTube" in capsys.readouterr().err
    (home / "config.toml").write_text("[publishing]\nmode = 'live'")
    monkeypatch.setattr("sys.stdin", open(os.devnull))
    assert cli.main(["approve", "1", "youtube"]) == 1  # live mode needs a typed yes
    assert db.one("SELECT * FROM publications")["mode"] == "dry_run"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no signals: closing the window ends the program")
def test_second_signal_stops_a_stuck_worker(db, home, file_auth, settings, video):
    ingest.add_file(db, settings, video, file_auth)
    code = ("import time; from clipagent import cli, ingest\n"
            "def stuck(*a): print('stuck', flush=True); time.sleep(60)\n"
            "ingest.ingest_source = stuck; cli.main(['worker'])")
    worker = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        assert worker.stdout.readline() == b"stuck\n"
        worker.terminate()
        time.sleep(0.5)
        assert worker.poll() is None  # the current job may still finish
        worker.terminate()
        assert worker.wait(5) == -signal.SIGTERM
    finally:
        worker.kill()
        worker.stdout.close()
    assert db.one("SELECT * FROM jobs")["status"] == "running"  # taken over once its lease ends


def dashboard():
    app = AppTest.from_file(str(Path(cli.__file__).with_name("dashboard.py")), default_timeout=60).run()
    assert not app.exception, app.exception
    return app


def press(app, label):
    app = next(b for b in app.button if b.label == label).click().run()
    assert not app.exception, app.exception
    return app


def test_dashboard_empty(db, home):
    app = dashboard()
    assert any("stopped" in w.value for w in app.warning)


def test_dashboard_review_flow(db, home, settings, pipeline, file_auth, video):
    ingest.add_file(db, settings, video, file_auth)
    pipeline.worker().drain()
    app = dashboard()
    next(t for t in app.text_input if t.label == "Title" and t.value).set_value("Better title")
    app = press(app, "Save changes")
    assert db.one("SELECT * FROM clips")["title"] == "Better title"
    app = press(app, "Approve (dry run)")
    assert db.one("SELECT * FROM publications")["mode"] == "dry_run"
    app = press(app, "Cancel")
    assert db.one("SELECT * FROM publications")["status"] == "cancelled"
    app = press(app, "Reject")
    assert db.one("SELECT * FROM clips")["status"] == "rejected"
    press(app, "Revoke")
    with pytest.raises(PermanentError):
        rights.check_source(db, 1)


def test_dashboard_edits_captions(db, home, settings, pipeline, file_auth, talk):
    ingest.add_file(db, settings, talk, file_auth)
    pipeline.worker().drain()
    app = dashboard()
    box = next(t for t in app.text_area if t.label == "Captions in the video")
    clip = db.one("SELECT * FROM clips WHERE status='rendered' ORDER BY id DESC")
    before, video = Path(clip["srt"]).read_text(), Path(clip["path"]).read_bytes()
    first = box.value.split()[0]
    new = "Z" * len(first)  # as long as the old word, so the lines break at the same places
    box.set_value(box.value.replace(first, new, 1))
    app = press(app, "Save changes")
    assert any("made again" in m.value for m in app.success)
    row = db.one("SELECT * FROM clips WHERE id=?", clip["id"])
    assert row["status"] == "proposed" and row["path"]
    with pytest.raises(PermanentError):  # not while the video still shows the old words
        service.approve(db, settings, clip["id"], "youtube")
    pipeline.worker().drain()
    after = Path(clip["srt"]).read_text()
    assert new in after and after.replace(new, first, 1) == before  # same timing, one new word
    assert Path(clip["path"]).read_bytes() != video
    service.approve(db, settings, clip["id"], "youtube")
    with pytest.raises(PermanentError, match="approved"):
        service.edit_captions(db, settings, clip["id"], "other words")
    assert not next(t for t in dashboard().text_area if t.label == "Captions in the video").value.startswith(first)


def test_edit_during_rendering_is_not_lost(db, settings, pipeline, file_auth, talk, monkeypatch):
    ingest.add_file(db, settings, talk, file_auth)
    pipeline.worker().drain()
    clip = db.one("SELECT * FROM clips WHERE status='rendered'")
    titles, real = [], sys.modules["clipagent.pipeline"].render_clip

    def slow(*args):
        titles.append(args[6])
        if len(titles) == 1:  # the person saves again while the first render runs
            service.edit_clip(db, clip["id"], "Third title", "", "", title_in_video=True)
        return real(*args)

    monkeypatch.setattr("clipagent.pipeline.render_clip", slow)
    assert service.edit_clip(db, clip["id"], "Second title", "", "", title_in_video=True)
    assert not service.edit_clip(db, clip["id"], "Second title", "new text", "", title_in_video=True)
    pipeline.worker().drain()
    assert titles[:2] == ["Second title", "Third title"]
    assert db.one("SELECT status FROM clips WHERE id=?", clip["id"])["status"] == "rendered"


@pytest.mark.parametrize("mode,widget,text", [("dry_run", "warning", "DRY RUN"), ("live", "error", "LIVE MODE"), ("off", "info", "OFF")])
def test_mode_is_always_visible(db, home, mode, widget, text):
    (home / "config.toml").write_text(f"[publishing]\nmode = '{mode}'")
    assert any(text in w.value for w in getattr(dashboard(), widget))


def test_dashboard_explains_problems(db, home, settings, file_auth, video):
    ingest.add_file(db, settings, video, file_auth)
    db.run("UPDATE sources SET status='failed', error='ERROR: [youtube] Sign in to confirm you\u2019re not a bot'")
    app = dashboard()
    assert any("YouTube refused the download" in e.value and "What to do" in e.value for e in app.error)
    assert any("Sign in to confirm" in c.value for c in app.code)


def test_titles_cannot_load_pictures(db, home, settings, pipeline, file_auth, video):
    ingest.add_file(db, settings, video, file_auth, "![x](http://evil.example/p.png)")
    pipeline.worker().drain()
    shown = [m.value for m in [*dashboard().caption, *dashboard().markdown] if "evil" in m.value]
    assert shown and not any("![x](" in m for m in shown)


def test_dashboard_live_needs_confirmation(db, home, settings, pipeline, file_auth, video, monkeypatch):
    ingest.add_file(db, settings, video, file_auth)
    pipeline.worker().drain()
    (home / "config.toml").write_text("[publishing]\nmode = 'live'")
    monkeypatch.setattr("clipagent.publish.youtube.YouTubePublisher.missing", lambda self: None)
    app = dashboard()
    assert next(b for b in app.button if b.label == "Approve").disabled
    next(c for c in app.checkbox if "really post" in c.label).check().run()
    press(app, "Approve")
    assert db.one("SELECT * FROM publications")["mode"] == "live"


def test_dashboard_adds_authorization_and_video(db, home, monkeypatch):
    found = ingest.Link(CHANNEL, "Aap ka Channel", "abcdefghijk", "My talk")
    monkeypatch.setattr(ingest, "look_up", lambda text: found if "abcdefghijk" in text else 1 / 0)
    app = dashboard()
    app.selectbox[0].set_value("own_channel").run()
    assert not any(b.label == "Save authorization" for b in app.button)  # first the link, then the statement
    next(t for t in app.text_input if "Link to the channel" in t.label).set_value("https://youtu.be/abcdefghijk").run()
    app = press(app, "Find the channel")
    assert any("Aap ka Channel" in m.value for m in app.markdown)
    next(t for t in app.text_input if t.label == "Rights holder").set_value("Me")
    app.text_area[0].set_value("This is my own channel")
    app = press(app, "Save authorization")
    assert not db.all("SELECT * FROM authorizations")
    assert next(t for t in app.text_input if t.label == "Rights holder").value == "Me"  # nothing is lost
    next(c for c in app.checkbox if "I confirm" in c.label and "Aap ka Channel" in c.label).check()
    app = press(app, "Save authorization")
    row = db.one("SELECT * FROM authorizations")
    assert (row["channel_id"], row["channel_name"], row["video_id"]) == (CHANNEL, "Aap ka Channel", None)
    app.selectbox[0].set_value("own_file").run()
    assert next(t for t in app.text_input if t.label == "Rights holder").value == ""
    next(t for t in app.text_input if t.label == "YouTube link").set_value("https://youtu.be/abcdefghijk")
    press(app, "Add video")
    assert db.one("SELECT * FROM sources")["external_id"] == "youtube:abcdefghijk"


def test_dashboard_permission_is_for_one_video_unless_said_otherwise(db, home, monkeypatch):
    monkeypatch.setattr(ingest, "look_up", lambda text: ingest.Link(CHANNEL, "Other", "abcdefghijk", "Talk"))
    app = dashboard()
    app.selectbox[0].set_value("permission").run()
    next(t for t in app.text_input if "Link to the channel" in t.label).set_value("x").run()
    app = press(app, "Find the channel")
    next(t for t in app.text_input if t.label == "Rights holder").set_value("Other")
    app.text_area[0].set_value("E-mail of 3 May, kept in Drive")
    next(c for c in app.checkbox if "I confirm" in c.label and "Talk" in c.label).check()
    press(app, "Save authorization")
    row = db.one("SELECT * FROM authorizations")
    assert (row["channel_id"], row["video_id"], row["channel_name"]) == (None, "abcdefghijk", "Other")


def test_cleanup_keeps_what_is_needed(db, home, settings, pipeline, file_auth, talk, capsys):
    settings.highlights.clips_per_source = 1
    ingest.add_file(db, settings, talk, file_auth)
    pipeline.worker().drain()
    with db.tx() as con:  # a second clip of the same video
        con.execute("INSERT INTO clips (source_id, start, end, score, category, text, title, description, status, created_at)"
                    " VALUES (1, 0, 4, 1, 'general', 'x', 'Second', '', 'proposed', 0)")
        enqueue(con, "render", con.execute("SELECT MAX(id) FROM clips").fetchone()[0])
    pipeline.worker().drain()
    clips = db.all("SELECT * FROM clips WHERE status='rendered'")
    source = Path(db.one("SELECT path FROM sources")["path"])
    assert len(clips) == 2 and cleanup.removable(db, settings) == []
    service.reject(db, clips[0]["id"])
    assert {p for _, p in cleanup.removable(db, settings)} == {Path(clips[0][k]) for k in ("path", "thumbnail", "srt")}
    with pytest.raises(PermanentError, match="set aside"):
        service.edit_clip(db, clips[0]["id"], "New", "", "", title_in_video=True)
    assert cli.main(["cleanup"]) == 0 and Path(clips[0]["path"]).exists()  # only a list
    service.approve(db, settings, clips[1]["id"], "youtube")
    assert cli.main(["cleanup", "--yes"]) == 0
    assert not Path(clips[0]["path"]).exists() and Path(clips[1]["path"]).exists() and source.exists()
    db.run("UPDATE publications SET status='published', mode='live'")
    assert cli.main(["cleanup", "--yes"]) == 0
    assert not source.exists() and Path(clips[1]["path"]).exists()
    with pytest.raises(PermanentError):  # still remembered
        ingest.add_file(db, settings, talk, file_auth)


def test_full_disk_stops_early_with_a_clear_message(db, home, settings, pipeline, file_auth, video, monkeypatch):
    ingest.add_file(db, settings, video, file_auth)
    monkeypatch.setattr(cleanup.shutil, "disk_usage", lambda p: type("U", (), {"free": 5e8, "used": 0, "total": 1e9})())
    pipeline.worker().drain()
    assert db.one("SELECT * FROM sources")["status"] == "failed"
    assert any("disk is full" in e.value and "What to do" in e.value for e in dashboard().error)


def test_dashboard_shows_progress(db, home, settings, file_auth, video):
    ingest.add_file(db, settings, video, file_auth)
    db.run("UPDATE sources SET status='transcribing'")
    (settings.work_dir / "speech_1.json").write_text('{"done": 2, "run": ["base", "", "", true, [0, 1, 2, 3, 4]]}')
    assert any("part 3 of 4" in i.value for i in dashboard().info)


@pytest.fixture
def old_home(home, settings, tmp_path):
    """A data folder written by the version of round two (database version 2), as on the owner's laptop."""
    import sqlite3

    dump = (Path(__file__).parent / "samples" / "database_v2.sql").read_text(encoding="utf-8")
    con = sqlite3.connect(settings.db_path)
    con.executescript(dump.replace("HOME", str(settings.home).replace("'", "''")))
    con.close()
    make_video(settings.sources_dir / "0205929b30f1e6e9.mp4", seconds=21)
    return home


def test_an_older_database_keeps_working(old_home, settings, capsys):
    db = Database(settings.db_path)
    assert db.one("PRAGMA user_version")[0] == 3
    assert [r["status"] for r in db.all("SELECT status FROM publications ORDER BY id")] == ["dry_run_ok", "needs_review"]
    assert cli.main(["status"]) == 0
    assert "older version" in capsys.readouterr().out
    app = dashboard()
    assert any("Dull" in w.value and "Analyse again" in w.value for w in app.warning)
    assert any("needs your decision" in e.value or "need your decision" in e.value for e in app.error)
    app = press(app, "Dismiss all")
    left = db.all("SELECT * FROM jobs WHERE status='failed' AND dismissed_at IS NULL")
    assert [j["kind"] for j in left] == ["publish"]
    assert not any("could not be processed" in m.value for m in app.markdown)
    press(app, "Analyse again")
    assert cli.main(["worker", "--once"]) == 0
    row = db.one("SELECT * FROM sources WHERE title='Dull'")
    assert json.loads(row["analysis"])["words"] == 25
    assert [r["id"] for r in db.all("SELECT id FROM clips WHERE source_id=1")] == [1]


def test_dismiss_and_analyse_on_the_command_line(old_home, settings, capsys):
    assert cli.main(["dismiss"]) == 2
    assert cli.main(["dismiss", "--all"]) == 0
    assert cli.main(["analyse", "2"]) == 0 and cli.main(["analyse", "3"]) == 2
    capsys.readouterr()
    cli.main(["status"])
    hidden = capsys.readouterr().out
    cli.main(["status", "--all"])
    assert "[youtube]" in capsys.readouterr().out.split("Open or failed jobs")[1]
    assert "[youtube]" not in hidden.split("Open or failed jobs")[1] and "NeedsReview" in hidden


def test_dashboard_offers_the_file_when_youtube_refuses(old_home, settings):
    app = dashboard()
    assert any("YouTube refused the download" in e.value for e in app.error)
    assert next(b for b in app.button if b.label == "Use this file").disabled
