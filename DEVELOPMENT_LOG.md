# Development log

Newest phase last. All work happens on `ai-agent-development`; nothing is pushed to `main`.

## 2026-12-30: Inspection and plan

- The repository had no commits, branches or files, so there was nothing to reuse or to break.
- The repository is **public**: credentials, media and `config.toml` are git-ignored from the first commit.
- Build environment: Python 3.13, FFmpeg 6.1. PyPI reachable. YouTube, Hugging Face and Meta blocked by
  the environment's network policy, so those parts are tested against stand-ins (noted per phase).
- Phases: foundation, sources and rights, transcription and highlights, captions and rendering, pipeline and
  command line, publishing, dashboard and documentation.

## Phase 1: Foundation

- `config`, `db` (SQLite, WAL), `logs` (rotating file, credentials redacted), `jobs` (leases, heartbeat,
  retries with backoff, crash recovery, no lost attempts while offline).

## Phase 2: Sources, rights and duplicates

- `rights`: no download, clip or post without an active authorization with named holder and evidence.
  Channel ID, video ID and YouTube's licence field are checked before any video data is fetched.
- `ingest`: YouTube through yt-dlp, local files, discovery of new videos on authorized channels.
- `dedupe`: sources by video ID and file hash; clips by time overlap, wording and picture.
- Decision: OpenCV is pinned below 5 because version 5 dropped the bundled face detector.
- Tests: 64 passed. The real yt-dlp was run against the blocked network and was classified as offline.
