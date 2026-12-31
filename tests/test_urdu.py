import json
import wave
from types import SimpleNamespace

import numpy as np
import pytest

from clipagent import captions, highlights, metadata, transcribe, urdu
from clipagent.config import HighlightSettings, RenderSettings, TranscribeSettings
from clipagent.transcribe import Word

CFG = HighlightSettings(clips_per_source=2, min_seconds=8, max_seconds=30)
DULL = {
    "urdu": "اور پھر ہم میز کے پاس بیٹھ گئے اور کاغذ ایک طرف رکھ دیے جو کل والے ڈبے میں سے نکلے تھے",
    "roman": "aur phir hum mez ke paas baith gaye aur kaghaz aik taraf rakh diye jo kal wale dabbe mein se nikle thay",
}
DULL["mixed"] = DULL["roman"]
GOOD = {
    "urdu": "کوئی نہیں بتاتا کہ کامیابی کا راز کیا ہے۔ میں نے سب کچھ کھو دیا اور مجھے بہت ڈر لگ رہا تھا۔ لیکن اسی خوف نے میری زندگی بدل دی۔ محنت کرو اور کبھی ہار نہ مانو۔",
    "roman": "Koi nahi batata ke kamyabi ka raaz kya hai. Mainay sab kuch kho diya aur mujhe bohat dar lag raha tha. Lekin usi khauf ne meri zindagi badal di. Mehnat karo aur kabhi haar nahi mano.",
    "mixed": "Koi nahi batata ke success ka secret kya hai. Main ne business mein sab kuch kho diya aur mujhe bohat fear tha. Lekin usi failure ne meri zindagi change my life wali baat kar di. Hard work karo aur kabhi give up mat karo.",
}


def say(text, start, pace=0.4, gap=1.0):
    words = []
    for token in text.split():
        words.append(Word(round(start, 2), round(start + pace - 0.05, 2), token))
        start += pace
    return words, start + gap


def talk(*parts):
    words, at = [], 0.5
    for part in parts:
        new, at = say(part, at)
        words += new
    return words, at


def find(words, duration, cfg=CFG):
    return highlights.find_highlights(words, np.full(int(duration * 10) + 5, -22.0), duration, cfg)


@pytest.mark.parametrize("kind", ["urdu", "roman", "mixed"])
def test_moment_is_found(kind):
    words, duration = talk(DULL[kind], DULL[kind][::-1], GOOD[kind], DULL[kind])
    best = max(find(words, duration), key=lambda c: c.score)
    assert best.text.startswith(GOOD[kind].split()[0]) and best.text.endswith(GOOD[kind].split()[-1])
    assert "nobody-tells-you hook" in best.reasons and "strong claim" in best.reasons
    assert best.category in ("motivation", "business")
    title = metadata.describe(best, "x")["title"]
    assert title == GOOD[kind].split("۔")[0].split(".")[0]


def test_sentences_without_full_stops():
    """Recognised Urdu often has no punctuation. The verb at the end shows where a sentence stops."""
    text = "میں کل بازار گیا تھا وہاں ایک آدمی کھڑا تھا اس نے مجھے ایک عجیب بات بتائی کہ دنیا کا سب سے بڑا راز صبر ہے اور صبر کرنے والا کبھی خالی ہاتھ نہیں جاتا یہ بات میرے دل کو لگی ہے ہم سب کو یہ سوچنا چاہیے"
    words, _ = say(text, 0, pace=0.5)
    parts = highlights.split_sentences(words)
    assert len(parts) >= 2 and all(p.closes for p in parts) and all(p.end - p.start <= 14 for p in parts)


def test_a_breath_does_not_end_an_unmarked_urdu_sentence():
    words, at = say("ہر شخص کو اپنے ملک میں آزادی سے", 0, gap=1.0)
    more, at = say("رہنے کا حق حاصل ہے", at, gap=1.0)
    last, _ = say("تعلیم سب کے لیے مفت ہوگی اور لازمی ہوگی یہ قانون ہے", at)
    first, second, third, *rest = highlights.split_sentences(words + more + last)
    assert not first.closes and not second.opens and second.closes and third.opens
    # "... hogi aur lazmi hogi": two complete statements, although the speaker does not pause between them.
    assert third.closes and [r.text for r in rest] == ["اور لازمی ہوگی یہ قانون ہے"]


def test_words_that_cannot_begin_an_urdu_sentence():
    assert highlights.lexicon.cannot_open("کے") and highlights.lexicon.cannot_open("ka")
    assert highlights.lexicon.cannot_open("کیا", "جا") and not highlights.lexicon.cannot_open("کیا", "آپ")
    assert not highlights.lexicon.cannot_open("میں") and not highlights.lexicon.cannot_open("tomorrow")


