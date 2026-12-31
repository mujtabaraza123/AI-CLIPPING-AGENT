"""Speech to words with timestamps.

Order of preference in `auto` mode:
  1. a subtitle file supplied with the video,
  2. Whisper through faster-whisper (best quality; downloads its free model once),
  3. PocketSphinx (its small English model ships with the package, so it works fully offline, but it makes
     many more mistakes). Used only when the language is set to English, because it would turn any other
     language into nonsense.
"""

from __future__ import annotations

import html
import json
import logging
import re
import wave
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from .config import TranscribeSettings
from .errors import ClipAgentError, PermanentError, RetryLater

log = logging.getLogger("clipagent.transcribe")


PART_SECONDS = 600
RATE = 16_000


@dataclass(frozen=True)
class Word:
    start: float
    end: float
    text: str
    prob: float = 1.0


@dataclass(frozen=True)
class Transcript:
    backend: str
    language: str
    words: list[Word]

    def dumps(self) -> str:
        return json.dumps([list(asdict(w).values()) for w in self.words], ensure_ascii=False)

    @classmethod
    def loads(cls, backend: str, language: str, words: str) -> Transcript:
        return cls(backend, language, [Word(*item) for item in json.loads(words)])


_TIME = r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})"
_CUE = re.compile(rf"{_TIME}\s*-->\s*{_TIME}")


def _seconds(hours: str | None, minutes: str, seconds: str, millis: str) -> float:
    return int(hours or 0) * 3600 + int(minutes) * 60 + int(seconds) + int(millis.ljust(3, "0")) / 1000


def parse_subtitles(text: str) -> list[Word]:
    """Read SRT or WebVTT. Time inside a cue is shared between its words by their length."""
    words: list[Word] = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n").replace("\ufeff", "")):
        lines = block.strip().split("\n")
        at = next((i for i, line in enumerate(lines) if _CUE.search(line)), None)
        if at is None:
            continue
        parts = _CUE.search(lines[at]).groups()
        start, end = _seconds(*parts[:4]), _seconds(*parts[4:])
        body = html.unescape(re.sub(r"<[^>]*>|\{\\[^}]*\}", "", " ".join(lines[at + 1 :])))
        tokens = body.split()
        if not tokens or end <= start:
            continue
        per_char = (end - start) / sum(len(t) + 1 for t in tokens)
        cursor = start
        for token in tokens:
            length = (len(token) + 1) * per_char
            words.append(Word(round(cursor, 3), round(cursor + length, 3), token))
            cursor += length
    return sorted(words, key=lambda w: w.start)


def _join_hyphens(words: list[Word]) -> list[Word]:
    """Whisper returns "thirty-eight" as "thirty" and "-eight"."""
    joined: list[Word] = []
    for word in words:
        if joined and re.match(r"-\w", word.text) and word.start - joined[-1].end < 0.3:
            last = joined.pop()
            word = Word(last.start, word.end, last.text + word.text, min(last.prob, word.prob))
        joined.append(word)
    return joined


def _load_whisper(name: str):
    from faster_whisper import WhisperModel

    from .models import fetch

    fetch(name, log.info)
    return WhisperModel(name, device="cpu", compute_type="int8")


