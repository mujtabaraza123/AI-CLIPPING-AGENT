# Update on Windows

Your settings (`config.toml`), the folder `secrets`, your videos, clips and records are backed up first and stay where
they are. Only the program is replaced. If anything goes wrong, the old program is put back by itself.

Rule for all updates: **you keep using your old folder.**

## The first update

Your version has no update script yet, so this once it comes from the new version.

1. Close the black window of the clip agent.
2. Download the new version:
   <https://github.com/mujtabaraza123/AI-CLIPPING-AGENT/archive/refs/heads/ai-agent-development.zip>
3. Right-click the file, choose **Extract All**, and choose a **new, empty** folder, for example `Downloads\new-version`.
   Do **not** extract it over your old folder.
4. Open the new folder until you see `update-windows.bat`, and double-click it. If a blue window says "Windows protected
   your PC", click **More info**, then **Run anyway**.
5. It shows the old folder it found. If that is right, type `y` and press Enter. If it asks for the folder, drag your
   old folder into the black window and press Enter.
6. Wait for **UPDATE FINISHED**. The lines above say what was checked.
7. Double-click `start-windows.bat` in your **old** folder. When everything works, you may delete the new folder and the
   ZIP file.

## Every later update

1. Close the black window of the clip agent.
2. Double-click `update-windows.bat` in your folder. It downloads the new version itself.
3. Wait for **UPDATE FINISHED**, then start as usual.

## If it says UPDATE STOPPED

Nothing was changed, or the old version was put back. Read the line below it. Common reasons:

| Message | What to do |
|---|---|
| The clip agent is running | Close its black window, wait a moment, try again |
| Not enough disk space | Free some space. The backup needs as much as your `data` folder |
| Downloading failed | Check the internet connection, try again |

## Backups

Each update makes a folder in `backups`, named after the date and time. It holds `config.toml`, `secrets`, `data` and
the old `program`. It contains your private files, so never share it.

To go back by hand: close the clip agent, copy `data`, `secrets` and `config.toml` from the backup into your folder, and
copy everything inside `program` there, too. Then run `setup-windows.bat`.

Old backups are never deleted by the program. When a new version has worked for a while, delete old ones yourself to
free space.
