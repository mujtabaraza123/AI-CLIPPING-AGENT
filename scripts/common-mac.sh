# Shared by the setup and start scripts.
export PYTHONUTF8=1

find_tools() {
  # Homebrew lives in different places on Apple and Intel Macs, and double-clicked scripts do not know either.
  for folder in /opt/homebrew /usr/local; do
    [ -x "$folder/bin/brew" ] && PATH="$folder/bin:$PATH"
    [ -x "$folder/opt/ffmpeg-full/bin/ffmpeg" ] && PATH="$folder/opt/ffmpeg-full/bin:$PATH"
  done
  export PATH
  hash -r
}

ffmpeg_ok() {
  command -v ffmpeg >/dev/null && command -v ffprobe >/dev/null &&
    [ "$(ffmpeg -hide_banner -filters 2>/dev/null | grep -c ' ass ')" -gt 0 ]
}
