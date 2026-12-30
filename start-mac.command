#!/bin/bash
# Double-click this file to start the clip agent. Closing the window stops it.
cd "$(dirname "$0")" || exit 1
. scripts/common-mac.sh
find_tools
if [ ! -x .venv/bin/clipagent ]; then
  echo "The clip agent is not installed yet. Run setup-mac.command first."
  exit 1
fi
echo "Starting. Your browser opens in a moment. Keep this window open; closing it stops the clip agent."
exec .venv/bin/clipagent start
