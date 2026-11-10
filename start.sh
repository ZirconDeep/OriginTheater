#!/usr/bin/env sh
# One-click start: forwards to scripts/start.sh (arguments are passed through).
# Options: --no-browser  do not open the browser
#          --rebuild     rebuild the frontend
set -eu

root=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
exec sh "$root/scripts/start.sh" "$@"
