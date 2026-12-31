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

## Phase 3: Transcription, highlights and metadata

- `transcribe`: supplied subtitles, then Whisper, then PocketSphinx (offline, English only).
- `highlights`: every run of whole sentences is scored on hook, wording, delivery and completeness, with a
  handicap for repeated categories so the mix stays varied. Optional local Ollama re-ranking.
- `metadata`: titles, descriptions and hashtags from the spoken words.
- Fixed while testing: loudness scores saturated on videos without speech, so the loudest part was not found;
  short AI titles were discarded.
- Tests: 79 passed. PocketSphinx ran on real synthesized speech. Whisper's adapter is tested with a stand-in
  model because its weights could not be downloaded here.

## Phase 4: Captions and 9:16 rendering

- `captions`: word-highlighted ASS captions, opening title, SRT export. `render`: blurred-background or
  face-centred crop, loudness normalisation, output verified before it gets its final name.
- Found by looking at rendered frames, not by tests: right-to-left captions had scrambled word order, title
  boxes overlapped, and the title covered a cropped speaker's eyes. All fixed.
- Tests: 97 passed. Face centring was also checked on a real photograph.

## Phase 5: Pipeline, worker and command line

- `pipeline`: ingest, transcribe, analyze, render. Each stage can be repeated safely. `cli`: all operations.
- Found by the tests: the dashboard's rights form erased everything typed when the confirmation was missing.

## Phase 6: Publishing

- YouTube Data API v3 (resumable upload) and Instagram content publishing API (direct upload, no hosting).
- Default mode is `dry_run`: approvals are rehearsed and nothing leaves the computer. An approval given in
  dry-run mode never becomes a live post.
- Interrupted uploads are resumed from saved state. Where the platform can no longer say whether a post went
  online, the post is marked `needs_review` for a person instead of being sent again.
- Privacy status is always sent (default `private`), because YouTube makes a video public when it is missing.
- **No account was connected and nothing was posted.** Both publishers were tested against a local server that
  imitates the two APIs and loses connections at each step; every case ended in exactly one post.

## Phase 7: Dashboard

- Streamlit: overview, rights and videos, review, publishing, jobs and logs. Bound to this computer only,
  because it has no login.
- Tests: 146 passed.

## Phase 8: Checks on the running application, documentation

- `clipagent start` on a synthesized talk: file to finished clip in about 7 seconds without intervention.
- Dashboard checked in Chromium. Fixed: every action jumped back to the first tab; cut-off button text.
- A worker was killed with SIGKILL in the middle of a render. The next one finished the job; what the killed
  attempt left behind is now removed.
- Clean install in a new virtual environment from a fresh clone works.
- Added `README.md`, `docs/PUBLISHING.md`, `config.example.toml`, `.env.example`.
- Tests: 146 passed.

## Phase 9: Real Whisper model

- The owner allowed Hugging Face in the build environment, so Whisper `base` ran for real: the 63-word demo talk
  was transcribed without mistakes in 4 seconds, and the clip was rendered from it.
- Found only by this run: faster-whisper 1.2.1 fails with PyAV 19 when it is given a file, so transcription would
  have failed on every new install. The samples are now passed directly, without PyAV.
- Fixed: a worker stuck in a job ignored every stop signal. The second one now quits at once.
- Tests: 148 passed, including the real-model test (`CLIPAGENT_TEST_WHISPER=1`; skipped by default).

## Not verified yet

- A real YouTube download (YouTube is blocked in the build environment, and no authorized video was named).
- Real posts and account connections. These need the owner's accounts and explicit go-ahead.
- Quality of the chosen moments on real long videos. So far only short synthesized talks were used.

# Second round (owner away; decisions made independently)

## Task 5: Publishers checked against the official documentation

Sources: Google's machine-readable API description (`googleapis.com`, revision 20261222) read directly. The pages on
developers.google.com, developers.facebook.com and support.google.com are blocked in the build environment, so they
were read only through web search results limited to those sites. Blocked, logged, not bypassed.

Corrected:
- Instagram direct upload works only with Facebook Login. The guide wrongly offered graph.instagram.com; the program
  now refuses that setting with an explanation.
