"""The publishers talk to a local server that behaves like the real APIs, including their failures."""

import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from clipagent import rights
from clipagent.errors import DuplicateError, PermanentError, RightsError
from clipagent.jobs import JobQueue, Worker
from clipagent.publish import instagram, service, youtube
from clipagent.publish.base import write_secret


class Remote:
    """State of the pretend platforms, plus scripted failures."""

    def __init__(self):
        self.videos, self.sessions, self.reels, self.containers = [], {}, [], {}
        self.fail: list[tuple[str, str]] = []  # (step, what)
        self.requests = []

    def failing(self, step):
        if self.fail and self.fail[0][0] == step:
            return self.fail.pop(0)[1]


@pytest.fixture
def remote(monkeypatch, settings):
    state = Remote()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def reply(self, code, data=None, **headers):
            body = json.dumps(data or {}).encode()
            self.send_response(code)
            for key, value in headers.items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def handle_any(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            url = urlsplit(self.path)
            state.requests.append((self.command, self.path, dict(self.headers), body))
            step, finish = self.route(url, body)
            fault = state.failing(step)
            if fault == "before":  # the connection dies and nothing happened
                self.close_connection = True
                return self.connection.close()
            if fault and fault.startswith("{"):
                data = json.loads(fault)
                return self.reply(data.pop("http"), data)
            result = finish()
            if fault == "after":  # it worked, but the answer never arrives
                self.close_connection = True
                return self.connection.close()
            self.reply(*result[:2], **(result[2] if len(result) > 2 else {}))

        do_GET = do_POST = do_PUT = handle_any

        def route(self, url, body):
            path = url.path
            if path == "/yt":
                def start():
                    key = f"s{len(state.sessions)}"
                    state.sessions[key] = {"meta": json.loads(body), "data": b"", "id": None}
                    return 200, {}, {"Location": f"{base}/session/{key}"}
                return "start", start
            if path.startswith("/session/"):
                session = state.sessions.get(path.rsplit("/", 1)[1])
                if session is None:
                    return "chunk", lambda: (404, {})
                match = re.fullmatch(r"bytes (?:(\d+)-(\d+)|\*)/(\d+)", self.headers["Content-Range"])
                query = match[1] is None

                def chunk():
                    if not query:
                        assert int(match[1]) == len(session["data"]), "gap or overlap in the upload"
                        session["data"] += body
                    if len(session["data"]) == int(match[3]):
                        if not session["id"]:
                            session["id"] = f"vid{len(state.videos)}"
                            state.videos.append(session)
                        return 200, {"id": session["id"]}
                    seen = {"Range": f"bytes=0-{len(session['data']) - 1}"} if session["data"] else {}
                    return 308, {}, seen
                return ("query" if query else "chunk"), chunk
            if path.endswith("/media"):
                def create():
                    key = f"c{len(state.containers)}"
                    state.containers[key] = {"form": parse_qs(body.decode()), "status": "IN_PROGRESS", "data": b""}
                    return 200, {"id": key}
                return "container", create
            if path.startswith("/rupload/"):
                def upload():
                    box = state.containers[path.rsplit("/", 1)[1]]
                    assert int(self.headers["file_size"]) == len(body) and self.headers["Authorization"] == "OAuth tok"
                    box.update(data=body, status="FINISHED")
                    return 200, {"success": True}
                return "upload", upload
            if path.endswith("/media_publish"):
                def publish():
                    key = parse_qs(body.decode())["creation_id"][0]
                    assert state.containers[key]["status"] == "FINISHED"
                    state.containers[key]["status"] = "PUBLISHED"
                    state.reels.append(key)
                    return 200, {"id": f"m{key}"}
                return "publish", publish
            key = path.rsplit("/", 1)[1]
            if key in state.containers:
                return "status", lambda: (200, {"status_code": state.containers[key]["status"]})
            return "permalink", lambda: (200, {"permalink": f"https://www.instagram.com/reel/{key}/"})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    base = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(youtube, "UPLOAD_URL", f"{base}/yt")
    monkeypatch.setattr(youtube, "CHUNK", 1000)
    monkeypatch.setattr(youtube.YouTubePublisher, "_http", lambda self: requests.Session())
    monkeypatch.setattr(youtube.YouTubePublisher, "missing", lambda self: None)
    monkeypatch.setattr(instagram, "UPLOAD_BASE", f"{base}/rupload")
    monkeypatch.setattr(instagram, "POLL_SECONDS", 0)
    monkeypatch.setenv("INSTAGRAM_USER_ID", "42")
    monkeypatch.setenv("INSTAGRAM_ACCESS_TOKEN", "tok")
    settings.publishing.instagram_api_base = base
    settings.publishing.mode = "live"
    settings.publishing.min_gap_minutes = 0
    yield state
    server.shutdown()


@pytest.fixture
def make_clip(db, settings, file_auth):
    def make(n=0, auth=file_auth, status="rendered"):
        path = settings.clips_dir / f"{n}.mp4"
        path.write_bytes(bytes(range(256)) * 14)  # 3584 bytes: four chunks
        with db.tx() as con:
            source = con.execute(
                "INSERT INTO sources (kind, external_id, title, authorization_id, created_at) VALUES ('file',?,?,?,0)",
                (f"f{n}", "Src", auth)).lastrowid
            return con.execute(
                "INSERT INTO clips (source_id, start, end, score, category, title, description, hashtags, status, path,"
                " created_at) VALUES (?,0,30,1,'education','A title','Body','#learning #facts',?,?,0)",
                (source, status, str(path))).lastrowid
    return make


@pytest.fixture
def clip(make_clip):
    return make_clip()


def work(db, settings, rounds=1):
    worker = Worker(JobQueue(db), {"publish": lambda i: service.publish_job(db, settings, i)},
                    on_failure=lambda k, i, m: service.failed(db, i, m))
    for _ in range(rounds):
        db.run("UPDATE jobs SET run_after=0 WHERE status='queued'")
        worker.run_one()
    return db.one("SELECT * FROM publications ORDER BY id DESC LIMIT 1")


def test_dry_run_is_default_and_sends_nothing(db, settings, clip, monkeypatch):
    def forbidden(*a, **k):
        raise AssertionError("network used")

    monkeypatch.setattr(requests.Session, "request", forbidden)
    for platform in service.PLATFORMS:
        service.approve(db, settings, clip, platform)
        assert work(db, settings)["status"] == "dry_run_ok"
    data = json.loads((settings.home / "dry_run" / f"clip{clip}_youtube.json").read_text())
    assert data["privacy"] == "private" and data["description"].endswith("#learning #facts #Shorts")


def test_nothing_is_posted_without_approval(db, settings, remote, clip):
    work(db, settings, 3)
    assert not remote.requests


def test_dry_run_approval_never_goes_live(db, settings, remote, clip):
    settings.publishing.mode = "dry_run"
    service.approve(db, settings, clip, "youtube")
    settings.publishing.mode = "live"
    assert work(db, settings)["status"] == "dry_run_ok" and not remote.requests


def test_live_approval_stops_when_switched_off(db, settings, remote, clip):
    service.approve(db, settings, clip, "youtube")
    settings.publishing.mode = "dry_run"
    assert work(db, settings)["status"] == "failed" and not remote.requests


def test_live_needs_a_connected_account(db, settings, clip, monkeypatch):
    settings.publishing.mode = "live"
    monkeypatch.setenv("CLIPAGENT_SECRETS", str(settings.home / "none"))
    monkeypatch.delenv("INSTAGRAM_ACCESS_TOKEN", raising=False)
    for platform in service.PLATFORMS:
        with pytest.raises(PermanentError, match="not connected"):
            service.approve(db, settings, clip, platform)


def test_youtube_upload(db, settings, remote, clip):
    service.approve(db, settings, clip, "youtube")
    row = work(db, settings)
    assert (row["status"], row["remote_url"]) == ("published", "https://www.youtube.com/shorts/vid0")
    video = remote.videos[0]
    assert video["data"] == (settings.clips_dir / "0.mp4").read_bytes()
    assert video["meta"]["status"] == {"privacyStatus": "private", "selfDeclaredMadeForKids": False}
    assert video["meta"]["snippet"]["categoryId"] == "27"
    with pytest.raises(DuplicateError):
        service.approve(db, settings, clip, "youtube")


def test_instagram_upload(db, settings, remote, clip):
    service.approve(db, settings, clip, "instagram", privacy="private")
    row = work(db, settings)
    assert (row["status"], row["privacy"]) == ("published", "public")
    assert row["remote_url"].startswith("https://www.instagram.com/reel/") and len(remote.reels) == 1
    form = remote.containers["c0"]["form"]
    assert form["media_type"] == ["REELS"] and "#reels" in form["caption"][0]
    assert not any("tok" in path for _, path, _, _ in remote.requests)  # the token is never in a URL


@pytest.mark.parametrize("faults", [
    [("start", "before")], [("start", "after")], [("chunk", "before")], [("chunk", "after")],
    [("chunk", ""), ("chunk", ""), ("chunk", ""), ("chunk", "after")], [("chunk", '{"http": 503}')],
    [("chunk", "after"), ("query", "before"), ("query", '{"http": 500}')],
])
def test_youtube_posts_exactly_once(db, settings, remote, clip, faults):
    remote.fail = list(faults)
    service.approve(db, settings, clip, "youtube")
    row = work(db, settings, 5)
    assert row["status"] == "published" and len(remote.videos) == 1 and not remote.fail
    assert remote.videos[0]["data"] == (settings.clips_dir / "0.mp4").read_bytes()


@pytest.mark.parametrize("faults", [
    [("container", "before")], [("container", "after")], [("upload", "before")], [("upload", "after")],
    [("status", "before")], [("publish", "before")], [("publish", "after")], [("publish", '{"http": 500}')],
    [("publish", "after"), ("status", "before")], [("permalink", "before")],
])
def test_instagram_posts_exactly_once(db, settings, remote, clip, faults):
    remote.fail = list(faults)
    service.approve(db, settings, clip, "instagram")
    row = work(db, settings, 5)
    assert row["status"] == "published" and len(remote.reels) == 1 and not remote.fail


def test_uncertain_youtube_upload_waits_for_a_person(db, settings, remote, clip):
    remote.fail = [("chunk", ""), ("chunk", ""), ("chunk", ""), ("chunk", "after")]
    publication = service.approve(db, settings, clip, "youtube")
    work(db, settings)
    remote.sessions.clear()  # Google forgot the session, so the outcome cannot be looked up
    row = work(db, settings, 3)
    assert row["status"] == "needs_review" and len(remote.videos) == 1
    with pytest.raises(PermanentError, match="may already be online"):
        service.approve(db, settings, clip, "youtube")
    assert service.resolve(db, publication, True, "https://youtu.be/x")
    assert db.one("SELECT * FROM publications")["status"] == "published"


def test_unfinished_expired_session_starts_over(db, settings, remote, clip):
    remote.fail = [("chunk", ""), ("chunk", "before")]
    service.approve(db, settings, clip, "youtube")
    work(db, settings)
    remote.sessions.clear()
    assert work(db, settings)["status"] == "published" and len(remote.videos) == 1


@pytest.mark.parametrize("platform,step,error,status,queued", [
    ("youtube", "start", {"http": 403, "error": {"errors": [{"reason": "quotaExceeded"}]}}, "uploading", True),
    ("youtube", "start", {"http": 401, "error": {"message": "bad"}}, "failed", False),
    ("youtube", "start", {"http": 400, "error": "odd"}, "failed", False),
    ("instagram", "container", {"http": 400, "error": {"code": 190}}, "failed", False),
    ("instagram", "publish", {"http": 400, "error": {"code": 9}}, "uploading", True),
])
def test_platform_errors(db, settings, remote, clip, platform, step, error, status, queued):
    remote.fail = [(step, json.dumps(error))]
    service.approve(db, settings, clip, platform)
    assert work(db, settings)["status"] == status
    assert (db.one("SELECT * FROM jobs")["status"] == "queued") is queued
    assert not remote.videos and not remote.reels


def test_failed_post_can_be_approved_again(db, settings, remote, clip):
    remote.fail = [("start", '{"http": 400}')]
    service.approve(db, settings, clip, "youtube")
    assert work(db, settings)["status"] == "failed"
    service.approve(db, settings, clip, "youtube")
    assert work(db, settings)["status"] == "published" and len(remote.videos) == 1


def test_daily_limit_and_spacing(db, settings, remote, make_clip):
    settings.publishing.max_per_day = 2
    for n in range(3):
        service.approve(db, settings, make_clip(n), "youtube")
    work(db, settings, 6)
    assert len(remote.videos) == 2
    waiting = db.one("SELECT * FROM jobs WHERE status='queued'")
    assert waiting["run_after"] > time.time() + 80_000
    db.run("UPDATE publications SET published_at = published_at - 86400 WHERE status='published'")
    work(db, settings, 1)
    assert len(remote.videos) == 3

    settings.publishing.max_per_day, settings.publishing.min_gap_minutes = 9, 60
    service.approve(db, settings, make_clip(9), "youtube")
    work(db, settings, 2)
    assert len(remote.videos) == 3
    assert db.one("SELECT * FROM jobs WHERE status='queued'")["run_after"] > time.time() + 3000


def test_schedule_and_cancel(db, settings, remote, clip):
    publication = service.approve(db, settings, clip, "youtube", scheduled_at=time.time() + 1000)
    worker = Worker(JobQueue(db), {})
    assert worker.drain() == 0
    assert service.cancel(db, publication) and not service.cancel(db, publication)
    assert db.one("SELECT * FROM jobs")["status"] == "cancelled"
    service.approve(db, settings, clip, "youtube")
    assert work(db, settings)["status"] == "published"


def test_revoked_rights_block_approval_and_posting(db, settings, remote, clip, file_auth):
    service.approve(db, settings, clip, "youtube")
    rights.revoke(db, file_auth)
    assert work(db, settings)["status"] == "failed" and not remote.requests
    with pytest.raises(RightsError):
        service.approve(db, settings, clip, "instagram")


def test_only_rendered_clips(db, settings, make_clip):
    for n, status in enumerate(("proposed", "duplicate", "failed", "rejected")):
        with pytest.raises(PermanentError):
            service.approve(db, settings, make_clip(n, status=status), "youtube")


def test_reject_and_edit(db, settings, remote, make_clip):
    clip = make_clip()
    service.edit_clip(db, clip, " New <b> title ", "line one\nline <two>", "a #b #b ,")
    row = db.one("SELECT * FROM clips")
    assert (row["title"], row["description"], row["hashtags"]) == ("New b title", "line one\nline two", "#a #b")
    service.approve(db, settings, clip, "youtube")
    with pytest.raises(PermanentError, match="approved"):
        service.edit_clip(db, clip, "x", "", "")
    service.reject(db, clip)
    work(db, settings)
    assert not remote.requests and db.one("SELECT * FROM clips")["status"] == "rejected"
    other = make_clip(1)
    service.approve(db, settings, other, "youtube")
    work(db, settings)
    with pytest.raises(PermanentError, match="already published"):
        service.reject(db, other)


def test_credit_is_always_added(db, settings, make_clip):
    auth = rights.add_authorization(db, "permission", "Jane Doe", "Email of 3 May, saved", video_id="a" * 11)
    clip = db.one("SELECT * FROM clips WHERE id=?", make_clip(auth=auth))
    assert "Used with permission of Jane Doe." in service.build_post(db, clip, "youtube", "private").description
    cc = rights.add_authorization(db, "creative_commons", "Ann", "CC BY on the video page", video_id="b" * 11)
    clip = db.one("SELECT * FROM clips WHERE id=?", make_clip(1, auth=cc))
    assert "Creative Commons Attribution" in service.build_post(db, clip, "instagram", "public").description


def test_secret_files_are_private(tmp_path):
    path = tmp_path / "s" / "t.json"
    write_secret(path, "x")
    write_secret(path, "y")
    assert path.read_text() == "y" and path.stat().st_mode & 0o777 == 0o600
