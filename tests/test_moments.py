"""When no moment is good enough: honest reasons, low-score clips for review, and searching again."""

import json
import re

import numpy as np
import pytest
from conftest import make_video

from clipagent import highlights, ingest
from clipagent.config import HighlightSettings
from clipagent.errors import PermanentError
from clipagent.explain import explain_search
from clipagent.pipeline import Pipeline
from clipagent.publish import service
from clipagent.transcribe import Word

# The same talk four times. Nothing in it depends on the language.
TALK = [
    ("Today I want to tell you about my first shop.", "آج میں آپ کو اپنی پہلی دکان کے بارے میں بتانا چاہتا ہوں۔", "Aaj main aap ko apni pehli dukan ke bare mein batana chahta hoon."),
    ("I opened it in 2015 with very little money.", "میں نے اسے 2015 میں بہت کم پیسوں سے کھولا تھا۔", "Main ne isay 2015 mein bohat kam paison se khola tha."),
    ("In the first month not a single customer came.", "پہلے مہینے ایک بھی گاہک نہیں آیا تھا۔", "Pehle mahine aik bhi gahak nahi aya tha."),
    ("My brother said that I should close it.", "میرے بھائی نے کہا کہ مجھے اسے بند کر دینا چاہیے۔", "Mere bhai ne kaha ke mujhe isay band kar dena chahiye."),
    ("But I went to every house in the street and asked people what they need.", "لیکن میں گلی کے ہر گھر گیا اور لوگوں سے پوچھا کہ انہیں کیا چاہیے۔", "Lekin main gali ke har ghar gaya aur logon se poocha ke unhein kya chahiye."),
    ("The biggest mistake is to sell what you like yourself.", "سب سے بڑی غلطی یہ ہے کہ آپ وہ بیچیں جو آپ کو خود پسند ہے۔", "Sab se bari ghalti yeh hai ke aap woh bechein jo aap ko khud pasand hai."),
    ("People wanted fresh bread early in the morning.", "لوگوں کو صبح سویرے تازہ روٹی چاہیے تھی۔", "Logon ko subah sawere taza roti chahiye thi."),
    ("So I started to open at five o'clock.", "اس لیے میں نے پانچ بجے دکان کھولنا شروع کر دی۔", "Is liye main ne paanch baje dukan kholna shuru kar di."),
    ("After three months I had 200 customers a day.", "تین مہینے بعد میرے پاس روزانہ 200 گاہک آتے تھے۔", "Teen mahine baad mere paas rozana 200 gahak aate thay."),
    ("My father cried with joy when he saw it.", "میرے والد یہ دیکھ کر خوشی سے رو پڑے تھے۔", "Mere walid yeh dekh kar khushi se ro paray thay."),
    ("Today we have four shops and thirty people work with us.", "آج ہماری چار دکانیں ہیں اور تیس لوگ ہمارے ساتھ کام کرتے ہیں۔", "Aaj hamari chaar dukanein hain aur tees log hamare sath kaam karte hain."),
    ("Always listen to your customers first.", "ہمیشہ پہلے اپنے گاہکوں کی بات سنیں۔", "Hamesha pehle apne gahakon ki baat sunein."),
]  # fmt: skip
VERSIONS = {
    "english": [t[0] for t in TALK],
    "urdu": [t[1] for t in TALK],
    "roman": [t[2] for t in TALK],
    "mixed": [t[i % 2] for i, t in enumerate(TALK)],
}


def speak(sentences, stops=True, pause=0.35, repeat=1):
    """Every sentence takes as long as in the other languages: only the words differ."""
    words, at = [], 0.0
    for sentence in sentences * repeat:
        parts = sentence.split()
        step = 0.36 * len(TALK[sentences.index(sentence)][0].split()) / len(parts)
        for part in parts:
            text = part if stops else re.sub(r"[.,۔؟?]", "", part)
            words.append(Word(round(at, 2), round(at + step * 0.95, 2), text, 0.95))
            at += step
        at += pause
    return words, at


def best(words, seconds):
    levels = np.full(int(seconds * 10) + 5, -25.0)
    report = highlights.search(words, levels, seconds, HighlightSettings())
    return report.chosen, report.summary["best"][0]["score"]


@pytest.mark.parametrize("stops", [True, False], ids=["full stops", "no full stops"])
def test_the_language_does_not_decide_the_score(stops):
    scores = {}
    for name, sentences in VERSIONS.items():
        chosen, scores[name] = best(*speak(sentences, stops))
        assert chosen, name
    assert max(scores.values()) - min(scores.values()) < 0.1, scores


@pytest.mark.parametrize("name", VERSIONS)
def test_a_missing_full_stop_costs_little(name):
    with_stops, without = (best(*speak(VERSIONS[name], stops))[1] for stops in (True, False))
    assert without > with_stops - 0.12


@pytest.mark.parametrize("name", VERSIONS)
def test_a_short_video_is_not_punished_for_being_short(name):
    chosen, short = best(*speak(VERSIONS[name][5:]))
    assert chosen and short > best(*speak(VERSIONS[name], repeat=3))[1] - 0.2


