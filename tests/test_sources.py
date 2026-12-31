import json

import pytest
import requests
from conftest import CHANNEL, make_video

from clipagent import dedupe, ingest, media, rights
from clipagent.errors import ClipAgentError, DuplicateError, PermanentError, RetryLater, RightsError

VID = "abcdefghijk"
URL = f"https://www.youtube.com/watch?v={VID}"


@pytest.mark.parametrize(
    "url",
    [
        URL,
        f"youtu.be/{VID}?t=3",
        f"https://m.youtube.com/shorts/{VID}",
        f"https://youtube.com/live/{VID}?x=1",
        f"https://www.youtube.com/watch?list=PL1&v={VID}",
    ],
)
def test_video_links(url):
    assert ingest.parse_video_id(url) == VID


@pytest.mark.parametrize(
    "url",
    [
        "",
        "https://example.com/watch?v=abcdefghijk",
        f"https://youtube.com.evil.com/watch?v={VID}",
        "file:///etc/passwd",
        "https://www.youtube.com/@someone",
        "https://www.youtube.com/watch?v=short",
        "--exec=rm",
        f"https://evil.com@evil.com/youtu.be/{VID}",
        "https://www.youtube.com/playlist?list=PL1",
    ],
)
def test_other_links_are_refused(url):
    with pytest.raises(PermanentError):
        ingest.parse_video_id(url)


@pytest.mark.parametrize(
    "kind,kw",
    [
        ("own_channel", {}),
        ("permission", {}),
        ("creative_commons", {}),
        ("public_domain", {"channel_id": CHANNEL}),
        ("own_channel", {"channel_id": "@handle"}),
        ("own_file", {"video_id": VID}),
        ("nonsense", {}),
        ("permission", {"video_id": VID, "watch": True}),
    ],
)
def test_incomplete_authorizations_are_refused(db, kind, kw):
    with pytest.raises(PermanentError):
        rights.add_authorization(db, kind, "Holder", "Long enough evidence", **kw)


def test_evidence_and_holder_are_required(db):
    for holder, evidence in (("", "long enough evidence"), ("Me", "trust me")):
        with pytest.raises(PermanentError):
            rights.add_authorization(db, "own_file", holder, evidence)


def test_channel_and_licence_checks(db, channel_auth):
    auth = rights.get_active(db, channel_auth)
    rights.check_youtube(auth, video_id=VID, channel_id=CHANNEL, license_name=None)
    for other in ("UC" + "b" * 22, None):
        with pytest.raises(RightsError):
            rights.check_youtube(auth, video_id=VID, channel_id=other, license_name=None)
    cc = rights.get_active(
        db, rights.add_authorization(db, "creative_commons", "X", "CC BY on YouTube", video_id=VID)
    )
    rights.check_youtube(
        cc, video_id=VID, channel_id=None, license_name="Creative Commons Attribution license (reuse allowed)"
    )
    with pytest.raises(RightsError):
        rights.check_youtube(cc, video_id=VID, channel_id=None, license_name=None)


@pytest.fixture
def youtube(monkeypatch, settings, video):
    """Stands in for yt-dlp and records whether video data was requested."""
    state = {
        "downloads": 0,
        "info": {
            "id": VID,
            "channel_id": CHANNEL,
            "channel": "Mine",
            "title": "T",
            "duration": 20,
            "license": None,
        },
    }

    def fake(url, options, download):
        assert url == URL
        if download:
            state["downloads"] += 1
            (settings.sources_dir / f"yt_{VID}.mp4").write_bytes(video.read_bytes())
        return state["info"]

    monkeypatch.setattr(ingest, "_call_ytdlp", fake)
    return state


def test_youtube_ingest_is_idempotent(db, settings, channel_auth, youtube):
    source = ingest.add_youtube(db, URL, channel_auth)
    ingest.ingest_source(db, settings, source)
    ingest.ingest_source(db, settings, source)
    row = db.one("SELECT * FROM sources")
    assert youtube["downloads"] == 1 and row["title"] == "T" and row["duration"] == pytest.approx(20, abs=0.2)
    with pytest.raises(DuplicateError) as exc:
        ingest.add_youtube(db, f"https://youtu.be/{VID}", channel_auth)
    assert exc.value.existing_id == source


