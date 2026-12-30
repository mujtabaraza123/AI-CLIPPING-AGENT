# Shared by the setup and start scripts.
export PYTHONUTF8=1
TOOLS="$PWD/.tools"

find_tools() {
  export PATH="$TOOLS/env/bin:$PATH"
  hash -r
}

ffmpeg_ok() {
  command -v ffmpeg >/dev/null && command -v ffprobe >/dev/null &&
    [ "$(ffmpeg -hide_banner -filters 2>/dev/null | grep -c ' ass ')" -gt 0 ]
}