def test_unclear_and_weak_urdu_openings_are_recognised():
    for text in ("لیکن یہ بات سچ ہے", "Lekin yeh baat sach hai", "کیونکہ ہم وہاں تھے"):
        assert highlights.Text(text) in highlights.lexicon.WEAK_START
    for text in ("اس نے کہا کہ آؤ", "Unhon ne kaha ke aao yahan"):
        assert highlights.Text(text) in highlights.lexicon.UNCLEAR_START
    assert highlights.Text("کامیابی محنت سے ملتی ہے") not in highlights.lexicon.WEAK_START


@pytest.mark.parametrize(
    "text,category",
    [
        ("پاکستان نے کرکٹ میچ جیت لیا", "sports"),
        ("اپنی صحت کا خیال رکھیں اور نیند پوری کریں", "health"),
        ("Aaj hum online karobar se paisa kamane ki baat karenge", "business"),
        ("آج کل ہر کوئی software اور computer کی بات کرتا ہے", "technology"),
        ("Yeh lateefa sun kar sab ki hansi nikal gayi hai", "comedy"),
        ("ہم کل وہاں گئے تھے", "general"),
    ],
)
def test_categories(text, category):
    assert highlights.classify(text) == category


def test_english_is_not_taken_for_roman_urdu():
    for text in (
        "The main log is to be kept here by the men who hang around",
        "Do you know the way to San Jose or me to come",
    ):
        assert not urdu.is_roman_urdu(text)
    assert urdu.is_roman_urdu("Aaj ka video bohat important hai so please end tak dekhein")


def test_spelling_variants_match():
    for group in (
        "bahut bohat bohot",
        "nahi nahin nai",
        "kyun kyon kiun",
        "zindagi zindagee",
        "aap ap",
        "hain hai hay",
    ):
        assert len({urdu.roman_key(w) for w in group.split()}) == 1, group
    assert urdu.normalize("كامیابي") == urdu.normalize("کامیابی") and urdu.normalize("بَہُت") == "بہت"


def test_roman_captions_and_titles():
    line = "کوئی نہیں بتاتا کہ کامیابی کا راز کیا ہے۔"
    assert " ".join(map(urdu.romanize_word, line.split())) == "koi nahi batata ke kamyabi ka raaz kya hai."
    assert urdu.romanize_word("Success") == "Success" and urdu.romanize_word("۱۲،") == "12,"
    assert urdu.romanize_word("پھول") == "phol"  # by rules: readable, but not perfect (phool)
    clip = highlights.Candidate(0, 20, line, line, 1, "motivation")
    meta = metadata.describe(clip, "", roman=True)
    assert meta["title"] == "Koi nahi batata ke kamyabi ka raaz kya hai" and not urdu.has_urdu(meta["description"])
    words = captions.in_latin_letters(say(line, 0)[0])
    script = captions.build_ass(words, RenderSettings())
    assert not urdu.has_urdu(script) and "\\1c" in script  # word highlighting works again in Latin letters


def test_hashtags_skip_small_words():
    text = "کامیابی کے لیے محنت کرنے کی ضرورت ہے اور محنت کرنے والے لوگوں کو کامیابی کرنے ملتی لوگوں"
    assert set(metadata.keywords(text)) == {"کامیابی", "محنت"}
    roman = metadata.keywords(
        "kamyabi bohat mushkil hai lekin kamyabi milti hai bohat mehnat se aur mehnaat karna nahi nahi"
    )
    assert roman[0] == "kamyabi" and "bohat" not in roman and "nahi" not in roman


# --- speech recognition of long and mislabelled recordings -------------------------------------------------------


class FakeWhisper:
    def __init__(self, detected="en", fail_at=None):
        self.detected, self.fail_at, self.calls, self.lengths = detected, fail_at, [], []

    def detect_language(self, audio):
        """`detected` is a language, or a function that hears one in the samples."""
        return (self.detected(audio) if callable(self.detected) else self.detected), 0.9, []

    def transcribe(self, samples, language=None, **kw):
        self.calls.append(language)

        def segments():
            self.lengths.append(len(samples) / 16000)
            if self.fail_at == len(self.lengths):
                raise RuntimeError("crash")
            yield SimpleNamespace(
                words=[SimpleNamespace(start=i, end=i + 0.5, word=f" w{i}", probability=1) for i in range(30)]
            )

        return segments(), SimpleNamespace(language=language)


@pytest.fixture
def long_wav(tmp_path):
    """Twenty-five minutes of noise with one second of silence every minute."""
    rate, path = 16000, tmp_path / "long.wav"
    minute = np.random.default_rng(0).integers(-3000, 3000, rate * 60).astype(np.int16)
    minute[40 * rate : 41 * rate] = 0
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, rate, 0, "NONE", ""))
        for _ in range(25):
            out.writeframes(minute.tobytes())
    return path


def test_long_recordings_are_split_in_silence(long_wav):
    with wave.open(str(long_wav)) as handle:
        points = [p / 16000 for p in transcribe._cut_points(handle)]
    assert points[0] == 0 and points[-1] == 1500 and len(points) == 4
    assert all(40 <= p % 60 <= 41 for p in points[1:-1])


