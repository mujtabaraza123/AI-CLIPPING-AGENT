"""Watch folder, weekly review, posting plan, and the words that need checking."""

import os
import shutil
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from clipagent import cli, facts, rights, watch
from clipagent.db import Database
from clipagent.errors import DuplicateError, PermanentError, RetryLater
from clipagent.pipeline import Pipeline
from clipagent.publish import schedule, service
from clipagent.publish.base import Published
from clipagent.transcribe import Transcript, Word


@pytest.fixture
def home(settings, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CLIPAGENT_HOME", str(settings.home))
    return tmp_path


def dashboard():
    app = AppTest.from_file(str(Path(cli.__file__).with_name("dashboard.py")), default_timeout=60).run()
    assert not app.exception, app.exception
    return app


def add_clips(db, auth, count, tmp_path, captions="hello there friend"):
    """Finished clips without the slow work."""
    with db.tx() as con:
        con.execute(
            "INSERT INTO sources (id, kind, external_id, title, authorization_id, status, created_at)"
            " VALUES (50,'file','file:x','My film',?,'ready',1)",
            (auth,),
        )
        words = [Word(i, i + 0.8, w, 0.9) for i, w in enumerate(captions.split())]
        con.execute(
            "INSERT INTO transcripts (source_id, backend, language, words, created_at) VALUES (50,'x','en',?,1)",
            (Transcript("x", "en", words).dumps(),),
        )
        for i in range(1, count + 1):
            path = tmp_path / f"clip{i}.mp4"
            path.write_bytes(b"x")
            con.execute(
                "INSERT INTO clips (id, source_id, start, end, score, category, text, title, description, hashtags, status, path, created_at)"
                " VALUES (?,50,?,?,?,'general',?,'Same title','','','rendered',?,1)",
                (i, i / 1000, 20, 0.9 - i / 100, captions, str(path)),
            )


# ------------------------------------------------------------------------------------------- 17. words to check


def marked(text, prob=0.95):
    words = [Word(i, i + 1, t, prob) for i, t in enumerate(text.split())]
    return {w.text: m for w, m in zip(words, facts.to_check(words), strict=True) if m}


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Under section 114 (1) you must file", {"section": "law", "114": "law", "(1)": "law"}),
        ("Article ten says pay 15 percent", {"Article": "law", "ten": "law", "15": "percent", "percent": "percent"}),
        ("file by 30 September 2026 please", {"30": "date", "September": "date", "2026": "date"}),
        ("on 12/03/2025 I paid 50,000 rupees", {"12/03/2025": "date", "50,000": "number"}),
        ("he was thirty-eight then", {"thirty-eight": "number"}),
        ("it grew 9.5% to three million", {"9.5%": "percent", "three": "number", "million": "number"}),
        ("دفعہ 25 الف کے تحت پندرہ فیصد", {"دفعہ": "law", "25": "law", "الف": "law", "پندرہ": "percent", "فیصد": "percent"}),
        ("۱۲ مارچ کو ایک لاکھ روپے", {"۱۲": "date", "مارچ": "date", "ایک": "number", "لاکھ": "number"}),
        ("aap ko pandrah feesad tax dena hoga yeh sach hai", {"pandrah": "percent", "feesad": "percent"}),
        ("aap yahan do din baad aana kyun ke yeh zaroori hai", {"do": "number"}),
        # Everyday words are left alone, or nobody would look at the marks any more.
        ("one of us may do better if you act first and march on", {}),
        ("do years of work matter in this article", {}),
        ("یہ بات بہتر ہے اور ایک دن ہم نو جوان", {"ایک": "number"}),
    ],
)  # fmt: skip
def test_words_to_check(text, expected):
    assert marked(text) == expected