def _cut_points(handle: wave.Wave_read) -> list[int]:
    """Frame numbers that divide a recording into parts of about PART_SECONDS, each cut at a quiet moment.

    One long piece would need over a gigabyte per half hour, and a crash would lose all of it.
    """
    rate, total = handle.getframerate(), handle.getnframes()
    points = [0]
    while total - points[-1] > (PART_SECONDS + 60) * rate:
        begin = points[-1] + (PART_SECONDS - 30) * rate
        handle.setpos(begin)
        sound = np.frombuffer(handle.readframes(30 * rate), dtype=np.int16).astype(np.float32)
        step = rate // 5
        loudness = (sound[: len(sound) // step * step].reshape(-1, step) ** 2).mean(axis=1)
        points.append(begin + int(np.argmin(loudness)) * step + step // 2)
    return [*points, total]


class _Models:
    """The usual model, and the larger one for Urdu, loaded when Urdu is first heard.

    Measured on real Urdu recordings, `base` gets about half of the words wrong and `large-v3-turbo` a fifth.
    """

    def __init__(self, settings: TranscribeSettings, model):
        self.settings, self.model, self.urdu = settings, model, None
        self.name = Path(settings.whisper_model).name

    def use(self, language: str | None):
        wanted = self.settings.urdu_model
        if language != "ur" or wanted in ("", self.settings.whisper_model):
            return self.model
        if self.urdu is None:
            try:
                self.urdu = _load_whisper(wanted)
                self.name = Path(wanted).name
            except Exception as exc:  # the hub client raises many unrelated types when offline
                self.urdu = self.model
                log.warning(
                    "The better Urdu model %s could not be loaded (%s: %s). Using %s: expect more mistakes.",
                    wanted,
                    type(exc).__name__,
                    str(exc)[:200],
                    self.name,
                )
        return self.urdu


def _change_point(samples: np.ndarray, near: int, before: str, after: str, listen) -> int:
    """Where one language gives way to the other: to ten seconds by listening, then at the quietest moment."""
    step = 10 * RATE
    marks = [near + k * step for k in (-2, -1, 0, 1, 2)]
    pieces = [listen(a, b)[0] for a, b in zip(marks, marks[1:], strict=False)]
    mistakes = [pieces[:k].count(after) + pieces[k:].count(before) for k in range(5)]
    best = min(range(5), key=lambda k: (mistakes[k], abs(k - 2)))
    low = max(0, marks[best] - 3 * RATE)
    part = samples[low : marks[best] + 3 * RATE]
    short = RATE // 5
    loudness = (part[: len(part) // short * short].reshape(-1, short) ** 2).mean(axis=1)
    return low + int(np.argmin(loudness)) * short + short // 2


def _language_runs(samples: np.ndarray, model, hindi_as_urdu: bool, usual: str) -> list[tuple[int, int, str]]:
    """Which language is spoken where, as (first sample, last sample, language).

    One look at the beginning is not enough: an English greeting would turn an Urdu talk into nonsense. So every
    half minute is checked. A language needs one main share, or a whole minute in a row, to be believed.
    """
    window = 30 * RATE

    def listen(begin: int, end: int) -> tuple[str, float]:
        piece = samples[max(0, begin) : end]
        if len(piece) < 3 * RATE or np.abs(piece).max() < 0.01:
            return "", 0.0
        language, sure, _ = model.detect_language(audio=piece)
        return ("ur" if language == "hi" and hindi_as_urdu else language), sure

    heard = [listen(at, at + window) for at in range(0, len(samples), window)]
    weight: dict[str, float] = {}
    for language, sure in heard:
        if language:
            weight[language] = weight.get(language, 0) + sure
    if not weight:
        return [(0, len(samples), usual)]
    main = max(weight, key=lambda name: weight[name])
    believed = [
        (
            language
            if language
            and any(
                0 <= n < len(heard) and heard[n][0] == language and min(sure, heard[n][1]) >= 0.6
                for n in (k - 1, k + 1)
            )
            else main
        )
        for k, (language, sure) in enumerate(heard)
    ]
    runs: list[tuple[int, int, str]] = []
    for k, language in enumerate(believed):
        begin, end = k * window, min((k + 1) * window, len(samples))
        if runs and runs[-1][2] == language:
            runs[-1] = (runs[-1][0], end, language)
        elif runs:
            cut = _change_point(samples, begin, runs[-1][2], language, listen)
            runs[-1] = (runs[-1][0], cut, runs[-1][2])
            runs.append((cut, end, language))
        else:
            runs.append((begin, end, language))
    return runs


def _recognise(samples: np.ndarray, model, language: str | None) -> list[Word]:
    # The samples are passed directly. Given a path, faster-whisper decodes it with PyAV, whose newer versions
    # it does not support, and the file already has the right format.
    segments, _ = model.transcribe(
        samples,
        language=language or None,
        word_timestamps=True,
        vad_filter=True,
        condition_on_previous_text=False,
    )
    return _join_hyphens(
        [
            Word(round(w.start, 3), round(w.end, 3), w.word.strip(), round(w.probability, 3))
            for segment in segments
            for w in segment.words or []
            if w.word.strip()
        ]
    )


def _whisper(wav: Path, settings: TranscribeSettings, model, progress: Path | None = None) -> Transcript:
    models = _Models(settings, model)
    with wave.open(str(wav)) as handle:
        points = _cut_points(handle)
        run = [settings.whisper_model, settings.urdu_model, settings.language, settings.hindi_as_urdu, points]
        done = 0
        words: list[Word] = []
        spoken: dict[str, int] = {}  # words per language
        if progress and progress.exists():
            try:
                saved = json.loads(progress.read_text(encoding="utf-8"))
                if saved["run"] == run:
                    done, spoken = saved["done"], saved["spoken"]
                    words = [Word(*w) for w in saved["words"]]
                    log.info("Continuing speech recognition at part %d of %d", done + 1, len(points) - 1)
            except (ValueError, KeyError, TypeError):
                log.warning("Ignoring unreadable progress file %s", progress.name)
        for part in range(done, len(points) - 1):
            handle.setpos(points[part])
            data = handle.readframes(points[part + 1] - points[part])
            samples = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768
            if settings.language:
                runs = [(0, len(samples), settings.language)]
            else:
                usual = max(spoken, key=lambda name: spoken[name], default="")
                runs = _language_runs(samples, model, settings.hindi_as_urdu, usual)
            for begin, end, language in runs:
                found = _recognise(samples[begin:end], models.use(language), language)
                offset = (points[part] + begin) / RATE
                words += [
                    Word(round(w.start + offset, 3), round(w.end + offset, 3), w.text, w.prob) for w in found
                ]
                if found and language:
                    spoken[language] = spoken.get(language, 0) + len(found)
            if len(points) > 2:
                log.info("Speech recognition: part %d of %d done", part + 1, len(points) - 1)
                if progress:
                    state = {"run": run, "done": part + 1, "spoken": spoken}
                    state["words"] = [list(asdict(w).values()) for w in words]
                    temporary = progress.with_suffix(".tmp")
                    temporary.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
                    temporary.replace(progress)
    language = settings.language or max(spoken, key=lambda name: spoken[name], default="und")
    if len(spoken) > 1:
        log.info("Languages heard (words): %s", spoken)
    return Transcript(f"whisper-{models.name}", language, words)


def _pocketsphinx(wav: Path) -> Transcript:
    from pocketsphinx import Decoder, Segmenter

    words: list[Word] = []
    decoder = Decoder(samprate=16_000, loglevel="FATAL")
    with wave.open(str(wav)) as handle:

        class Raw:
            """Presents the WAV samples as the byte stream Segmenter expects."""

            @staticmethod
            def read(size: int) -> bytes:
                return handle.readframes(size // 2)

        for speech in Segmenter(sample_rate=16_000).segment(Raw()):
            decoder.start_utt()
            decoder.process_raw(speech.pcm, full_utt=True)
            decoder.end_utt()
            if decoder.hyp() is None:
                continue
            for seg in decoder.seg():
                text = re.sub(r"\(\d+\)$", "", seg.word)
                if text[:1] in "<[+":
                    continue
                words.append(
                    Word(
                        round(speech.start_time + seg.start_frame / 100, 3),
                        round(speech.start_time + (seg.end_frame + 1) / 100, 3),
                        "I" + text[1:] if re.match(r"i('|$)", text) else text,
                        0.5,
                    )
                )
    return Transcript("pocketsphinx", "en", words)


def transcribe(
    wav: Path, settings: TranscribeSettings, sidecar: Path | None = None, progress: Path | None = None
) -> Transcript:
    """`progress` names a file that lets an interrupted Whisper run continue where it stopped."""
    if sidecar:
        words = parse_subtitles(sidecar.read_text(encoding="utf-8", errors="replace"))
        if words:
            return Transcript("subtitles", settings.language or "und", words)
        log.warning("Subtitle file %s has no usable cues; using speech recognition", sidecar.name)

    english = settings.language == "en"
    if settings.backend == "pocketsphinx":
        if not english:
            raise PermanentError('PocketSphinx only knows English: set transcribe.language = "en" to use it')
        return _pocketsphinx(wav)
    try:
        model = _load_whisper(settings.whisper_model)
    except Exception as exc:  # the hub client raises many unrelated types when offline
        reason = f"{type(exc).__name__}: {str(exc)[:200]}"
        if isinstance(exc, ValueError) and "invalid model size" in str(exc).lower():
            raise PermanentError(str(exc)) from exc
        if settings.backend == "auto" and english:
            log.warning("Whisper is unavailable (%s). Using PocketSphinx: expect caption mistakes.", reason)
            return _pocketsphinx(wav)
        raise RetryLater(
            f"The Whisper model {settings.whisper_model!r} is not downloaded yet and cannot be fetched now"
            f" ({reason})",
            900,
        ) from exc
    try:
        return _whisper(wav, settings, model, progress)
    except Exception as exc:
        raise ClipAgentError(f"Whisper failed: {exc}") from exc
