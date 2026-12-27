#!/bin/sh
# OC Tunneled Spaghetti - loader of the service (Python). The detector is another process, only during a print.
set -eu
PLUGIN_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)"
# shellcheck source=/dev/null
. "$PLUGIN_DIR/scripts/env.sh"
export PYTHONDONTWRITEBYTECODE=1
exec "$PYTHON" "$PLUGIN_DIR/app/oc_spaghetti.py" --data-dir "$DATA_DIR" --port 8793 --python "$VENV/bin/python"
