# My pending tasks

Only things you must do yourself, in this order. Everything is free. While the dashboard says **DRY RUN**, nothing can
be posted.

## 1. Update your program (Windows, about 5 to 15 minutes)

Your settings, `secrets`, videos and clips are backed up first and stay where they are. You keep using your **old**
folder.

1. Close the black window of the clip agent.
2. Download the new version:
   <https://github.com/mujtabaraza123/AI-CLIPPING-AGENT/archive/refs/heads/ai-agent-development.zip>
3. Right-click the ZIP file and choose **Extract All**. Choose a **new, empty** folder, for example
   `Downloads\new-version`. Do **not** extract it over your old folder.
4. Open the new folder until you see `update-windows.bat`. Double-click it. If a blue window says "Windows protected your
   PC", click **More info**, then **Run anyway**.
5. The black window shows the old folder it found. If that is right, type `y` and press Enter. If it asks for the
   folder, drag your old folder into the window and press Enter.
6. Wait for **UPDATE FINISHED**. If it says **UPDATE STOPPED**, your old version still works; read the line below it and
   [docs/UPDATE.md](docs/UPDATE.md).
7. Open your **old** folder and double-click `start-windows.bat`.

Later updates are shorter: double-click `update-windows.bat` in your own folder. It downloads the rest.

## 2. Repeat what went wrong before

1. **The video without clips:** on **Overview**, click **Analyse again** next to it. You get clips, or the reason and the
   best scores. Clips labelled **Low score** need your extra consent. This is the most useful test, because your video
   could not be tested here.
2. **Old failed jobs:** click **Dismiss**, or **Dismiss all**. They stay in the history.
3. **The video YouTube refused:** download it in [YouTube Studio](https://studio.youtube.com) (**Content > ⋮ > Download**),
   then use **Add the file** next to the failed video.

## 3. Check the captions of a few clips

Coloured words need your attention: unclear words, numbers, dates, percentages and law sections. Compare them with the
video. The colours find only about half of the wrong Urdu words, so **read everything** where a mistake would matter.
Check amounts and sections against the law itself, too.

## 4. First real post (only when you are sure)

1. If the left side says that the YouTube connection has ended, click **Reconnect YouTube**.
2. Click **Switch to LIVE** at the left, tick the confirmation, and click the button. The label at the top turns red.
3. Approve **one** clip for YouTube. Leave it on **Private**.
4. Look at it in YouTube Studio. If all is well, use Unlisted or Public for the next ones.
5. **Switch to DRY RUN** brings you back at any time.

This will be the first real post ever made with this program. Until now, posting was tested only with pretend servers.

## 5. Instagram by hand

On **Review**, each clip has **Open clip folder**, **Copy caption** and **Mark as posted by hand**. Always do the last
step: it keeps the program from offering the same moment again.

## 6. Save time (when the steps above work)

- **Watch folder** (page **Add videos**): choose a folder that holds only your own videos. New files in it become clips
  by themselves.
- **Weekly review:** watch, correct, and tick many clips on one page, then click **Save my decisions**.
- **Posting times** (page **Publishing**): for example `12:30, 18:00`. One clip goes out at each time while the computer
  is on and the program runs. Missed clips move to the next free times.

## 7. Decide about the main branch

Everything is on the branch `ai-agent-development`. No `main` branch exists. When you are happy with your tests, say so,
and it can be created.
