#!/bin/sh
# NCNN, numpy and Pillow, ready-made, in a Python environment of this plugin only (~/oc_spaghetti_venv), and the weights of the
# models in its folder "models". Nothing is compiled. The progress of the downloads goes to the terminal.
set -eu
PLUGIN_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)"
# shellcheck source=/dev/null
. "$PLUGIN_DIR/scripts/env.sh"
live() { if [ "$TTY" = 1 ]; then "$@" > /dev/tty 2>&1; else "$@"; fi; }
models() {
    say "Models of the detector (23 MB, only the first time)"
    live "$PYTHON" -I "$PLUGIN_DIR/scripts/models.py" "$VENV/models" || { say "ERROR: models not downloaded. Check the network and install again."; exit 1; }
}
root() { if [ "$TTY" = 1 ]; then sudo "$@" < /dev/tty > /dev/tty 2>&1; else sudo -n "$@"; fi; }
good() { "$VENV/bin/python" -c "import importlib.metadata as m, ncnn, numpy, PIL.Image; assert m.version('ncnn') == '$NCNN'" >/dev/null 2>&1; }

if [ -L "$VENV" ]; then say "ERROR: $VENV must not be a link."; exit 1; fi
if good; then echo "[OK] NCNN $NCNN, numpy, Pillow: already installed."; models; exit 0; fi
"$PYTHON" -c "import ensurepip, venv" 2>/dev/null || {
    say "Installing python3-venv (sudo may ask your password)"
    root apt-get update; root apt-get install -y python3-venv
}
say "Downloading NCNN, numpy and Pillow (about 30 MB)..."
rm -rf "$VENV"
"$PYTHON" -m venv "$VENV"
QUIET=-q; [ "$TTY" = 0 ] || QUIET=""
# shellcheck disable=SC2086
pip() { live "$VENV/bin/python" -m pip --disable-pip-version-check install $QUIET --only-binary=:all: "$@"; }
if ! pip numpy pillow; then
    # 32 bit systems have no ready-made numpy: the one of the system
    say "Not ready-made for this system: numpy and Pillow come from apt (sudo may ask your password)"
    root apt-get update; root apt-get install -y python3-numpy python3-pil
    rm -rf "$VENV"
    "$PYTHON" -m venv --system-site-packages "$VENV"
fi
pip --no-deps "ncnn==$NCNN" || { say "ERROR: NCNN is not available for this system ($(uname -m), $("$PYTHON" -V))."; exit 1; }
good || { say "ERROR: NCNN does not start here:"; "$VENV/bin/python" -c "import ncnn, numpy, PIL.Image" || true; exit 1; }
echo "[OK] NCNN $NCNN, numpy, Pillow: installed in $VENV"
models