@pytest.mark.parametrize(
    "change,error",
    [
        ({"channel_id": "UC" + "z" * 22}, RightsError),
        ({"id": "zzzzzzzzzzz"}, PermanentError),
        ({"is_live": True}, RetryLater),
        ({"duration": 10**6}, PermanentError),
        ({"duration": 5}, PermanentError),
    ],
)
def test_refused_before_any_download(db, settings, channel_auth, youtube, change, error):
    youtube["info"] |= change
    source = ingest.add_youtube(db, URL, channel_auth)
    with pytest.raises(error):
        ingest.ingest_source(db, settings, source)
    assert youtube["downloads"] == 0


def test_revoked_authorization_stops_ingest(db, settings, channel_auth, youtube):
    source = ingest.add_youtube(db, URL, channel_auth)
    rights.revoke(db, channel_auth)
    with pytest.raises(RightsError):
        ingest.ingest_source(db, settings, source)
    assert youtube["downloads"] == 0


@pytest.mark.parametrize(
    "message,error",
    [
        ("<urlopen error [Errno -3] Temporary failure in name resolution>", RetryLater),
        ("Unable to connect to proxy: Tunnel connection failed: 403 Forbidden", RetryLater),
        ("[youtube] x: Private video. Sign in", PermanentError),
        ("something odd", ClipAgentError),
    ],
)
def test_download_errors_are_classified(monkeypatch, message, error):
    import yt_dlp

    def fail(*a, **k):
        raise yt_dlp.utils.DownloadError(message)

    monkeypatch.setattr(yt_dlp.YoutubeDL, "extract_info", fail)
    with pytest.raises(error) as exc:
        ingest._call_ytdlp(URL, {}, False)
    assert type(exc.value) is error


def test_file_ingest_and_duplicate(db, settings, file_auth, video, tmp_path):
    source = ingest.add_file(db, settings, video, file_auth)
    ingest.ingest_source(db, settings, source)
    copy = tmp_path / "renamed.mp4"
    copy.write_bytes(video.read_bytes())
    with pytest.raises(DuplicateError):
        ingest.add_file(db, settings, copy, file_auth)


def test_file_problems(db, settings, file_auth, channel_auth, tmp_path, video):
    junk = tmp_path / "junk.mp4"
    junk.write_text("not a video")
    with pytest.raises(PermanentError):
        ingest.add_file(db, settings, junk, file_auth)
    with pytest.raises(PermanentError):
        ingest.add_file(db, settings, tmp_path / "missing.mp4", file_auth)
    with pytest.raises(RightsError):
        ingest.add_file(db, settings, video, channel_auth)


def feed(channel, ids):
    entries = "".join(
        f"<entry><yt:videoId>{i}</yt:videoId><yt:channelId>{channel}</yt:channelId></entry>" for i in ids
    )
    return (
        f'<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015">'
        f"{entries}</feed>"
    ).encode()


def test_discovery(db, settings, channel_auth, monkeypatch):
    response = requests.Response()
    response.status_code = 200
    response._content = feed(CHANNEL, [f"video{i:06d}" for i in range(5)])
    monkeypatch.setattr(requests, "get", lambda *a, **k: response)
    assert len(ingest.discover_channel(db, settings, channel_auth)) == 3  # capped
    assert len(ingest.discover_channel(db, settings, channel_auth)) == 2
    assert ingest.discover_channel(db, settings, channel_auth) == []

    def offline(*a, **k):
        raise requests.ConnectionError("down")

    monkeypatch.setattr(requests, "get", offline)
    with pytest.raises(RetryLater):
        ingest.discover_channel(db, settings, channel_auth)


