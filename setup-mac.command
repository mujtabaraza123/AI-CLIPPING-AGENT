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
echo "Step 1 of 4: Python, FFmpeg and Deno"
# These go into the folder .tools here, not into the Mac's own folders, so no password is needed. They come ready-made
# from conda-forge, a free community collection. (Homebrew builds them from source on Intel Macs, which takes hours.)
find_tools
if ! { [ -x "$TOOLS/env/bin/python3.13" ] && [ -x "$TOOLS/env/bin/deno" ] && ffmpeg_ok; }; then
  case "$(uname -m)" in
    arm64) platform=osx-arm64 sum=9288bb5412a65b1f71ee0651292750fe53c91bd49561707a5d4d164d6afdeb6f ;;
    x86_64) platform=osx-64 sum=535116f6c9ef426f43ca9500615954951fc6f0664f98d43f0d20bc02d6ee8acf ;;
    *) stop "This kind of Mac is not supported." ;;
  esac
  mkdir -p "$TOOLS" || stop "This folder cannot be written to. Move it to your Documents folder and run this again."
  installer="$TOOLS/micromamba.tar.bz2"
  curl --fail --location --silent --show-error --retry 3 --output "$installer" \
    "https://conda.anaconda.org/conda-forge/$platform/micromamba-2.10.0-1.tar.bz2" ||
    stop "The download failed. Check your internet connection and run this again."
  echo "$sum  $installer" | shasum -a 256 -c - >/dev/null ||
    stop "The downloaded installer is damaged. Run this again."
  tar -xjf "$installer" -C "$TOOLS" bin/micromamba || stop "The installer could not be unpacked. Is the disk full?"
  "$TOOLS/bin/micromamba" create --yes --quiet --no-rc --root-prefix "$TOOLS/cache" --prefix "$TOOLS/env" \
    --override-channels --channel conda-forge python=3.13 "ffmpeg=*=gpl*" deno ||
    stop "Python, FFmpeg and Deno could not be installed. Check your internet connection and run this again."
  rm -rf "$TOOLS/cache" "$installer"
  hash -r
fi
ffmpeg_ok || stop "FFmpeg does not work on this Mac. macOS 11 or newer is needed."
PYTHON="$TOOLS/env/bin/python3.13"

echo
echo "Step 2 of 4: the clip agent"
[ -x .venv/bin/python ] || "$PYTHON" -m venv .venv || stop "The program folder could not be prepared. Is the disk full?"
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet --upgrade --prefer-binary --editable . ||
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