def test_every_digit_is_marked_and_unclear_words_too():
    for text in ("a1", "3rd", "1,000", "٣", "۷۸٪", "$5", "2.5x", "no.7"):
        assert marked(text), text
    words = [Word(0, 1, "clear", 0.9), Word(1, 2, "mumble", 0.3), Word(2, 3, "42", 0.2)]
    assert facts.to_check(words) == [None, "unsure", "number"]
    assert facts.summary(facts.to_check(words)) == "1 unclear words, 1 numbers"
    unsafe = [Word(0, 1, "<script>7</script>", 0.9)]
    assert "<script>" not in facts.as_html(unsafe, facts.to_check(unsafe))


def test_the_least_certain_words_are_marked_with_every_model():
    def unsure(probs):
        return [i for i, m in enumerate(facts.to_check([Word(i, i + 1, "word", p) for i, p in enumerate(probs)])) if m]

    assert unsure([0.99] * 18 + [0.85, 0.7]) == [18, 19]  # a model that is sure of itself
    assert len(unsure([0.6 + i / 200 for i in range(40)])) == 6  # one that never is: not everything is coloured
    assert unsure([0.3] * 10) == list(range(10))  # guesses are always marked
    assert unsure([0.95] * 10) == [] and unsure([]) == []


def test_marks_are_shown_but_never_burned_into_the_video(db, file_auth, home, tmp_path):
    add_clips(db, file_auth, 1, tmp_path, "you pay 15 percent under section 7")
    app = dashboard()
    assert any("2 percentages, 2 law sections" in c.value for c in app.caption)
    assert "background" not in (Path(cli.__file__).with_name("captions.py")).read_text()


# ------------------------------------------------------------------------------------------- 16. the plan


def at(hour, minute=0, days=0):
    day = datetime.now().replace(hour=hour, minute=minute, second=0, microsecond=0)
    return (day + timedelta(days=days)).timestamp()


def free(db, slots, per_day=3, now=None):
    with db.tx() as con:
        return schedule.next_free(con, "youtube", slots, per_day, now=now or at(9))


def test_times_are_checked(db, settings):
    assert schedule.times(db) == ["18:00"]
    assert schedule.set_times(db, settings, "18:00 9:30, 18:00") == ["09:30", "18:00"]
    for wrong in ("", "25:00", "6pm", "9:00 9:30", "23:40 0:10", "1:00 5:00 9:00 13:00"):
        with pytest.raises(PermanentError):
            schedule.set_times(db, settings, wrong)
    assert schedule.times(db) == ["09:30", "18:00"]


def test_each_post_gets_its_own_time(db, settings, file_auth, tmp_path):
    settings.publishing.mode = "live"
    schedule.set_times(db, settings, "12:00, 18:00")
    add_clips(db, file_auth, 5, tmp_path)
    found = []
    for clip in range(1, 6):
        found.append(service.next_planned(db, settings))
        with db.tx() as con:
            con.execute(
                "INSERT INTO publications (clip_id, platform, mode, privacy, status, scheduled_at, approved_at)"
                " VALUES (?,'youtube','live','private','approved',?,1)",
                (clip, found[-1]),
            )
    assert found == sorted(set(found)) and {datetime.fromtimestamp(t).hour for t in found} == {12, 18}
    days = [datetime.fromtimestamp(t).date() for t in found]
    assert max(days.count(d) for d in days) == 2
    db.run("UPDATE publications SET mode='dry_run'")  # rehearsals do not take times away
    assert service.next_planned(db, settings) == found[0]


def test_daily_limit_counts_posts_made_at_other_times(db, file_auth, tmp_path):
    add_clips(db, file_auth, 1, tmp_path)
    assert free(db, ["12:00", "18:00"], per_day=1) == at(12)
    db.run(
        "INSERT INTO publications (clip_id, platform, mode, privacy, status, published_at, approved_at)"
        " VALUES (1,'youtube','live','private','published',?,1)",
        at(8),
    )
    assert free(db, ["12:00", "18:00"], per_day=1) == at(12, days=1)


