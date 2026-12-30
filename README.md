# AI Clipping Agent

Turns long videos you are allowed to use into captioned vertical clips for YouTube Shorts and Instagram Reels.
Everything runs on your own computer with free, open-source tools. There are no paid APIs and no hosting.

```
authorized video -> transcript -> best moments -> 9:16 clip with captions -> your approval -> Shorts / Reels
```

## What it does

- **Rights first.** Each video needs a recorded authorization: your own channel or files, written permission,
  Creative Commons or public domain. Channel, video and licence are checked before anything is downloaded.
- **Finds moments.** Whisper transcribes; clips are ranked by hook, wording, delivery and completeness, and
  mixed across categories. A local Ollama model can refine the ranking (optional).
- **Makes clips.** 1080x1920, follows a steady face or uses a blurred background, word-by-word captions, opening
  title, even loudness, SRT file and thumbnail.
- **Avoids repeats.** By video, file, time, wording and picture.
- **Survives trouble.** Jobs are stored, retried and picked up again after a crash or an internet outage.
- **Posts only what you approve.** Until you change a setting, publishing is a rehearsal that sends nothing.

## Install

You need Python 3.11 or newer and [FFmpeg](https://ffmpeg.org/download.html). For YouTube downloads also install
[Deno](https://deno.com), which yt-dlp uses for some videos. All are free.

```bash
python -m venv .venv
```

```bash
source .venv/bin/activate
```

On Windows, run `.venv\Scripts\activate` instead.

```bash
pip install -e .
```

```bash
clipagent doctor
```

Whisper downloads its free model once, on first use.

## Use

```bash
clipagent start
```

This runs the worker and opens the dashboard at http://localhost:8501. Record an authorization, add a video, and
review the clips when they appear.

The same from the command line:

```bash
clipagent authorize own_channel --holder "Me" --evidence "This is my own channel" --channel UCxxxxxxxxxxxxxxxxxxxxxx
```

```bash
clipagent add "https://www.youtube.com/watch?v=VIDEO_ID" --auth 1
```

```bash
clipagent worker --once
```

Add `--watch` to an authorization to process new videos of that channel automatically. A `.srt` or `.vtt` file with
the same name next to a local video replaces speech recognition. `clipagent --help` lists every command.

Settings: copy `config.example.toml` to `config.toml`. Publishing: see [docs/PUBLISHING.md](docs/PUBLISHING.md).

## Good to know

- The program checks what YouTube reports about a video, but it cannot know whether your statement is true. You are
  responsible for having the rights. YouTube's terms also restrict downloading; for your own videos, exporting them
  from YouTube Studio and adding the files is the cleanest way.
- Moments are ranked by English wording. For other languages, ranking relies mostly on delivery and structure, unless
  you use Ollama.
- PocketSphinx, the offline fallback, makes many mistakes. The dashboard marks clips that were made with it.
- A score is an estimate from simple rules. It does not predict views.
- The dashboard has no login. It only accepts connections from your own computer; keep it that way.

## Develop

```bash
pip install -e ".[dev]"
```

```bash
pytest -n 4 --dist worksteal
```

`clipagent/pipeline.py` shows how the stages connect. `DEVELOPMENT_LOG.md` records decisions and test results.