def test_probe_rotation(tmp_path, video):
    import subprocess

    out = tmp_path / "rot.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-display_rotation", "90", "-i", str(video), "-c", "copy", str(out)], check=True
    )
    info = media.probe(out)
    assert (info.width, info.height, info.has_audio) == (360, 640, True)


TALK = "the first rule of building anything is that you should talk to people before you write a line of code"


def clip(**kw):
    return {"id": 1, "source_id": 1, "start": 0, "end": 30, "text": "", "frame_hashes": None} | kw


def test_duplicate_rules():
    assert dedupe.find_duplicate(clip(start=5, end=32), [clip(id=7)]) == 7
    assert dedupe.find_duplicate(clip(start=28, end=60), [clip(id=7)]) is None
    same_words = clip(source_id=2, text=TALK.upper() + " friends")
    assert dedupe.find_duplicate(same_words, [clip(id=7, text=TALK)]) == 7
    other = clip(source_id=2, text="a completely different story about cooking rice with my grandmother in winter")
    assert dedupe.find_duplicate(other, [clip(id=7, text=TALK)]) is None


def test_visual_duplicate_survives_reencoding(tmp_path, video):
    small = make_video(tmp_path / "small.mp4", size="320x180")
    different = make_video(tmp_path / "other.mp4", pattern="mandelbrot")
    a, b, c = (dedupe.frame_hashes(p, 0, 20) for p in (video, small, different))
    existing = [clip(id=7, frame_hashes=json.dumps(a))]
    assert dedupe.find_duplicate(clip(source_id=2, frame_hashes=b), existing) == 7
    assert dedupe.find_duplicate(clip(source_id=2, frame_hashes=c), existing) is None


BOT = "ERROR: [youtube] abcdefghijk: Sign in to confirm you\u2019re not a bot. Use --cookies-from-browser"


@pytest.fixture
def refused(monkeypatch):
    """YouTube's bot check, as yt-dlp reports it. Counts how often YouTube was contacted."""
    import yt_dlp

    calls = []

    def fail(self, url, **k):
        calls.append(url)
        assert not {"cookiefile", "cookiesfrombrowser"} & set(self.params)
        raise yt_dlp.utils.DownloadError(BOT)

    monkeypatch.setattr(yt_dlp.YoutubeDL, "extract_info", fail)
    return calls


def test_bot_check_is_respected(db, settings, channel_auth, refused, monkeypatch):
    from clipagent.explain import explain
    from clipagent.jobs import JobQueue
    from clipagent.pipeline import Pipeline

    pipeline = Pipeline(db, settings)
    first = ingest.add_youtube(db, URL, channel_auth)
    ingest.add_youtube(db, "https://youtu.be/zzzzzzzzzzz", channel_auth)
    pipeline.worker().drain()
    assert len(refused) == 1  # one question, one refusal: the second video does not ask again
    assert [j["status"] for j in db.all("SELECT * FROM jobs")] == ["failed", "failed"]
    what, todo = explain(db.one("SELECT error FROM sources WHERE id=?", first)["error"])
    assert "refused" in what and "YouTube Studio" in todo and "file" in todo
    JobQueue(db).retry(1)
    pipeline.worker().drain()
    assert len(refused) == 1
    pipeline.schedule_discovery()  # the watched channel is left alone, too
    assert not db.all("SELECT * FROM jobs WHERE kind='discover'")
    db.prefer("youtube_refused_at", 0)
    JobQueue(db).retry(1)
    pipeline.worker().drain()
    assert len(refused) == 2  # a person may ask again later


def test_file_instead_of_a_refused_download(db, settings, channel_auth, refused, video, tmp_path):
    from clipagent.pipeline import Pipeline

    source = ingest.add_youtube(db, URL, channel_auth)
    pipeline = Pipeline(db, settings)
    pipeline.worker().drain()
    ingest.attach_file(db, settings, source, video)
    assert pipeline.worker().run_one()
    row = db.one("SELECT * FROM sources")
    assert row["path"] and row["kind"] == "youtube" and row["error"] is None and len(refused) == 1
    assert db.one("SELECT dismissed_at FROM jobs WHERE status='failed'")["dismissed_at"]
    with pytest.raises(PermanentError, match="here already"):
        ingest.attach_file(db, settings, source, video)
    other = ingest.add_youtube(db, "https://youtu.be/zzzzzzzzzzz", channel_auth)
    with pytest.raises(DuplicateError):
        ingest.attach_file(db, settings, other, video)
    rights.revoke(db, channel_auth)
    with pytest.raises(RightsError):
        ingest.attach_file(db, settings, other, tmp_path / "x.mp4")