class Recorder:
    platform = "youtube"

    def __init__(self):
        self.posts = []

    def missing(self):
        return None

    def check(self, post):
        pass

    def publish(self, post, state, save):
        self.posts.append(post.video.name)
        return Published(f"id{len(self.posts)}", "https://youtu.be/x")


def test_missed_posts_do_not_go_out_together(db, settings, file_auth, tmp_path, monkeypatch):
    """Five clips were planned for the last five days, and the computer was off all the time."""
    recorder = Recorder()
    monkeypatch.setattr(service, "make_publisher", lambda *a: recorder)
    settings.publishing.mode = "live"
    add_clips(db, file_auth, 5, tmp_path)
    for clip in range(1, 6):
        service.approve(db, settings, clip, "youtube", scheduled_at=time.time() + 60)
        db.run("UPDATE publications SET scheduled_at=? WHERE clip_id=?", time.time() - (6 - clip) * 86400, clip)
    for number in range(1, 6):
        with pytest.raises(RetryLater, match="next free time") as moved:
            service.publish_job(db, settings, number, recorder)
        assert moved.value.delay > 0
    assert recorder.posts == []
    planned = [r["scheduled_at"] for r in db.all("SELECT scheduled_at FROM publications ORDER BY id")]
    assert planned == sorted(planned) and len({datetime.fromtimestamp(t).date() for t in planned}) == 5
    # The time comes: exactly one is posted, the others keep their times.
    db.run("UPDATE publications SET scheduled_at=? WHERE id=1", time.time() - 60)
    service.publish_job(db, settings, 1, recorder)
    assert recorder.posts == ["clip1.mp4"]


def test_missed_posts_through_the_real_job_queue(db, settings, file_auth, tmp_path, monkeypatch):
    settings.publishing.mode = "live"
    add_clips(db, file_auth, 3, tmp_path)
    recorder = Recorder()
    monkeypatch.setattr(service, "make_publisher", lambda *a: recorder)
    for clip in (1, 2, 3):
        service.approve(db, settings, clip, "youtube", scheduled_at=time.time() + 60)
    db.run("UPDATE publications SET scheduled_at=?", time.time() - 3 * 86400)
    db.run("UPDATE jobs SET run_after=?", time.time() - 3 * 86400)
    Pipeline(db, settings).worker().drain()
    assert recorder.posts == []
    jobs = db.all("SELECT * FROM jobs WHERE kind='publish'")
    assert all(j["status"] == "queued" and j["run_after"] > time.time() for j in jobs)
    assert len({round(j["run_after"] / 60) for j in jobs}) == 3


def test_a_little_late_is_still_on_time(db, settings, file_auth, tmp_path, monkeypatch):
    recorder = Recorder()
    monkeypatch.setattr(service, "make_publisher", lambda *a: recorder)
    settings.publishing.mode = "live"
    add_clips(db, file_auth, 2, tmp_path)
    for clip in (1, 2):
        service.approve(db, settings, clip, "youtube", scheduled_at=time.time() + 60)
    db.run("UPDATE publications SET scheduled_at=?", time.time() - 1800)
    service.publish_job(db, settings, 1, recorder)
    with pytest.raises(RetryLater, match="between two posts"):
        service.publish_job(db, settings, 2, recorder)
    assert len(recorder.posts) == 1


def test_schedule_commands(db, home, file_auth, tmp_path, capsys):
    add_clips(db, file_auth, 1, tmp_path)
    assert cli.main(["schedule", "12:30, 18:00"]) == 0
    assert "12:30, 18:00" in capsys.readouterr().out
    assert cli.main(["schedule", "nonsense"]) == 2
    assert cli.main(["approve", "1", "youtube", "--planned"]) == 0
    row = db.one("SELECT * FROM publications")
    assert datetime.fromtimestamp(row["scheduled_at"]).strftime("%H:%M") in ("12:30", "18:00")


# ------------------------------------------------------------------------------------------- 14. watch folder


def settle(db):
    db.run("UPDATE watched_files SET seen_at=seen_at-60")


