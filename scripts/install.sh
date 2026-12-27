#!/bin/sh
# OC Tunneled Spaghetti - run by oc-plugin on the SBC.   install.sh [--update]
set -eu
PLUGIN_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)"
# shellcheck source=/dev/null
. "$PLUGIN_DIR/scripts/env.sh"
[ ! -d /usr/data/opencreator ] || { say "ERROR: this is the printer, and this plugin is for the SBC."; exit 1; }
[ "$(id -u)" != 0 ] || { say "ERROR: log in as the normal user (for example pi), not as root."; exit 1; }
"$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 9))' || { say "ERROR: Python 3.9 or newer is needed."; exit 1; }

mkdir -p "$DATA_DIR"
# the settings of the one on the printer, if this one has none: done now, because that one must be removed
"$PYTHON" -I "$PLUGIN_DIR/app/import_settings.py" "$DATA_DIR" || true
sh "$PLUGIN_DIR/scripts/oc-side.sh" only oc-spaghetti "OC Spaghetti" 8793 "${1:-}"
# Creator 5 AI watches the same camera, and would act on the same print
if IP="$("$PYTHON" -I "$PLUGIN_DIR/scripts/oc_other.py" has sep-ai 0 2>/dev/null)"; then
    if [ "${1:-}" = --update ]; then
        echo "WARNING: Creator 5 AI (c5-ai) is on the printer too. Keep only one."
    else
        say "STOP: Creator 5 AI (c5-ai) is on the printer ($IP), and only one spaghetti detector can be. Remove it there first:"
        say "  oc-plugin remove sep-ai --keep-data"
        exit 1
    fi
fi

say "[1/3] The printer and the SBC: mDNS, API Server, Mode Monitor"
sh "$PLUGIN_DIR/scripts/oc-peer.sh" sbc "${1:-}" || true
say "[2/3] Libraries and models of the detector"
sh "$PLUGIN_DIR/scripts/libraries.sh"
say "[3/3] Menu of Mainsail"
menu add
say "Done. Web page: http://$MY_NAME:8793/"
say "Tip: start with the action \"Alert only\", check the history, then choose pause or cancel."
