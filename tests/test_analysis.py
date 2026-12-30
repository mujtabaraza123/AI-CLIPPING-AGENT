import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import numpy as np
import pytest

from clipagent import highlights, media, metadata, transcribe
from clipagent.config import HighlightSettings, TranscribeSettings
from clipagent.errors import PermanentError, RetryLater
from clipagent.transcribe import Transcript, Word

SRT = """1\r\n00:00:01,000 --> 00:00:03,000\r\n<i>Hello there</i> world\r\n\r\n2\r\n00:01:00,5 --> 00:01:01,000\r\n{\\an8}Tom &amp; Jerry\r\n"""


def test_subtitles():
    words = transcribe.parse_subtitles("\ufeff" + SRT)
    assert [w.text for w in words] == ["Hello", "there", "world", "Tom", "&", "Jerry"]
    assert words[0].start == 1 and words[2].end == pytest.approx(3) and words[3].start == 60.5
    vtt = "WEBVTT\n\nNOTE x\n\n00:01.000 --> 00:02.000 align:start\nhi\n"
    assert transcribe.parse_subtitles(vtt) == [Word(1.0, 2.0, "hi")]
    assert transcribe.parse_subtitles("garbage") == []


def test_transcript_round_trip():
    t = Transcript("x", "ur", [Word(0, 1.5, "سلام", 0.9)])
    assert Transcript.loads("x", "ur", t.dumps()) == t


@pytest.fixture(scope="session")
def speech(tmp_path_factory):
    out = tmp_path_factory.mktemp("speech") / "s.wav"
    result = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "flite=text='you will fail many times before you win':voice=slt",
            "-af",
            "adelay=2000,apad=pad_dur=1",
            "-ar",
            "16000",
            "-ac",
            "1",
            str(out),
        ],
        capture_output=True,
    )
    if result.returncode:
        pytest.skip("this FFmpeg has no speech synthesizer")
    return out


def offline(name):
    raise OSError("cannot reach the hub")


def test_offline_english_uses_real_pocketsphinx(monkeypatch, speech):
    monkeypatch.setattr(transcribe, "_load_whisper", offline)
    result = transcribe.transcribe(speech, TranscribeSettings(language="en"))
    text = " ".join(w.text for w in result.words)
    assert result.backend == "pocketsphinx" and "you will fail many times before you" in text
    assert 1.8 < result.words[0].start < 2.6
    assert all(a.end <= b.start + 0.02 for a, b in zip(result.words, result.words[1:], strict=False))


def test_offline_other_language_waits(monkeypatch, tmp_path):
    monkeypatch.setattr(transcribe, "_load_whisper", offline)
    for cfg in (
        TranscribeSettings(),
        TranscribeSettings(language="ur"),
        TranscribeSettings(backend="whisper", language="en"),
    ):
        with pytest.raises(RetryLater):
            transcribe.transcribe(tmp_path / "x.wav", cfg)
    with pytest.raises(PermanentError):
        transcribe.transcribe(tmp_path / "x.wav", TranscribeSettings(backend="pocketsphinx"))


def test_unknown_whisper_model_is_permanent(tmp_path):
    with pytest.raises(PermanentError, match="Invalid model size"):
        transcribe.transcribe(tmp_path / "x.wav", TranscribeSettings(whisper_model="nope"))


def test_whisper_adapter(monkeypatch, speech):
    class Model:
        def detect_language(self, audio):
            assert audio.dtype == np.float32
            return "en", 0.9, []

        def transcribe(self, samples, **kw):
            assert samples.dtype == np.float32 and samples.ndim == 1 and 0.05 < abs(samples).max() <= 1
            assert kw["word_timestamps"] and kw["language"] == "en"
            words = [
                SimpleNamespace(start=0.0, end=0.5, word=" Hi", probability=0.9),
                SimpleNamespace(start=1, end=1, word=" ", probability=1),
            ]
            return iter([SimpleNamespace(words=words), SimpleNamespace(words=None)]), SimpleNamespace(
                language="en"
            )

    monkeypatch.setattr(transcribe, "_load_whisper", lambda name: Model())
    result = transcribe.transcribe(speech, TranscribeSettings())
    assert result == Transcript("whisper-base", "en", [Word(0.0, 0.5, "Hi", 0.9)])