def test_watch_folder(db, settings, video, tmp_path, monkeypatch):
    folder = tmp_path / "To clip"
    pipeline = Pipeline(db, settings)
    pipeline.tick()  # nothing is watched
    watch.begin(db, settings, f'"{folder}"', "Me", confirmed=True)
    film = folder / "My talk.MP4"
    film.write_bytes(video.read_bytes()[:1000])  # still being copied
    (folder / "notes.txt").write_text("x")
    (folder / "inner").mkdir()
    pipeline.tick()
    settle(db)
    shutil.copy(video, film)
    pipeline.tick()  # it grew, so the waiting starts again
    assert not db.all("SELECT * FROM jobs")
    pipeline.tick()
    assert not db.all("SELECT * FROM jobs")
    settle(db)
    pipeline.tick()
    pipeline.tick()
    assert [j["kind"] for j in db.all("SELECT kind FROM jobs")] == ["import"]
    pipeline.worker().drain()
    source = db.one("SELECT * FROM sources")
    assert source["title"] == "My talk" and source["status"] == "ready"
    assert db.one("SELECT COUNT(*) AS n FROM clips WHERE status='rendered'")["n"] == 1
    assert db.one("SELECT COUNT(*) AS n FROM publications")["n"] == 0  # nothing is approved by itself
    assert film.exists() and "watch folder" in rights.get_active(db, source["authorization_id"])["evidence"]
    shutil.copy(film, folder / "same again.mp4")
    pipeline.tick()
    settle(db)
    pipeline.tick()
    pipeline.worker().drain()
    assert db.one("SELECT COUNT(*) AS n FROM sources")["n"] == 1
    assert db.one("SELECT state FROM watched_files WHERE path LIKE '%same again%'")["state"] == "known"


def test_file_that_is_still_written_is_left_alone(db, settings, video, tmp_path, monkeypatch):
    watch.begin(db, settings, str(tmp_path / "in"), "Me", confirmed=True)
    film = tmp_path / "in" / "a.mp4"
    shutil.copy(video, film)
    watch.look(db)
    settle(db)
    if sys.platform == "win32":  # really locked, the way Explorer does it: others may read, but not write
        import _winapi

        handle = _winapi.CreateFile(str(film), 0x40000000, 1, 0, 3, 0, 0)
        assert watch.look(db) == 0
        _winapi.CloseHandle(handle)
    else:
        with monkeypatch.context() as patch:
            patch.setattr(watch, "_in_use", lambda path: True)
            assert watch.look(db) == 0
    assert watch.look(db) == 1
    with film.open("ab") as file:  # it changes again before its turn
        file.write(b"more")
    Pipeline(db, settings).worker().drain()
    assert not db.all("SELECT * FROM sources")
    assert db.one("SELECT state FROM watched_files")["state"] == "new"
    before = film.read_bytes(), film.stat().st_mtime
    film.chmod(0o444)  # a write-protected file is not "in use"
    watch.look(db)
    settle(db)
    assert watch.look(db) == 1
    Pipeline(db, settings).worker().drain()
    film.chmod(0o644)
    assert db.one("SELECT state FROM watched_files")["state"] == "added"
    assert (film.read_bytes(), film.stat().st_mtime) == before


def test_watching_ends_with_the_permission(db, settings, video, tmp_path):
    chosen = watch.begin(db, settings, str(tmp_path / "in"), "Me", confirmed=True)
    shutil.copy(video, tmp_path / "in" / "a.mp4")
    watch.look(db)
    settle(db)
    assert watch.look(db) == 1
    rights.revoke(db, chosen["authorization_id"])
    assert watch.current(db) is None and watch.look(db) == 0
    Pipeline(db, settings).worker().drain()
    assert not db.all("SELECT * FROM sources")