def test_interrupted_recognition_continues(long_wav, tmp_path, monkeypatch):
    progress = tmp_path / "progress.json"
    first = FakeWhisper("ur", fail_at=2)
    monkeypatch.setattr(transcribe, "_load_whisper", lambda name: first)
    with pytest.raises(transcribe.ClipAgentError):
        transcribe.transcribe(long_wav, TranscribeSettings(), progress=progress)
    assert json.loads(progress.read_text())["done"] == 1
    second = FakeWhisper("fr")
    monkeypatch.setattr(transcribe, "_load_whisper", lambda name: second)
    result = transcribe.transcribe(long_wav, TranscribeSettings(), progress=progress)
    assert len(second.lengths) == 2 and second.calls == ["fr", "fr"] and result.language == "fr"
    assert len(result.words) == 90 and result.words[30].start > 570
    assert all(a.start <= b.start for a, b in zip(result.words, result.words[1:], strict=False))
    # Other settings must not reuse the saved part.
    third = FakeWhisper()
    monkeypatch.setattr(transcribe, "_load_whisper", lambda name: third)
    transcribe.transcribe(long_wav, TranscribeSettings(language="en"), progress=progress)
    assert len(third.lengths) == 3


def pattern(*languages):
    """Half minutes of sound whose loudness tells the pretend recogniser which language it hears."""
    levels = {"en": 0.1, "ur": 0.2, "hi": 0.3, "fr": 0.4, "": 0.0}
    sound = np.concatenate([np.full(30 * 16000, levels[x], dtype=np.float32) for x in languages])
    names = {v: k for k, v in levels.items()}
    return sound, FakeWhisper(lambda audio: names[round(float(np.median(audio)), 1)])


@pytest.mark.parametrize(
    "heard,expected",
    [
        (["en", "ur", "ur", "ur"], [(0, 120, "ur")]),  # a short English greeting does not decide
        (["ur", "hi", "ur", "", "hi"], [(0, 150, "ur")]),
        (["en", "en", "en", "ur", "hi"], [(0, 90, "en"), (90, 150, "ur")]),  # changes between longer passages
        (["en", "fr", "en"], [(0, 90, "en")]),  # one odd half minute is a mistake
        (["", ""], [(0, 60, "xx")]),
    ],
)
def test_language_is_checked_all_along(heard, expected):
    sound, model = pattern(*heard)
    runs = transcribe._language_runs(sound, model, True, "xx")
    assert [r[2] for r in runs] == [e[2] for e in expected] and runs[0][0] == 0 and runs[-1][1] == len(sound)
    for (_, end, _), (_, wanted, _) in zip(runs, expected, strict=True):
        assert abs(end / 16000 - wanted) <= 3
    assert all(a[1] == b[0] for a, b in zip(runs, runs[1:], strict=False))


def test_guessed_words_lose_against_clear_ones():
    words, duration = talk(GOOD["roman"], DULL["roman"], GOOD["roman"].replace("kamyabi", "zindagi"))
    unsure = [Word(w.start, w.end, w.text, 0.35 if w.start < duration / 2 else 0.95) for w in words]
    best = max(find(unsure, duration), key=lambda c: c.score)
    assert best.start > duration / 2 and not any("unclear" in r for r in best.reasons)


@pytest.mark.parametrize("available", [True, False])
def test_better_model_for_urdu(tmp_path, monkeypatch, available):
    path = tmp_path / "a.wav"
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(np.random.default_rng(0).integers(-3000, 3000, 80000).astype(np.int16).tobytes())
    models = {"base": FakeWhisper("ur"), "large-v3-turbo": FakeWhisper()}

    def load(name):
        if name != "base" and not available:
            raise OSError("offline")
        return models[name]

    monkeypatch.setattr(transcribe, "_load_whisper", load)
    result = transcribe.transcribe(path, TranscribeSettings())
    used = "large-v3-turbo" if available else "base"
    assert result.backend == f"whisper-{used}" and result.language == "ur" and len(models[used].lengths) == 1
    models["base"].detected = "en"
    assert transcribe.transcribe(path, TranscribeSettings()).backend == "whisper-base"


@pytest.mark.parametrize("setting,language", [(True, "ur"), (False, "hi")])
def test_urdu_heard_as_hindi(tmp_path, monkeypatch, setting, language):
    path = tmp_path / "a.wav"
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(np.random.default_rng(0).integers(-3000, 3000, 80000).astype(np.int16).tobytes())
    model = FakeWhisper("hi")
    monkeypatch.setattr(transcribe, "_load_whisper", lambda name: model)
    result = transcribe.transcribe(path, TranscribeSettings(hindi_as_urdu=setting))
    assert result.language == language and len(model.lengths) == 1  # recognised once, not twice
