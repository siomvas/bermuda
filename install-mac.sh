#!/bin/bash
# Make Bermuda.app on this Mac, put it in your Applications folder and open it.
#
#   ./install-mac.sh
#
# To update the app later: "git pull", then "./install-mac.sh" again.
#
# The app is made on your Mac, for the processor of your Mac (Apple silicon or Intel). macOS does
# not mark it as downloaded, thus it opens with a double-click.
#
# The script needs uv, a tool that downloads Python and the packages of Bermuda into a cache.
# If uv is not installed, the script asks before it installs uv from https://astral.sh.
# The first time, the script takes some minutes. After that, about one minute.
#
# The app goes to /Applications if Bermuda.app is already there, else to ~/Applications.
# To use a different folder: BERMUDA_APP_DIR=/path/to/folder ./install-mac.sh
set -euo pipefail
cd "$(dirname "$0")"

say() { printf '\n\033[1m%s\033[0m\n' "$*"; }

if [ "$(uname)" != "Darwin" ]; then
  echo "This script is for macOS. On Windows and Linux, use bermuda-gui (see README.md)." >&2
  exit 1
fi

# uv: use the installed uv, or install it after the user agrees.
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
if ! command -v uv >/dev/null 2>&1; then
  say "Bermuda needs uv, a tool that installs Python and the packages of Bermuda."
  echo "The official installer puts uv in ~/.local/bin. It does not need your password."
  read -r -p "Install uv from https://astral.sh now? [y/N] " answer
  case "$answer" in
    [yY]*) curl -LsSf https://astral.sh/uv/install.sh | sh ;;
    *) echo "Bermuda did not install uv. To install it yourself, see https://docs.astral.sh/uv/." >&2; exit 1 ;;
  esac
  command -v uv >/dev/null 2>&1 || { echo "The installation of uv did not complete." >&2; exit 1; }
fi

say "Making Bermuda.app. The first time, this takes some minutes."
uv run --extra app --group mac-app python scripts/build_mac_app.py

if [ -n "${BERMUDA_APP_DIR:-}" ]; then
  target="$BERMUDA_APP_DIR"
elif [ -d /Applications/Bermuda.app ] && [ -w /Applications ]; then
  target=/Applications
else
  target="$HOME/Applications"
fi
mkdir -p "$target"

# An app that runs cannot be replaced safely. Ask the copy at this location to stop (as ⌘Q does).
# A copy of Bermuda at a different location continues to run.
app="$(cd "$target" && pwd -P)/Bermuda.app"
running() { pgrep -f "^$app/Contents/MacOS/Bermuda" >/dev/null 2>&1; }
if running; then
  say "Bermuda is open. The script closes it to replace it."
  osascript -e "tell application \"$app\" to quit" >/dev/null 2>&1 || true
  for _ in $(seq 1 20); do
    running || break
    sleep 0.5
  done
  if running; then
    echo "Bermuda did not close (a search can be running). Close it, and then run this script again." >&2
    exit 1
  fi
fi

rm -rf "$target/Bermuda.app"
ditto dist/Bermuda.app "$target/Bermuda.app"
say "Bermuda is in $target. It opens now."
echo "Later, open it from Launchpad, Spotlight or the Applications folder."
open "$target/Bermuda.app"
