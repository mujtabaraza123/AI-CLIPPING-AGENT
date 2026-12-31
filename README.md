# AI Clipping Agent

Turns long videos you are allowed to use into captioned vertical clips for YouTube Shorts and Instagram Reels.
Everything runs on your own computer with free, open-source tools. There are no paid APIs and no hosting.

```
authorized video -> transcript -> best moments -> 9:16 clip with captions -> your approval -> Shorts / Reels
```

## What it does

- **Rights first.** Each video needs a recorded authorization: your own channel or files, written permission,
  Creative Commons or public domain. Channel, video and licence are checked before anything is downloaded.
- **Finds moments.** Whisper transcribes; clips are ranked by hook, wording, delivery and complete sentences, and
  mixed across categories. English, Urdu, Roman Urdu and mixtures are supported. A local Ollama model can refine the ranking (optional).
- **Makes clips.** 1080x1920, follows a steady face or uses a blurred background, word-by-word captions, opening
  title, even loudness, SRT file and thumbnail.
- **Avoids repeats.** By video, file, time, wording and picture.
- **Survives trouble.** Jobs are stored, retried and picked up again after a crash or an internet outage. Speech
  recognition of long videos continues where it stopped.
- **Points at what to check.** Unclear words, numbers, dates, percentages and law sections are coloured for you, not in
  the video.
- **Saves time.** A watch folder for your own videos, a weekly page to decide about many clips, and posting times.
- **Posts only what you approve.** Until you switch to LIVE, publishing is a rehearsal that sends nothing. For Instagram
  you can also post by hand; the dashboard helps and keeps the record.

## Install and start

New here? Follow [docs/INSTALL.md](docs/INSTALL.md). Newer version? See [docs/UPDATE.md](docs/UPDATE.md).

| | Once | Every time |
|---|---|---|
| Windows | double-click `setup-windows.bat` | double-click `start-windows.bat` |
| Mac | in Terminal: `bash setup-mac.command` | double-click `start-mac.command` |

The setup installs Python 3.13, FFmpeg and Deno. All are free. On a Mac they stay inside the program's folder. If something does not work, run
`clipagent doctor`; it checks everything and says what to do.

On Linux, install Python 3.13 and FFmpeg, then:

```bash
python3.13 -m venv .venv
```

```bash
.venv/bin/pip install -e .
```

The commands below need the program's folder on the path: run `source .venv/bin/activate` first
(Windows: `.venv\Scripts\activate`).

## Use

```bash
clipagent start
```

This runs the worker and opens the dashboard at http://127.0.0.1:8501. Record an authorization, add a video, and
review the clips when they appear.

The same from the command line:

```bash
clipagent authorize own_channel --holder "Me" --evidence "This is my own channel" --channel "https://www.youtube.com/@name"
```

```bash
clipagent add "https://www.youtube.com/watch?v=VIDEO_ID" --auth 1
```

```bash
clipagent worker --once
```

If a video has no clips, `clipagent analyse VIDEO_NUMBER` searches again and gives the reason. `clipagent watch FOLDER`
watches a folder, `clipagent schedule "12:30, 18:00"` sets the posting times, and `clipagent mode` shows whether posts
are real.

Add `--watch` to an authorization to process new videos of that channel automatically. A `.srt` or `.vtt` file with
the same name next to a local video replaces speech recognition. `clipagent --help` lists every command.

Settings: copy `config.example.toml` to `config.toml`. Publishing: see [docs/PUBLISHING.md](docs/PUBLISHING.md).

## Good to know

- The program checks what YouTube reports about a video, but it cannot know whether your statement is true. You are
  responsible for having the rights. YouTube's terms also restrict downloading; for your own videos, exporting them
  from YouTube Studio and adding the files is the cleanest way.
- Urdu speech uses a larger free model (1.6 GB). Even so, about one word in five was wrong in tests with real
  recordings. Read Urdu captions before approving. Captions in English letters (`urdu_script = "roman"`) are
  approximate. For other languages, ranking relies mostly on delivery and structure, unless you use Ollama.
- The colours for unclear words found 34 of 74 wrong words in a test with Urdu recordings. They help; they do not replace
  reading.
- PocketSphinx, the offline fallback, makes many mistakes. The dashboard marks clips that were made with it.
- A score is an estimate from simple rules. It does not predict views.
- Videos need space. `clipagent cleanup` lists files that are no longer needed; so does the dashboard.
- The dashboard has no login. It only accepts connections from your own computer; keep it that way.

## Develop

```bash
pip install -e ".[dev]"
```

```bash
pytest -n 4 --dist worksteal
```

`clipagent/pipeline.py` shows how the stages connect. `DEVELOPMENT_LOG.md` records decisions and test results.