- Reels must have no MP4 edit list; FFmpeg writes one by default. Switched off, and checked in the tests.
- Instagram asks for one status check per minute. The worker no longer waits; it does other jobs in between.
- Error 2207051 (suspected spam) shares code 4 with rate limits and was retried. It now stops.
- YouTube counts 5000 characters for descriptions, not bytes, and 500 for all tags together. `Retry-After` is obeyed.
- Uploads from unverified Google projects are no longer locked to private (stated in the API description).
- Own flaw: when a failed post was edited and approved again, a resumed upload would have used the old title.
- Errors now say what to do in plain words.

Tests (all against local pretend servers): expired and revoked tokens (with Google's real library), quota and rate
limits, lost connections before and after every step, expired sessions, slow processing, duplicate prevention.

## Task 3: Clip selection

Measured on real speech: 28 minutes of the public-domain LibriVox lecture "Acres of Diamonds", recognised by Whisper.

| Fault seen before | Now |
|---|---|
| Clips opened mid-sentence ("Sent there for the first time...") | Half sentences are marked and used only if nothing else exists |
| Clips opened with an unexplained "He" or "And" | Marked down |
| "Robert E." and commas counted as sentence ends | Handled |
| Sheep farm labelled "sports" because of one unclear word | Unclear words count less than half |
| A speaker repeating themselves gave near-identical clips | Compared by wording, only one is kept |
| Titles cut in the middle ("...any great men in...") | Cut at a comma, or without loose small words; opening fillers removed |
| 3.4 s analysis | 0.3 s |

Both cuts also move to the quietest moment nearby. The vocabulary moved to `lexicon.py`.

One test was changed, not weakened: `test_long_transcript_is_fast` repeated the same four paragraphs 150 times and
wanted five clips. That contradicts the new rule against near-duplicates, so its text now varies. The number of clips
and the time limit are the same, and a new test covers the repeated text.

## Task 7: Dashboard

- A DRY RUN / LIVE MODE / PUBLISHING IS OFF label is at the top of every page.
- Captions can be corrected as text. Timing is kept, and the video is made again. The same now happens when the title
  changes, because it is burned into the video (before, the video kept the old title: a flaw).
- An edit made while a clip is being rendered is not lost. Approved clips are locked.
- Errors appear in plain words with a next step; the technical text is one click away. No stack traces.
- Review shows counts per state and eight clips per page, so many clips do not fill the memory.
- Checked in a real browser (Chromium) with clips made from real speech.
- Commit 2b3eb0c was pushed before its full test run, by mistake. The run was made right after it and passed.

## Task 6: Setup for a non-programmer

- `setup-windows.bat` + `start-windows.bat`, `setup-mac.command` + `start-mac.command`. Safe to run again.
- They use Python 3.13 exactly, because every component has a ready-made package for it. They also check that FFmpeg
  can write captions; if not, the Mac script installs the full FFmpeg.
- `clipagent doctor` makes a real test video with a caption, checks every part, disk space, models and connections,
  and says what to do in plain words. `clipagent models` downloads the speech models in advance.
- `clipagent start` opens the browser by itself, and says so if the program is already running.
- Streamlit's first start waits for an e-mail address in the terminal. Avoided.

## Task 8: Security review

History (every file version and commit message on all branches, 134 objects): no keys, tokens, passwords, personal
e-mail addresses, home folders, phone numbers, databases or media files. The only two pattern hits are invented values
in tests (a fake secret for the log filter, an `evil.com` link). Commit author is a no-reply address. Not rewritten.

Fixed:
- A playlist file renamed to `.mp4` could make FFmpeg open other files or addresses. Only real video containers and
  local files are accepted now.
- A video title could contain formatting that loads a picture from elsewhere into the dashboard. Now shown as text.
- On Windows, saved connections were readable by other users of the computer. Now limited to the owner.

Checked and fine: no shell commands built from input, no `eval`/`pickle`, SQL uses parameters, dashboard only on this
computer (127.0.0.1), logs remove tokens, secrets and media are ignored by Git, the GitHub workflow has read-only
rights and no secrets.

Known and open: `pip-audit` reports CVE-2026-137940 for Pillow 13.0.0 with no fixed version yet. Pillow comes with
Streamlit; this program does not open pictures with it. The setup script installs the fixed version once it exists.

## Task 9: Automatic tests on GitHub

Permission was given; `.github/workflows/tests.yml` runs on every push: all tests on Linux, and the setup script, the
start script and all tests on real Windows and Mac machines. First Windows run: both scripts worked, 209 tests passed,
5 failed. Four were Unix habits in the tests. One was a real fault: a killed program left its dashboard running, which
blocked the next start. Fixed for all systems and tested by killing the program.

## Task 4: Urdu, Roman Urdu and mixed speech

Added: Urdu and Roman Urdu vocabulary for hooks, emotion and nine topics; spelling variants (bahut/bohat/bohot);
Arabic look-alike letters; titles and hashtags in both scripts; captions in Urdu script or, with
`urdu_script = "roman"`, in English letters.

Measured with real Urdu speech:

| Test | Result |
|---|---|
| Word errors on 12 FLEURS recordings (CC BY 4.0), `base` / `small` / `large-v3-turbo` | 51% / 37% / 19% |
| Language named by `base` for 24 Urdu recordings | 16 times Hindi, 8 times Urdu |
| 19.5 minutes of Urdu (LibriVox, public domain), whole program | 5 clips in 6.6 minutes, right topics, readable captions |
| Real English, then Urdu, then English in one file | Each part in its own language, no words lost |

What real speech uncovered, all fixed:
- The Urdu talk has a short English greeting. The first version took the whole video for English and wrote nonsense.
  The language is now checked every half minute.
- Urdu mistaken for Hindi would have given Hindi letters. Heard Hindi is written as Urdu (`hindi_as_urdu`).
- The default model is too weak for Urdu. `large-v3-turbo` (free, 1.6 GB) is now used when Urdu is heard.
- Recognised Urdu has no full stops, so clips began mid-sentence. The closing verb and words that cannot begin a
  sentence now show where one ends.
- Unsure recognition (average word confidence below 0.6) lowers a clip's score and is shown as a warning.

Honest limits:
- About one Urdu word in five is still wrong in read speech. Fast talk, noise or dialect will be worse. Captions need
  a look before approval; the dashboard says so.
- Whisper writes spoken Urdu in Urdu script, with English words in Urdu letters. Mixing inside one sentence was tested
  only with written text, not with real speech, because no free recording was found.
- Roman captions are approximate: about 6 to 7 words in 10 come from a dictionary, the rest are spelled by rules and
  can look odd.
- The vocabulary was written by hand and not reviewed by a native speaker or measured against real viewer numbers.

## Task 1: Audit against the original requirements

| Requirement | State | Gaps found and what was done |
|---|---|---|
| Mixed viral categories | Works | One unclear word decided the topic: fixed. English only: Urdu added |
| Authorized YouTube videos | Works against stand-ins | A real download is untested: YouTube is blocked here |
| Transcription, interesting moments | Works on real speech | Mid-sentence clips, wrong language, weak Urdu model, 2 GB memory: fixed |
| Clipping, 9:16, captions | Works | Edit lists not allowed for Reels; no way to correct captions: fixed |
| Shorts and Reels publishing | Works against pretend servers | See task 5. No real post was ever made |
| Dashboard | Works | See task 7. Long videos showed no progress: added |
| Queue, logs, recovery | Works | Hours of speech recognition were lost in a crash: now saved in parts. A killed program left its dashboard running: fixed |
| Duplicate prevention | Works | Repeats inside one video: added |
| (Not asked, but needed) Disk space | Was missing | Early stop on a full disk, `clipagent cleanup`, clean-up in the dashboard. Records stay, so nothing is made or posted twice |

Still untested, and why: real YouTube download (blocked), real accounts and posts (forbidden without the owner),
real camera footage with faces (only drawn and generated pictures were used), real viewers' reactions to the chosen
moments, mixed Urdu-English inside one spoken sentence (no free recording found), several hours of use on a home PC.

## Task 10

`MY_PENDING_TASKS.md` written. The clicks in the Google and Meta consoles come from their help pages, found by search;
they could not be tried without an account.

## Task 2: Long videos

Speech: the lecture "Acres of Diamonds" and the Universal Declaration of Human Rights in Urdu, both public-domain
LibriVox recordings. The picture was generated (moving test pattern, 720p). The 60 minutes are three parts of the same
lecture joined together. Computer: 4 processor cores, no graphics card, other tests running at the same time.

| | 28 min English (before) | 19.5 min Urdu | 60 min English, two forced crashes |
|---|---|---|---|
| Whole program | 4.1 min | 6.6 min | 10.1 min, of which about 4 min waiting after the crashes |
| Largest memory use | 2.0 GB | 2.3 GB | 1.0 GB |
| Largest disk use | 622 MB (video 549) | 466 MB (video 381) | 1289 MB (video 1173) |

Crash recovery, by killing the program without warning (SIGKILL):
- After part 2 of 7 of the speech recognition: it continued at part 3. Nothing was done twice.
- While making clip 2: the clip was made again, no broken file was left behind, and the other clips were not touched.
- After a kill, the interrupted job is taken over after at most two minutes (the old worker might still be alive).
- A first attempt at this test was thrown away: a worker of an earlier attempt was still writing in the same folder.

Not tested: real camera footage of this length, and more than 60 minutes.

## Task 9, result

- Linux: all tests pass. Windows: setup script, start script and 227 tests pass on a real Windows machine (run
  52761676772). Two more real faults were found there and fixed: private files, and an empty answer in live mode.
- Mac: see "Tasks 6 and 9: real Macs" below.
- Not testable on GitHub: double-clicking, security warnings of Windows and Mac, and the Urdu question of the setup.

Full test suite with the real Whisper model included: 229 passed, none skipped.

## Tasks 6 and 9: real Macs

- The first Mac jobs waited 15 minutes and more without getting a computer ("capacity constraints"). A later one did.
- Run 52764594975, Apple-chip Mac: setup script, start script and 221 tests passed. The setup's special step was needed
  there: the usual Homebrew FFmpeg cannot write captions, so the script installed the full version.
- 8 tests were skipped on the Mac: the Whisper test, and 7 that need a synthesized voice FFmpeg lacks there. They now
  use the Mac's own voice.
- The Windows start check failed once although the dashboard ran. `localhost` costs Windows about 2 seconds per try,
  the check's time limit. The check and the program now use 127.0.0.1.
- With the Mac's voice, two tests failed because they assumed the other voice: the number of clips, and that a longer
  word leaves the caption lines unchanged. Corrected in the tests, with the same strictness; the program was right.
- Intel Mac (run 52764594975): the setup script did not finish in 40 minutes. Homebrew no longer has ready-made parts
  for Intel Macs and builds each one from source. The Mac setup now takes Python, FFmpeg and Deno ready-made from
  conda-forge (free), on every Mac, into the folder `.tools`. No Homebrew and no Mac password are needed any more.
  Rehearsed on Linux with the Linux parts, in a folder with a space in its name: 50 seconds.
- Run of commit 388c66a, Apple-chip Mac: setup, start and 228 tests passed with the new method, in under 3 minutes.
- Intel Mac, same commit: still slow, because the newest `cryptography` is not ready-made for Intel. Both setup scripts
  now prefer ready-made versions (`--prefer-binary`).

Final state, run by GitHub on real machines (setup script, start script, then all tests):

| Computer | Commit | Tests |
|---|---|---|
| Linux (tests only) | 2e583dc | 228 passed, 1 skipped |
| Windows | 2e583dc | 227 passed, 2 skipped |
| Intel Mac | 2e583dc | 228 passed, 1 skipped; the setup now takes about 2 minutes instead of more than 40 |
| Apple-chip Mac | 388c66a | 228 passed, 1 skipped; the only later program change is `--prefer-binary` in the setup |

Skipped everywhere: the real Whisper test, because it downloads a model; it passes in the build environment.
Skipped on Windows: stopping by a Unix signal, which Windows does not have.

# Third round (after the owner used the agent on Windows 11; decisions made independently)

Reported as working on the real laptop: setup, dashboard, clips from a local file, connecting YouTube.

## Part A, items 1 to 3: no clips, fairness, "Analyse again"

**Was the scoring unfair? Yes.** Measured with the old and the new code on the same material:
142 sentences that exist in English and Urdu with the same meaning (FLEURS, CC BY 4.0), romanised and mixed too, put
together to talks of about 437 English words with the same timing; and real recognised speech cut into short videos.

| Material | Old: best score, videos without a clip | New |
|---|---|---|
| Same talks with full stops: English / Urdu / Roman / mixed | .58 / .54 / .57 / .56, none | .59 / .58 / .58 / .58, none |
| Same talks without full stops: English | .22, **100 %** | .49, none |
| Same talks without full stops: Urdu / Roman / mixed | .51 / .54 / .50, none | .56 / .56 / .58, none |
| Real Urdu speech, 150 words | .36, **36 %** | .45, none |
| Real Urdu speech, 437 words | .44, none | .52, none |
| Real Urdu speech, 437 words, with many long pauses added | .29, **8 of 9** | .40, 1 of 9 |
| Real English speech, 150 / 437 words | .54-.57 / .60-.63, none | the same |

Causes, and what was changed (the limit of 0.35 is the same as before):
- Whisper often writes Urdu, and sometimes English, without full stops. Sentence ends were then guessed badly, and a
  clip with an uncertain end lost 40 % of its score. Now closing verbs (Urdu, Roman Urdu), pauses, the next word and a
  change of language are used in every language, and "probably an end" costs little. A clear cut inside a sentence
  still costs 40 %.
- The word lists found fewer strong words, numbers and topics in Urdu than in the same English sentences. They were
  widened with the FLEURS *training* sentences until both were found equally often; the table uses other sentences.
- 32 seconds was the ideal length even for a video of 60 seconds. The ideal now follows the length of the video.
- Not proven: the owner's own video. It is not here. Its exact reason will be shown after "Analyse again".

What a person sees now: the reason, the best scores, what lowered each, and the best 1 to 3 complete moments made as
clips marked "Low score". They cannot be approved for any platform until the person presses "Accept this clip"
(decision: "for review only" is enforced in the code, not only shown).

"Analyse again" (dashboard, and `clipagent analyse NUMBER`) uses the saved transcript. It skips every stretch that has
a clip, also a rejected one. A low-score clip that is now good enough keeps its number and loses the mark.

## Part A, items 4 to 6: YouTube's bot check, rights form, dismissing

- Bot check: one question, one refusal, no retry. Other waiting downloads fail at once without asking YouTube; a press
  on Retry asks again after an hour at the earliest; watched channels are left alone for a day. No cookies, no
  workaround. The message explains how to download the own video in YouTube Studio, and the file can be added right
  there. The person must confirm that it is the same video. For Creative Commons this is refused when the licence mark
  could not be read, because nothing would prove the licence.
- Rights form: any normal video or channel link, or @name. YouTube's public name service, the public feed and the
  channel page are asked, never the video itself. The name is shown before anything is saved. A video link means "only
  this video" unless the person chooses the whole channel.
- **Simulated only:** YouTube is blocked in the build environment, so the bot check, the name lookup and the channel
  page are tested with stand-ins that answer like YouTube.
- Dismiss and Dismiss all hide failures; they stay in the job table and in `clipagent status --all`. A post marked
  needs_review is never hidden, not even if its job was dismissed earlier.
- Database version 3. The upgrade is tested with a database written by the program of round two.

Result on GitHub: Part A's first push failed three tests everywhere, because the sample database was in a folder named
`data`, which Git ignores. Moved to `tests/samples`.

## Part B, items 7 to 13

- **Setup (7).** `scripts/install_parts.py` runs pip, shows downloads with sizes, a sign of life every 20 seconds and
  every real warning or error; everything else goes to `setup-log.txt`. The 20 silent minutes were mostly the speech
  model: the library hides its progress, so `clipagent/models.py` reports "400 of 1600 MB, about 6 minutes left".
  Hidden are exactly these messages: file links on Windows, the hint to set HF_TOKEN, Streamlit's advice for
  programmers, and a closed browser connection (only in the one place where Windows reports it). Tests prove that
  similar but real errors still appear.
- **File name (8).** Found by name in `secrets` and the program folder, then checked for the structure of a Google
  client file. Only the name is ever shown. A client of the type "website" is explained, too.
- **Connection (9).** The worker asks Google every 6 hours whether the saved connection still works (offline is not
  mistaken for ended). The sidebar shows it, with a button that opens Google's page.
- **Privacy (10).** The dashboard always starts with Private, whatever `config.toml` says. Public needs its own tick.
- **Mode (11).** Decision: the switch is stored in the database, and `config.toml` is not touched. `off` in the file
  always wins, and so does a later change of the file. Approvals keep the mode they were given in.
- **Instagram by hand (12).** A post recorded by hand is stored like a real one, so all rules against repeats apply. A
  link that belongs to another clip is refused. "Undo" exists only for posts recorded by hand. The code for automatic
  posting is unchanged; its choice appears in the dashboard once Instagram is connected.
- **Update (13).** `update-windows.bat` checks that the program is closed, saves settings, secrets, records, videos,
  clips and the old program under `backups`, replaces only program folders, installs, and compares fingerprints and
  record counts. If anything fails, the old program and its records are put back. For the first update it runs in the
  freshly unzipped new folder and asks for the old one.
- **Tested for real on Windows by GitHub** (job `windows-update`): the version the owner has is installed from a ZIP,
  makes a clip, and gets updated in a folder with a space in its name; refusal while the program is running; return to
  the old version after a broken one; a second update that downloads from GitHub.
- **Tested in a real browser here:** the sidebar, "Copy caption" (read back from the clipboard), the pages with an
  upgraded database. **Simulated:** Google's answers (ended connection, refusal), opening the folder in Explorer.

Second push: the first update was also tested the way the owner will do it (double-click in the new folder, `y` for the
folder it found). All five jobs on GitHub passed; Windows ran 308 tests.

## Part C, items 14 to 17

- **Watch folder (14).** The person states once that everything in the folder is their own. That is an ordinary
  authorization, so revoking it stops the watching. Home, Desktop, Downloads and Documents are refused, because they hold
  other files. A file is taken when it has not changed for 15 seconds and no
  other program writes it (Windows gives a file its full size when copying begins). Files are copied, never moved or deleted.
- **Weekly review (15).** Ten clips on one page. Nothing is ticked in advance, and there is no "approve all": each tick is
  one clip for one platform. A video that is made again after a correction needs a new look and new ticks. One problem
  does not stop the other decisions. Instagram ticks lead to a list for posting by hand.
- **Schedule (16).** Fixed times, one post each, checked against `max_per_day` and `min_gap_minutes`. A post more than two
  hours late gets the next free time, so nothing piles up after days without the computer. Rehearsals take no times.
- **Words to check (17).** `clipagent/facts.py`, for English, Urdu and Roman Urdu. The colours are only in the dashboard.
- **Measured:** the first limit for unclear words (0.6) was useless with the Urdu model, which is very sure of itself: 0 of
  74 wrong words in 16 real recordings (406 words). The rule now marks words below 0.9, but at most the least certain 15%
  of a clip: 53 marked, 34 of the 74 wrong words found.
- **Found in a real browser, not by tests:** programmer text below each video on the weekly page (Streamlit prints lone
  expressions; a test now forbids them), a cut-off label, and a result message out of sight (now also a pop-up).
- **Tested for real:** a 75-second recording copied into a watched folder while the program ran; three clips were ready
  after 54 seconds, nothing was approved. Decisions on the weekly page were clicked in Chromium. **Simulated:** all posts
  on YouTube, and the days without the computer (by changing the stored times).

## Limits that remain

- The owner's 437-word video was not available, so its result is unknown until "Analyse again" is pressed there.
- YouTube, Google and Instagram were never contacted. The look-up of a channel by link and the bot check are tested with
  recorded or made-up answers.
- Words written as figures in another form (for example "25-A" heard as "25 a") may be marked only in part.

Mistake: commits c4ef904 and 93496ad also contained seven copies of public test logs (`log_*.txt`) from GitHub. They held
no secrets and were removed in the next commit.

GitHub's Intel Mac missed a speed limit once (commit 3f69bc5: 21.8 of 20 seconds for a 100-minute transcript; about 2
seconds here) and passed on the next commit. The test was not loosened; repeated word conversions are now cached.
