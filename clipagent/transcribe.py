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
    """The usual model, exchanged for the larger Urdu model as soon as Urdu is heard.

    Measured on real Urdu recordings, `base` gets about half of the words wrong and `large-v3-turbo` a fifth.
    """

    def __init__(self, settings: TranscribeSettings, model):
        self.settings, self.model = settings, model
        self.name = Path(settings.whisper_model).name
        self.settled = settings.urdu_model in ("", settings.whisper_model)

    def use(self, language: str | None):
        if language == "ur" and not self.settled:
            self.settled = True
            try:
                self.model = _load_whisper(self.settings.urdu_model)
                self.name = Path(self.settings.urdu_model).name
            except Exception as exc:  # the hub client raises many unrelated types when offline
                log.warning(
                    "The better Urdu model %s could not be loaded (%s: %s). Using %s: expect more mistakes.",
                    self.settings.urdu_model,
                    type(exc).__name__,
                    str(exc)[:200],
                    self.name,
                )
        return self.model


def _whisper_part(samples: np.ndarray, settings: TranscribeSettings, models: _Models, language: str | None):
    def run(chosen: str | None):
        model = models.use(chosen)
        # The samples are passed directly. Given a path, faster-whisper decodes it with PyAV, whose newer
        # versions it does not support, and the file already has the right format.
        return model.transcribe(
            samples,
            language=chosen,
            word_timestamps=True,
            vad_filter=True,
            condition_on_previous_text=False,
        )

    segments, info = run(language)
    if language is None:
        # Spoken Urdu and Hindi sound alike and Whisper often names the wrong one, which would give Hindi letters.
        # Recognition itself starts only when the segments are read, so asking again costs little.
        heard = "ur" if info.language == "hi" and settings.hindi_as_urdu else info.language
        if heard == "ur":
            segments, info = run("ur")
    words = [
        Word(round(w.start, 3), round(w.end, 3), w.word.strip(), round(w.probability, 3))
        for segment in segments
        for w in segment.words or []
        if w.word.strip()
    ]
    return _join_hyphens(words), info.language


def _whisper(wav: Path, settings: TranscribeSettings, model, progress: Path | None = None) -> Transcript:
    models = _Models(settings, model)
    with wave.open(str(wav)) as handle:
        rate, points = handle.getframerate(), _cut_points(handle)
        run = [settings.whisper_model, settings.urdu_model, settings.language, settings.hindi_as_urdu, points]
        done, language, detected = 0, settings.language, "und"
        words: list[Word] = []
        if progress and progress.exists():
            try:
                saved = json.loads(progress.read_text(encoding="utf-8"))
                if saved["run"] == run:
                    done, language = saved["done"], saved["language"]
                    words = [Word(*w) for w in saved["words"]]
                    log.info("Continuing speech recognition at part %d of %d", done + 1, len(points) - 1)
            except (ValueError, KeyError, TypeError):
                log.warning("Ignoring unreadable progress file %s", progress.name)
        for part in range(done, len(points) - 1):
            handle.setpos(points[part])
            data = handle.readframes(points[part + 1] - points[part])
            samples = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768
            found, detected = _whisper_part(samples, settings, models, language or None)
            offset = points[part] / rate
            words += [Word(round(w.start + offset, 3), round(w.end + offset, 3), w.text, w.prob) for w in found]
            if not language and len(found) >= 20:
                language = detected  # one language for the whole video, from its first real speech
            if len(points) > 2:
                log.info("Speech recognition: part %d of %d done", part + 1, len(points) - 1)
                if progress:
                    state = {"run": run, "done": part + 1, "language": language}
                    state["words"] = [list(asdict(w).values()) for w in words]
                    temporary = progress.with_suffix(".tmp")
                    temporary.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
                    temporary.replace(progress)
    return Transcript(f"whisper-{models.name}", language or detected, words)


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