@pytest.mark.skipif(not os.environ.get("CLIPAGENT_TEST_WHISPER"), reason="set CLIPAGENT_TEST_WHISPER=1 (downloads a model)")
def test_real_whisper(speech):
    result = transcribe.transcribe(speech, TranscribeSettings())
    assert result.backend == "whisper-base" and result.language == "en"
    assert "you will fail many times before you" in " ".join(w.text for w in result.words).lower()
    assert 1.5 < result.words[0].start < 2.6


def say(text, start, pace=0.35, gap=0.8):
    words = []
    for token in text.split():
        words.append(Word(round(start, 2), round(start + pace - 0.05, 2), token))
        start += pace
    return words, start + gap


DULL = "So the meeting is on the calendar and we will go through the agenda items in the usual order as planned."
HOOK = (
    "Nobody tells you the truth about success. You will fail a hundred times before you win. I lost everything, "
    "and I was afraid, but that fear was powerful. Never stop believing in your dream because it can change your life."
)
TECH = (
    "What if a computer could write code for you? Imagine software and robots that learn. The algorithm is insane "
    "and it is actually changing everything about artificial intelligence and data on the internet today."
)


def script(*parts):
    words, at = [], 0.5
    for part in parts:
        new, at = say(part, at)
        words += new
    return words, at + 1


def flat(duration):
    return np.full(int(duration * 10), -22.0) + np.random.default_rng(0).normal(0, 2, int(duration * 10))


CFG = HighlightSettings(clips_per_source=2, min_seconds=10, max_seconds=25)


def test_interesting_parts_win():
    words, duration = script(DULL, DULL, HOOK, DULL, DULL, TECH, DULL, DULL)
    picks = highlights.find_highlights(words, flat(duration), duration, CFG)
    assert [p.category for p in picks] == ["motivation", "technology"]
    assert picks[0].hook.startswith("Nobody tells you") and picks[1].hook.startswith("What if")
    assert not highlights.overlaps(*picks)
    for p in picks:
        assert 10 <= p.end - p.start <= 25 and p.reasons
        assert all(w.end <= p.start + 0.01 or w.start >= p.start - 0.01 for w in words)  # no word is cut


def test_louder_delivery_scores_higher():
    words, duration = script(DULL, DULL, DULL, DULL, DULL, DULL)
    levels = flat(duration)
    third = int(len(levels) / 3)
    levels[third : 2 * third] += 8
    pick = highlights.find_highlights(
        words, levels, duration, HighlightSettings(clips_per_source=1, min_seconds=8, max_seconds=16, min_score=0)
    )[0]
    assert pick.start >= duration / 3 - 8 and pick.end <= 2 * duration / 3 + 8


def test_boring_video_gives_no_clips():
    words, duration = script(DULL, DULL)
    assert highlights.find_highlights(words, flat(duration), duration, CFG) == []


def test_wordless_and_silent_video():
    levels = np.full(1200, -30.0)
    levels[600:900] = -10
    pick = highlights.find_highlights([], levels, 120, HighlightSettings(clips_per_source=1))[0]
    assert pick.category == "visual" and (pick.start, pick.end) == (60, 90)
    for p in highlights.find_highlights([], np.full(200, -80.0), 20, HighlightSettings()):
        assert p.end <= 20


def test_long_transcript_is_fast():
    import time

    # Every paragraph has its own words: repeated ones are rightly dropped (see the next test).
    rng = np.random.default_rng(1)
    names = ["".join(rng.choice(list("bdklmnrst"), 3)) for _ in range(5000)]

    def varied(text):
        return " ".join(w if i % 3 else f"{w.rstrip('.?,')} {rng.choice(names)}" + w[-1:] * (w[-1] in ".?,") for i, w in enumerate(text.split()))

    words, duration = script(*[varied(t) for t in [HOOK, DULL, TECH, DULL] * 150])
    started = time.time()
    assert (
        duration > 6000
        and len(highlights.find_highlights(words, flat(duration), duration, HighlightSettings())) == 5
    )
    assert time.time() - started < 20


def test_repeated_passage_is_clipped_once():
    words, duration = script(HOOK, DULL, TECH, DULL, HOOK, DULL, HOOK)
    found = highlights.find_highlights(words, flat(duration), duration, HighlightSettings(min_seconds=10, max_seconds=30))
    assert sum("fail a hundred times" in c.text for c in found) == 1