def test_broken_file_is_reported_and_the_rest_goes_on(db, settings, video, tmp_path):
    watch.begin(db, settings, str(tmp_path / "in"), "Me", confirmed=True)
    (tmp_path / "in" / "broken.mp4").write_bytes(b"not a video")
    shutil.copy(video, tmp_path / "in" / "good.mp4")
    watch.look(db)
    settle(db)
    assert watch.look(db) == 2
    Pipeline(db, settings).worker().drain()
    states = {Path(r["path"]).name: r["state"] for r in db.all("SELECT * FROM watched_files")}
    assert states == {"broken.mp4": "problem", "good.mp4": "added"}
    shutil.rmtree(tmp_path / "in")  # an unplugged drive
    assert watch.look(db) == 0


def test_watch_folder_needs_a_statement_and_a_folder_of_its_own(db, settings, tmp_path):
    with pytest.raises(PermanentError, match="Confirm"):
        watch.begin(db, settings, str(tmp_path / "x"), "Me", confirmed=False)
    with pytest.raises(PermanentError):
        watch.begin(db, settings, str(tmp_path / "x"), " ", confirmed=True)  # whose content?
    for general in (Path.home(), Path.home() / "Downloads", Path(Path.home().anchor), settings.home, "videos", ""):
        with pytest.raises(PermanentError):
            watch.begin(db, settings, str(general), "Me", confirmed=True)
    assert watch.current(db) is None and not db.all("SELECT * FROM authorizations")


def test_watch_folder_in_the_dashboard(db, home, tmp_path, monkeypatch, capsys):
    app = dashboard()
    start = next(b for b in app.button if b.label == "Start watching")
    assert start.disabled
    next(t for t in app.text_input if t.label.startswith("Folder")).set_value(str(tmp_path / "mine"))
    next(t for t in app.text_input if t.key == "watch_holder").set_value("Me")
    app = next(c for c in app.checkbox if c.key == "watch_sure").check().run()
    app = next(b for b in app.button if b.label == "Start watching").click().run()
    assert not app.exception and (tmp_path / "mine").is_dir() and watch.current(db)
    app = next(b for b in app.button if b.label == "Stop watching").click().run()
    assert watch.current(db) is None
    monkeypatch.setattr("sys.stdin", open(os.devnull))
    assert cli.main(["watch", str(tmp_path / "mine"), "--holder", "Me"]) == 1
    assert watch.current(db) is None


# ------------------------------------------------------------------------------------------- 15. weekly review


def tick(app, name, clip):
    next(c for c in app.checkbox if c.key and c.key.startswith(f"week_{name}{clip}_")).check()


def save(app):
    app = next(b for b in app.button if b.label == "Save my decisions").click().run()
    assert not app.exception, app.exception
    return app


def test_weekly_review(db, home, settings, file_auth, tmp_path):
    add_clips(db, file_auth, 12, tmp_path)
    db.run("UPDATE clips SET low_score=1 WHERE id=5")
    app = dashboard()
    assert any("12 clips wait" in m.value for m in app.markdown)
    assert not any(c.value for c in app.checkbox if c.key and c.key.startswith("week_"))
    app = save(app)
    assert not db.all("SELECT * FROM publications")  # no tick, no approval
    tick(app, "yt", 1)
    tick(app, "ig", 1)
    tick(app, "yt", 2)
    tick(app, "no", 3)
    tick(app, "no", 4)
    tick(app, "yt", 4)  # contradictory
    app = save(app)
    posts = db.all("SELECT * FROM publications ORDER BY id")
    assert [(p["clip_id"], p["platform"], p["privacy"]) for p in posts] == [
        (1, "youtube", "private"),
        (2, "youtube", "private"),
    ]
    assert posts[1]["scheduled_at"] > posts[0]["scheduled_at"] > time.time()
    rejected = db.all("SELECT id FROM clips WHERE status='rejected'")
    assert [r["id"] for r in rejected] == [3]
    assert "Clip 4: both approved and rejected" in app.error[0].value
    assert any("To post on Instagram by hand (1)" in s.value for s in app.subheader)
    # The low score needs its own tick.
    app = dashboard()
    tick(app, "yt", 5)
    app = save(app)
    assert "low score" in app.error[0].value
    tick(app, "low", 5)
    save(app)
    assert db.one("SELECT 1 FROM publications WHERE clip_id=5")
    assert any("8 clips wait" in m.value for m in dashboard().markdown)