def test_half_sentences_are_still_avoided():
    """Being fair to missing full stops must not mean cutting anywhere."""
    for name in ("english", "urdu", "roman"):
        sentences = VERSIONS[name]
        last = {re.sub(r"[.,۔؟?]", "", s.split()[-1]) for s in sentences}
        words, seconds = speak(sentences, stops=False, pause=0.7)
        for clip in best(words, seconds)[0]:
            assert clip.text.split()[-1] in last, (name, clip.text)


def subtitles(path, lines, seconds=4, gap=1.5):
    def at(t):
        return f"00:{int(t // 60):02}:{t % 60:06.3f}".replace(".", ",")

    path.write_text(
        "".join(
            f"{i + 1}\n{at(i * seconds)} --> {at((i + 1) * seconds - gap)}\n{line}\n\n"
            for i, line in enumerate(lines)
        ),
        encoding="utf-8",
    )


# Complete sentences that say nothing: below the minimum, but fit to be shown to a person.
DULL = [
    "We turned left near the old wall.",
    "Then we walked along the path for a while.",
    "It was a grey day and the grass was wet.",
    "The gate was made of wood.",
    "Later we sat on a bench.",
    "A bus went past on the other side.",
    "We went back along the same path.",
    "The kettle was already on the table.",
]


@pytest.fixture
def dull(db, settings, file_auth, tmp_path):
    video = make_video(tmp_path / "dull.mp4", seconds=33)
    subtitles(video.with_suffix(".srt"), DULL)
    settings.highlights.min_score = 0.6
    source = ingest.add_file(db, settings, video, file_auth)
    pipeline = Pipeline(db, settings)
    pipeline.worker().drain()
    return pipeline, source


def test_low_score_clips_are_offered_and_explained(db, settings, dull):
    clips = db.all("SELECT * FROM clips")
    assert 1 <= len(clips) <= 3
    assert all(c["low_score"] == 1 and c["status"] == "rendered" and c["score"] < 0.6 for c in clips)
    source = db.one("SELECT * FROM sources")
    summary = json.loads(source["analysis"])
    what, todo = explain_search(summary)
    assert f"{summary['best'][0]['score']:.2f}" in what and "0.60" in what and "Low score" in todo
    assert summary["best"][0]["weak"]


def test_low_score_clips_are_for_review_only(db, settings, dull):
    clip = db.one("SELECT * FROM clips")["id"]
    for platform in service.PLATFORMS:
        with pytest.raises(PermanentError, match="review only"):
            service.approve(db, settings, clip, platform)
    service.accept_low_score(db, clip)
    service.approve(db, settings, clip, "youtube")
    with pytest.raises(PermanentError):
        service.accept_low_score(db, clip)


def test_analysing_again_reuses_the_transcript_and_repeats_nothing(db, settings, dull, monkeypatch):
    pipeline, source = dull
    monkeypatch.setattr("clipagent.pipeline.transcribe", lambda *a: pytest.fail("transcribed again"))
    before = [tuple(r) for r in db.all("SELECT id, start, end, title, path FROM clips")]
    for _ in range(2):
        pipeline.analyse_again(source)
        with pytest.raises(PermanentError, match="worked on"):
            pipeline.analyse_again(source)
        pipeline.worker().drain()
        assert [tuple(r) for r in db.all("SELECT id, start, end, title, path FROM clips")] == before
    assert db.one("SELECT status FROM sources")["status"] == "ready"
    settings.highlights.min_score = 0.05  # now the same moments are good enough
    pipeline.analyse_again(source)
    pipeline.worker().drain()
    clips = db.all("SELECT * FROM clips ORDER BY start")
    assert any(c["low_score"] == 0 for c in clips)
    for a, b in zip(clips, clips[1:], strict=False):
        assert b["start"] >= a["end"] - 1.0


def test_analysing_again_respects_decisions(db, settings, dull):
    pipeline, source = dull
    for clip in db.all("SELECT id FROM clips"):
        service.reject(db, clip["id"])
    settings.highlights.min_score = 0.05
    pipeline.analyse_again(source)
    pipeline.worker().drain()
    rejected = db.all("SELECT * FROM clips WHERE status='rejected'")
    for new in db.all("SELECT * FROM clips WHERE status='rendered'"):
        assert all(highlights.shared((new["start"], new["end"]), (r["start"], r["end"])) <= 1 for r in rejected)


def test_analysing_again_needs_the_video_and_transcript(db, settings, dull, file_auth, video):
    pipeline, source = dull
    other = ingest.add_file(db, settings, video, file_auth)
    with pytest.raises(PermanentError, match="not been transcribed"):
        pipeline.analyse_again(other)
    from pathlib import Path

    Path(db.one("SELECT path FROM sources WHERE id=?", source)["path"]).unlink()
    with pytest.raises(PermanentError, match="cleaned up"):
        pipeline.analyse_again(source)


@pytest.mark.parametrize("why", ["no_speech", "no_length", "unclear", "incomplete", "weak"])
def test_every_reason_has_words(why):
    summary = {"why": why, "words": 437, "min_score": 0.35, "found": 0, "low": 0, "best": []}
    what, todo = explain_search(summary)
    assert "437" in what and todo
    assert explain_search(None)[1]
