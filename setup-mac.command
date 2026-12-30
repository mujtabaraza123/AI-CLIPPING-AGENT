#!/bin/bash
# Run this once. It installs everything the clip agent needs. All of it is free.
# Safe to run again: finished steps are skipped.
cd "$(dirname "$0")" || exit 1
. scripts/common-mac.sh

stop() {
  echo
  echo "SETUP STOPPED: $1"
  exit 1
}

echo "Clip agent setup. This takes about 5 to 20 minutes."

echo
echo "Step 1 of 4: Homebrew, Python and FFmpeg"
find_tools
if ! command -v brew >/dev/null; then
  stop "Homebrew (a free installer for Mac) is missing. Open https://brew.sh, copy the one line shown there into Terminal, press Enter, and wait until it finishes. Then run this script again."
fi
export HOMEBREW_NO_AUTO_UPDATE=1 HOMEBREW_NO_INSTALL_CLEANUP=1 HOMEBREW_NO_ENV_HINTS=1
PYTHON="$(command -v python3.13)"
if [ -z "$PYTHON" ]; then
  # Exactly 3.13: every part of the program has a ready-made package for it.
  brew install python@3.13 || stop "Python could not be installed. Check your internet connection and run this again."
  find_tools
  PYTHON="$(command -v python3.13)"
fi
[ -n "$PYTHON" ] || stop "Python 3.13 was not found after its installation."

if ! ffmpeg_ok; then
  command -v ffmpeg >/dev/null || brew install ffmpeg
  find_tools
fi
if ! ffmpeg_ok; then
  echo "This FFmpeg cannot write captions. Installing the full version ..."
  brew install ffmpeg-full
  find_tools
fi
ffmpeg_ok || stop "No FFmpeg with caption support could be installed."
command -v deno >/dev/null || brew install deno || echo "Deno was skipped. Only some YouTube videos need it."

echo
echo "Step 2 of 4: the clip agent"
[ -x .venv/bin/python ] || "$PYTHON" -m venv .venv || stop "The program folder could not be prepared. Is the disk full?"
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet --upgrade --editable . ||
  stop "Downloading the program parts failed. Check your internet connection and run this again."
[ -f config.toml ] || cp config.example.toml config.toml
chmod +x start-mac.command

echo
echo "Step 3 of 4: speech recognition model"
if [ -z "$CI" ]; then
  read -r -p "Will you use videos in Urdu? This downloads 1.6 GB more, once. Type y or n: " answer
  case "$answer" in
    [yY]*) .venv/bin/clipagent models --urdu ;;
    *) .venv/bin/clipagent models ;;
  esac
fi

echo
echo "Step 4 of 4: checking everything"
.venv/bin/clipagent doctor || stop "Something is missing. See the lines marked PROBLEM above."
echo
echo "SETUP FINISHED. Now double-click start-mac.command"