def test_a_file_cannot_prove_a_licence(db, settings, video):
    auth = rights.add_authorization(db, "creative_commons", "X", "CC BY on YouTube", video_id=VID)
    source = ingest.add_youtube(db, URL, auth)
    with pytest.raises(RightsError, match="Creative Commons"):
        ingest.attach_file(db, settings, source, video)


@pytest.fixture
def web(monkeypatch):
    """YouTube's public pages for one channel, as documented. The real site cannot be reached from the tests."""

    def get(url, params, timeout):
        response = requests.Response()
        response.status_code = 200
        if "oembed" in url:
            if "missing0000" in params["url"]:
                response.status_code = 401
            response._content = json.dumps(
                {"title": "My talk", "author_name": "Aap ka Channel", "author_url": "https://www.youtube.com/@aap"}
            ).encode()
        else:
            assert params == {"channel_id": CHANNEL}
            response._content = b'<feed xmlns="http://www.w3.org/2005/Atom"><title>Aap ka Channel</title></feed>'
        return response

    def page(url, options, download):
        assert not download
        if url.rsplit("/", 1)[1] not in ("@aap", "aap"):
            raise PermanentError("HTTP Error 404: Not Found")
        return {"channel_id": CHANNEL, "channel": "Aap ka Channel"}

    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(ingest, "_call_ytdlp", page)


@pytest.mark.parametrize(
    "text",
    [
        CHANNEL,
        f"https://www.youtube.com/channel/{CHANNEL}/videos",
        "https://www.youtube.com/@aap",
        "youtube.com/@aap/featured",
        "@aap",
        "https://www.youtube.com/c/aap",
        "https://m.youtube.com/user/aap",
        URL + "&t=12",
        f"https://youtu.be/{VID}?si=abc",
    ],
)
def test_normal_links_find_the_channel(web, text):
    link = ingest.look_up(text)
    assert (link.channel_id, link.channel_name) == (CHANNEL, "Aap ka Channel")
    assert link.video_id == (VID if VID in text else "")


@pytest.mark.parametrize(
    "text",
    ["", "hello", "https://example.com/@aap", "https://youtube.com.evil.com/@aap", "https://www.youtube.com/feed/library",
     "https://www.youtube.com/@nobody", "https://youtu.be/missing0000", "file:///@aap"],
)  # fmt: skip
def test_other_text_finds_nothing(web, text):
    with pytest.raises(PermanentError):
        ingest.look_up(text)


def test_offline_lookup_says_so(monkeypatch):
    def offline(*a, **k):
        raise requests.ConnectionError("down")

    monkeypatch.setattr(requests, "get", offline)
    link = ingest.look_up(CHANNEL)
    assert link.channel_id == CHANNEL and not link.channel_name and link.note
    with pytest.raises(ClipAgentError, match="not reachable"):
        ingest.look_up(URL)


def test_mismatch_in_plain_words(db, settings, youtube):
    auth = rights.add_authorization(
        db, "own_channel", "Me", "I own this channel", channel_id=CHANNEL, channel_name="Aap ka Channel"
    )
    youtube["info"] |= {"channel_id": "UC" + "z" * 22, "channel": "Someone Else"}
    source = ingest.add_youtube(db, URL, auth)
    with pytest.raises(RightsError) as exc:
        ingest.ingest_source(db, settings, source)
    assert "Someone Else" in str(exc.value) and "Aap ka Channel" in str(exc.value)
    assert "UC" not in str(exc.value) and youtube["downloads"] == 0
