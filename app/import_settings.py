#!/usr/bin/env python3
"""usage: import_settings.py DATA_DIR     Copies the settings of the oc-spaghetti that runs on the printer, if there are
none here."""
import json
import os
import subprocess
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import oc_spaghetti as spaghetti  # noqa: E402


def main():
    path = os.path.join(sys.argv[1], "config.json")
    if os.path.exists(path):
        return
    ip = subprocess.run([sys.executable, "-I", os.path.join(HERE, "..", "scripts", "oc_other.py"), "find"],
                        stdout=subprocess.PIPE, universal_newlines=True).stdout.strip()
    if not ip:
        return
    try:
        with urllib.request.urlopen("http://%s:8793/api/config" % ip, timeout=5) as r:
            got = json.load(r)
        got["moonraker_url"] = ""
        if "127.0.0.1" in str(got.get("camera_url")):         # its own camera: from here it has another address
            got["camera_url"] = got["camera_url"].replace("127.0.0.1", spaghetti.CREATOR)
        text = json.dumps(spaghetti.merged(spaghetti.DEFAULTS, got), indent=2)
    except (OSError, ValueError, KeyError, TypeError):
        return
    spaghetti.write_atomic(path, text.encode())
    print("Settings of the OC Spaghetti on the printer copied here.")


main()
