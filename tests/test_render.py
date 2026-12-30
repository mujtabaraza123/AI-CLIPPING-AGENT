import subprocess

import numpy as np
import pytest
from conftest import make_video

from clipagent import captions, media, render
from clipagent.config import RenderSettings
from clipagent.transcribe import Word

FAST = RenderSettings(preset="ultrafast")
WORDS = [
    Word(5 + i * 0.4, 5.35 + i * 0.4, t)
    for i, t in enumerate("This is a {\\b0}test of the captions. Next one here".split())
]


def test_clip_words_are_relative():
    out = captions.clip_words(
        [Word(1, 2, "a"), Word(9.8, 10.4, "b"), Word(12, 13, "c"), Word(19.9, 20.8, "d")], 10, 20
    )
    assert [(w.start, round(w.end, 2), w.text) for w in out] == [(0.0, 0.4, "b"), (2, 3, "c")]


def test_groups_are_short_and_break_at_sentences():
    groups = captions.group_words(WORDS)
    assert all(len(g) <= captions.MAX_WORDS for g in groups)
    assert groups[-1][0].text == "Next"


def test_ass_cannot_be_injected():
    ass = captions.build_ass([Word(0, 1, "{\\fs500}x\nDialogue: evil")], FAST, title="a{\\an5}\nb")
    events = ass.split("[Events]")[1]
    assert "fs500}" not in events and "\\an5" not in events
    assert sum(line.startswith("Dialogue:") for line in ass.splitlines()) == 2


def test_caption_events_never_overlap():
    def seconds(t):
        h, m, s = t.split(":")
        return int(h) * 3600 + int(m) * 60 + float(s)

    words = [Word(0, 2, "long"), Word(0.5, 0.6, "over"), Word(0.6, 0.7, "lap."), Word(0.65, 0.9, "x")]
    rows = [r.split(",") for r in captions.build_ass(words, FAST).splitlines() if r.startswith("Dialogue")]
    times = [(seconds(r[1]), seconds(r[2])) for r in rows]
    assert all(a[1] <= b[0] + 0.011 for a, b in zip(times, times[1:], strict=False)), times


def test_right_to_left_captions_are_not_split_by_tags():
    words = [Word(i, i + 0.9, t) for i, t in enumerate("کامیابی کا راز".split())]
    events = [r for r in captions.build_ass(words, FAST).splitlines() if r.startswith("Dialogue")]
    assert len(events) == 1 and events[0].endswith(",,کامیابی کا راز")


def test_srt():
    srt = captions.build_srt([Word(3661.5, 3662, "hi"), Word(3662, 3662.5, "you")])
    assert srt == "1\n01:01:01,500 --> 01:01:02,500\nhi you\n"


def luma(path, at):
    return media.sample_frames(path, at, 0.5, 1, 108, 192)[0].astype(int)


@pytest.mark.parametrize(
    "size,audio,layout,expected",
    [
        ("640x360", True, "auto", "blur"),
        ("640x360", True, "crop", "crop"),
        ("640x360", False, "blur", "blur"),
        ("360x640", True, "auto", "crop"),
        ("300x900", True, "crop", "blur"),
        ("641x361", True, "auto", "blur"),
    ],
)
def test_every_shape_becomes_vertical(tmp_path, size, audio, layout, expected):
    odd = size == "641x361"
    extra = ("-pix_fmt", "yuv444p") if odd else ()
    source = tmp_path / "it's, a [weird]; name.mkv"
    if odd:
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"testsrc2=s={size}:d=6",
                "-f",
                "lavfi",
                "-i",
                "sine=d=6",
                "-c:v",
                "ffv1",
                *extra,
                str(source),
            ],
            check=True,
        )
    else:
        make_video(source, seconds=6, size=size, audio=audio)
    result = render.render_clip(
        source, 1, 5, WORDS, tmp_path / "out" / "c.mp4", RenderSettings(preset="ultrafast", layout=layout), "Title"
    )
    info = media.probe(result.path)
    assert (info.width, info.height, info.has_audio, result.layout) == (1080, 1920, True, expected)
    assert info.duration == pytest.approx(4, abs=0.15)
    assert result.thumbnail.stat().st_size > 1000
    data = result.path.read_bytes()
    assert b"elst" not in data and data.index(b"moov") < data.index(b"mdat")  # Meta's rules for Reels
    assert sorted(p.name for p in (tmp_path / "out").iterdir() if p.is_dir()) == []


def test_captions_are_visible_only_while_spoken(tmp_path):
    source = tmp_path / "black.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=black:s=640x360:d=14",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=d=14",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            "-shortest",
            str(source),
        ],
        check=True,
    )
    result = render.render_clip(source, 0, 14, WORDS, tmp_path / "c.mp4", FAST, "The title")
    assert luma(result.path, 1)[20:50].max() > 180  # title at the start
    assert luma(result.path, 10)[20:50].max() < 40  # and gone later
    assert luma(result.path, 6)[120:150].max() > 180  # caption while speaking
    assert luma(result.path, 12)[100:].max() < 40  # nothing after the last word
    assert luma(result.path, 6)[155:].max() < 40  # lower fifth stays free


def test_failed_render_leaves_nothing_behind(tmp_path, monkeypatch, video):
    real = media.ffmpeg

    def broken(args, **kw):
        if "out.mp4" in args:
            (kw["cwd"] / "out.mp4").write_bytes(b"partial")
            raise media.ClipAgentError("disk full")
        return real(args, **kw)

    monkeypatch.setattr(media, "ffmpeg", broken)
    with pytest.raises(media.ClipAgentError):
        render.render_clip(video, 0, 5, [], tmp_path / "o" / "c.mp4", FAST)
    assert list((tmp_path / "o").iterdir()) == []


@pytest.mark.parametrize(
    "positions,expected",
    [([0.75] * 16, 0.75), ([0.2, 0.8] * 8, None), ([None] * 16, None), ([0.3] * 5 + [None] * 11, None)],
)
def test_face_position_rules(monkeypatch, positions, expected):
    import cv2

    class Detector:
        calls = iter(positions)

        def __init__(self, *_):
            pass

        def empty(self):
            return False

        def detectMultiScale(self, frame, **_):
            at = next(self.calls)
            return [] if at is None else [(int(at * 640) - 40, 50, 80, 80)]

    monkeypatch.setattr(cv2, "CascadeClassifier", Detector)
    monkeypatch.setattr(media, "sample_frames", lambda *a, **k: np.zeros((16, 360, 640), np.uint8))
    face = render.find_face("x", 0, 10, media.MediaInfo(10, 1280, 720, True))
    assert face == (pytest.approx(expected, abs=0.01) if expected else None)


def test_corrected_captions_keep_their_timing():
    old = [Word(i, i + 0.8, t) for i, t in enumerate("we red the buk today".split())]
    fix = captions.retime(old, "we read the book today")
    assert [w.text for w in fix] == "we read the book today".split() and [w.start for w in fix] == [0, 1, 2, 3, 4]
    assert captions.retime(old, "we red today") == [old[0], old[1], old[4]]
    assert captions.retime(old, "") == [] and captions.retime([], "new") != []
    longer = captions.retime(old, "Well we red the very long and heavy buk today now")
    assert [w.text for w in longer] == "Well we red the very long and heavy buk today now".split()
    assert all(a.start <= b.start and a.end > a.start for a, b in zip(longer, longer[1:], strict=False))