def test_sentences_are_not_cut_in_the_middle():
    long = "I remember that I went to see General Robert E. Lee, " + "who was a kind and patient man " * 6 + "and he said to me, "
    words, at = say(long, 0.5)
    more, _ = say("Never give up. That was all.", at)
    parts = highlights.split_sentences(words + more)
    assert not any(p.text.endswith("Robert E.") for p in parts)
    assert parts[0].opens and not parts[0].closes and not parts[1].opens
    said = next(i for i, p in enumerate(parts) if p.text.endswith("said to me,"))
    assert not parts[said].closes and not parts[said + 1].opens  # a breath after a comma
    assert parts[-1].opens and parts[-1].closes and parts[-1].text == "That was all."


def test_openings_without_context_lose():
    clear = "Nobody tells you the truth about money. I lost everything and I was afraid but that fear made me strong and careful. That is how it changed my life."
    for bad in ("And nobody", "He says nobody"):
        words, duration = script(DULL, clear.replace("Nobody", bad, 1), DULL, clear.replace("money", "health").replace("lost", "won"), DULL)
        best = max(highlights.find_highlights(words, flat(duration), duration, CFG), key=lambda c: c.score)
        assert best.text.startswith("Nobody")


def test_one_ambiguous_word_is_no_topic():
    assert highlights.classify("We put the game on the table and went home") == "general"
    assert highlights.classify("The cricket team won the game") == "sports"
    assert highlights.classify("Ai Weiwei went home") == "general" and highlights.classify("This AI writes") == "technology"


def test_cuts_land_in_silence():
    words, duration = script(DULL, HOOK, DULL)
    levels = np.full(int(duration * 10) + 10, -60.0)
    for w in words:  # the voice really starts and ends a little outside the recognised times
        levels[int(w.start * 10 - 1) : int(w.end * 10 + 2)] = -20
    clip = max(highlights.find_highlights(words, levels, duration, CFG), key=lambda c: c.score)
    assert levels[int(clip.start * 10)] == -60 and levels[int(clip.end * 10)] == -60


def test_titles():
    def title(hook):
        clip = highlights.Candidate(0, 20, hook, hook, 1, "general")
        return metadata.describe(clip, "")["title"]

    assert title("And now you know the truth.") == "Now you know the truth"
    assert title("A gentleman over there will get up and say, we do not have any great men in the city of Philadelphia") == "A gentleman over there will get up and say"
    assert title("word " * 15 + "of the in " + "tail " * 9).endswith("word\u2026")


def test_whisper_hyphens():
    words = [Word(0, 1, "thirty"), Word(1, 2, "-eight"), Word(5, 6, "-five"), Word(6, 7, "-")]
    assert [w.text for w in transcribe._join_hyphens(words)] == ["thirty-eight", "-five", "-"]


def test_non_latin_sentences_split():
    words = [Word(0, 1, "کیا؟"), Word(1, 2, "ہاں۔"), Word(2, 3, "ठीक।"), Word(3, 4, "ok")]
    assert len(highlights.split_sentences(words)) == 4


@pytest.fixture
def ollama():
    replies = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            body = json.dumps({"response": replies[0]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield replies, f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def test_ollama_refines_but_cannot_break(ollama):
    replies, url = ollama
    words, duration = script(DULL, HOOK, DULL, TECH, DULL)
    cfg = HighlightSettings(clips_per_source=1, min_seconds=10, max_seconds=25, ollama_url=url)
    base = highlights.find_highlights(words, flat(duration), duration, CFG)
    replies.append(
        json.dumps(
            {
                "clips": [
                    {"id": 0, "score": 0},
                    {"id": 1, "score": 10, "title": "Robots <b>"},
                    {"id": 99, "score": 10},
                ]
            }
        )
    )
    pick = highlights.find_highlights(words, flat(duration), duration, cfg)[0]
    assert pick.title == "Robots <b>" and pick.start != base[0].start
    assert metadata.describe(pick, "S")["title"] == "Robots b"
    for bad in ("not json", "{}", '{"clips": [{"id": "x"}]}', '{"clips": 3}', "[]"):
        replies[0] = bad
        assert highlights.find_highlights(words, flat(duration), duration, cfg)[0].start == base[0].start


def test_metadata():
    words, duration = script(HOOK)
    pick = highlights.find_highlights(words, flat(duration), duration, CFG)[0]
    meta = metadata.describe(pick, "My <Talk>")
    assert meta["title"].startswith("Nobody tells you the truth about success")
    assert len(meta["title"]) <= metadata.TITLE_LIMIT
    assert "From: My Talk" in meta["description"]
    assert "#motivation" in meta["hashtags"].split()


def test_loudness_curve(speech):
    levels = media.loudness_curve(speech)
    assert levels[:15].max() < -60 < -40 < levels[20:40].max()
