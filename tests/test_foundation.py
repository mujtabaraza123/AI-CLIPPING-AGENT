import logging
import sqlite3
import threading
import time

import pytest

from clipagent.config import load_settings
from clipagent.db import Database
from clipagent.errors import PermanentError, RetryLater
from clipagent.explain import explain
from clipagent.jobs import OPEN_FAILURES, JobQueue, Worker, enqueue
from clipagent.logs import redact, setup_logging


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "t.db")


def add(db, kind="k", target=1, **kw):
    with db.tx() as con:
        return enqueue(con, kind, target, **kw)


def test_defaults_are_safe(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("CLIPAGENT_CONFIG", raising=False)
    s = load_settings()
    assert s.publishing.mode == "dry_run" and s.publishing.youtube_privacy == "private"


@pytest.mark.parametrize(
    "text,match",
    [
        ("nope = 1", "Unknown setting"),
        ("[render]\nlayout = 'x'", "render.layout"),
        ("[render]\ncrf = 'x'", "must be a int"),
        ("[highlights]\nmin_seconds = 90", "min_seconds"),
        ("[publishing", "not valid TOML"),
    ],
)
def test_bad_config_is_rejected(tmp_path, text, match):
    (tmp_path / "c.toml").write_text(text)
    with pytest.raises(PermanentError, match=match):
        load_settings(tmp_path / "c.toml")


@pytest.mark.parametrize(
    "secret",
    [
        "access_token=abc123secret",
        '"refresh_token": "abc123secret"',
        "Authorization: Bearer abc123secret",
        "Authorization: OAuth abc123secret",
        "https://x/upload?a=1&upload_id=abc123secret&b=2",
        "GOCSPX-abc123secret",
    ],
)
def test_secrets_are_redacted(secret):
    assert "abc123secret" not in redact(f"before {secret} after")


def test_log_file_is_redacted_including_tracebacks(tmp_path):
    setup_logging(tmp_path)
    try:
        raise ValueError("access_token=abc123secret")
    except ValueError:
        logging.getLogger("clipagent.x").exception("oops")
    text = (tmp_path / "clipagent.log").read_text()
    assert "oops" in text and "abc123secret" not in text


def test_transaction_rolls_back(db):
    with pytest.raises(RuntimeError), db.tx() as con:
        enqueue(con, "k", 1)
        raise RuntimeError
    assert db.all("SELECT * FROM jobs") == []


def test_active_job_is_not_queued_twice(db):
    assert add(db) and not add(db)
    Worker(JobQueue(db), {"k": lambda _: None}).drain()
    assert add(db)  # finished jobs do not block a new run


def test_retry_with_backoff_then_final_failure(db):
    failures = []

    def boom(_):
        raise ValueError("boom")

    worker = Worker(JobQueue(db), {"k": boom}, on_failure=lambda *a: failures.append(a))
    add(db)
    assert worker.drain() == 1
    job = db.one("SELECT * FROM jobs")
    assert job["status"] == "queued" and job["run_after"] > time.time() + 20 and not failures
    for _ in range(3):
        db.run("UPDATE jobs SET run_after=0")
        worker.drain()
    job = db.one("SELECT * FROM jobs")
    assert job["status"] == "failed" and job["attempts"] == 4
    assert failures == [("k", 1, "boom")]
    assert worker.queue.retry(job["id"])
    assert db.one("SELECT * FROM jobs")["status"] == "queued"


def test_permanent_error_is_not_retried(db):
    def bad(_):
        raise PermanentError("no")

    add(db)
    Worker(JobQueue(db), {"k": bad}).drain()
    assert db.one("SELECT * FROM jobs")["status"] == "failed"


def test_offline_does_not_use_up_attempts(db):
    def offline(_):
        raise RetryLater("offline", 60)

    worker = Worker(JobQueue(db), {"k": offline})
    add(db)
    for _ in range(10):
        db.run("UPDATE jobs SET run_after=0")
        worker.drain()
    job = db.one("SELECT * FROM jobs")
    assert job["status"] == "queued" and job["attempts"] == 0


def test_crashed_job_is_recovered(db):
    queue = JobQueue(db, lease_seconds=0.05)
    add(db)
    assert queue.claim("dead-worker")
    assert queue.claim("other") is None
    time.sleep(0.1)
    seen = []
    Worker(queue, {"k": seen.append}).drain()
    assert seen == [1]


def test_job_that_always_kills_its_worker_eventually_fails(db):
    queue = JobQueue(db, lease_seconds=-1)
    add(db)
    failures = []
    worker = Worker(queue, {"k": lambda _: None}, on_failure=lambda *a: failures.append(a[:2]))
    for _ in range(3):
        assert queue.claim("dead")
        assert queue.recover() == []
    assert queue.claim("dead")
    assert not worker.run_one() and failures == [("k", 1)]
    assert db.one("SELECT * FROM jobs")["status"] == "failed"


def test_heartbeat_keeps_a_long_job(db):
    queue = JobQueue(db, lease_seconds=0.4)
    add(db)
    stolen = []

    def slow(_):
        time.sleep(1)
        queue.recover()
        stolen.append(queue.claim("thief"))

    Worker(queue, {"k": slow}).run_one()
    assert stolen == [None] and db.one("SELECT * FROM jobs")["status"] == "done"


def test_concurrent_workers_never_share_a_job(db):
    for i in range(30):
        add(db, target=i)
    seen = []
    workers = [Worker(JobQueue(db), {"k": seen.append}) for _ in range(4)]
    threads = [threading.Thread(target=w.drain) for w in workers]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(seen) == list(range(30))


def test_future_job_waits(db):
    add(db, run_after=time.time() + 100)
    assert Worker(JobQueue(db), {}).drain() == 0


def test_database_of_the_first_version_is_upgraded(tmp_path):
    from clipagent.db import SCHEMA

    con = sqlite3.connect(tmp_path / "old.db")
    con.executescript(SCHEMA + "PRAGMA user_version=1;")
    con.execute("INSERT INTO authorizations (kind, holder, evidence, created_at) VALUES ('own_file','a','b',0)")
    con.commit()
    con.close()
    for _ in range(2):
        db = Database(tmp_path / "old.db")
    assert {"captions", "revision"} <= {r["name"] for r in db.all("PRAGMA table_info(clips)")}
    assert db.one("SELECT holder FROM authorizations")["holder"] == "a"


@pytest.mark.parametrize("message,expected", [
    ("[Errno 28] No space left on device", "disk"),
    ("HTTPSConnectionPool: Connection refused", "internet"),
    ("ffmpeg failed (1): Invalid data found when processing input", "not a video"),
    ("The worker stopped unexpectedly on every attempt", "closed or crashed"),
])
def test_plain_explanations(message, expected):
    what, todo = explain(message)
    assert expected in what and todo


def test_unknown_problems_are_shown_as_they_are():
    assert explain("Something odd") == ("Something odd", "") and explain(None)[0]


def test_playlists_are_not_opened_as_videos(tmp_path):
    from conftest import make_video

    from clipagent import media

    make_video(tmp_path / "real.mp4", seconds=2)
    (tmp_path / "list.mp4").write_text("ffconcat version 1.0\nfile real.mp4\nduration 2\n")
    (tmp_path / "hls.m3u8").write_text("#EXTM3U\n#EXTINF:2,\nreal.mp4\n#EXT-X-ENDLIST\n")
    for name in ("list.mp4", "hls.m3u8"):
        with pytest.raises(PermanentError, match="Not a readable"):
            media.probe(tmp_path / name)
    assert media.probe(tmp_path / "real.mp4").duration > 1


def test_dismissed_failures_stay_in_the_history(db):
    queue = JobQueue(db)
    con_rows = [("render", 1), ("ingest", 2), ("publish", 1), ("publish", 2)]
    for kind, target in con_rows:
        db.run(
            "INSERT INTO jobs (kind, target_id, status, run_after, created_at, updated_at) VALUES (?,?,'failed',0,0,0)",
            kind, target,
        )  # fmt: skip
    db.run("INSERT INTO authorizations (kind, holder, evidence, created_at) VALUES ('own_file','a','b',0)")
    db.run("INSERT INTO sources (kind, external_id, authorization_id, created_at) VALUES ('file','x',1,0)")
    db.run(
        "INSERT INTO clips (source_id, start, end, score, category, title, description, created_at)"
        " VALUES (1,0,20,1,'x','t','d',0)"
    )
    for platform, status in (("youtube", "needs_review"), ("instagram", "failed")):
        db.run(
            "INSERT INTO publications (clip_id, platform, mode, status, privacy, approved_at)"
            " VALUES (1,?,'live',?,'public',0)", platform, status,
        )  # fmt: skip

    def visible():
        return [r["id"] for r in db.all(f"SELECT id FROM jobs WHERE {OPEN_FAILURES} ORDER BY id")]

    assert visible() == [1, 2, 3, 4]
    assert queue.dismiss(1) == 1 and visible() == [2, 3, 4]
    assert queue.dismiss(3) == 0  # this post may be online: a person must look
    assert queue.dismiss() == 2 and visible() == [3]
    assert len(db.all("SELECT * FROM jobs WHERE status='failed'")) == 4
    db.run("UPDATE publications SET status='published' WHERE id=1")
    assert queue.dismiss() == 1 and visible() == []
    # A post that becomes uncertain later is shown even if its job was dismissed before.
    db.run("UPDATE publications SET status='needs_review' WHERE id=2")
    assert visible() == [4]
    assert queue.retry(1) and db.one("SELECT dismissed_at FROM jobs WHERE id=1")["dismissed_at"] is None


def test_preferences(db):
    assert db.preference("x") is None and db.preference("x", 3) == 3
    db.prefer("x", {"a": 1})
    db.prefer("x", {"a": 2})
    assert db.preference("x") == {"a": 2}
