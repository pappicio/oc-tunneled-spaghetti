#!/bin/sh
# Removes only what this plugin added: the menu entry and its libraries. Settings and photos stay.
set -u
PLUGIN_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)"
# shellcheck source=/dev/null
. "$PLUGIN_DIR/scripts/env.sh"
menu remove
"$PYTHON" -B "$PLUGIN_DIR/app/oc_spaghetti.py" --remove-page || true
if [ -d "$VENV" ] && [ ! -L "$VENV" ]; then rm -rf "$VENV"; fi
echo "Settings and photos kept in $DATA_DIR"
exit 0