def test_pages_show_no_programmer_text():
    """Streamlit prints the value of any expression that stands alone on a line, such as `a() if x else b()`."""
    import ast

    tree = ast.parse((Path(cli.__file__).with_name("dashboard.py")).read_text(encoding="utf-8"))
    alone = [n.value for n in ast.walk(tree) if isinstance(n, ast.Expr)]
    assert not [a.lineno for a in alone if not isinstance(a, ast.Call | ast.Constant)]


def test_weekly_review_edits(db, home, file_auth, tmp_path):
    add_clips(db, file_auth, 2, tmp_path)
    app = dashboard()
    next(t for t in app.text_input if t.key == "titleweek1_0").set_value("Better")
    next(t for t in app.text_area if t.key == "wordsweek2_0").set_value("hello dear friend")
    tick(app, "yt", 1)
    tick(app, "yt", 2)
    app = save(app)
    rows = {r["id"]: r for r in db.all("SELECT * FROM clips")}
    assert rows[1]["title"] == "Better" and "dear" in rows[2]["captions"]
    # A video that changes has to be seen again before anyone approves it.
    assert rows[2]["status"] == "proposed" and not db.one("SELECT 1 FROM publications WHERE clip_id=2")
    db.run("UPDATE clips SET status='rendered'")
    assert not any(c.value for c in dashboard().checkbox if c.key and c.key.startswith("week_yt2"))


def test_weekly_review_live_and_public_need_confirmation(db, home, settings, file_auth, tmp_path, monkeypatch):
    from clipagent.publish.youtube import YouTubePublisher

    monkeypatch.setattr(YouTubePublisher, "missing", lambda self: None)
    service.switch_mode(db, settings, "live", confirmed=True)
    add_clips(db, file_auth, 1, tmp_path)
    app = dashboard()
    app = next(r for r in app.radio if r.key == "week_privacy").set_value("public").run()
    tick(app, "yt", 1)
    app = save(app)
    assert any("confirmation" in e.value for e in app.error) and not db.all("SELECT * FROM publications")
    next(c for c in app.checkbox if c.key.startswith("week_live")).check()
    app = save(app)
    assert not db.all("SELECT * FROM publications")  # public needs its own confirmation
    next(c for c in app.checkbox if c.key.startswith("week_live")).check()
    next(c for c in app.checkbox if c.key.startswith("week_all")).check()
    save(app)  # the tick for the clip itself was kept
    row = db.one("SELECT * FROM publications")
    assert (row["mode"], row["privacy"], row["status"]) == ("live", "public", "approved")


def test_instagram_list_forgets_a_changed_video(db, settings, file_auth, tmp_path):
    add_clips(db, file_auth, 2, tmp_path)
    service.choose_by_hand(db, 1)
    service.edit_captions(db, settings, 1, "something else")
    assert db.one("SELECT chosen_by_hand FROM clips WHERE id=1")["chosen_by_hand"] is None
    service.posted_by_hand(db, 2, "instagram", time.time())
    with pytest.raises(DuplicateError):
        service.choose_by_hand(db, 2)


def test_old_database_gets_everything_new(tmp_path, settings, home):
    import sqlite3

    path = settings.home / "clipagent.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    con = sqlite3.connect(path)
    con.executescript((Path(__file__).parent / "samples" / "database_v2.sql").read_text(encoding="utf-8"))
    before = con.execute("SELECT id, title, status FROM clips").fetchall()
    con.close()
    db = Database(path)
    assert [tuple(r) for r in db.all("SELECT id, title, status FROM clips")] == before
    dashboard()
    watch.begin(db, settings, str(tmp_path / "w"), "Me", confirmed=True)
    assert service.next_planned(db, settings) > time.time()
