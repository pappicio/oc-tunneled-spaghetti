"""Alerts to the phone, through OpenCreator Notifier: the one of this SBC, or the one of the printer. Looked for at every
message, so it can be installed or moved at any time."""
import base64
import json
import os
import urllib.error
import urllib.request

from net import resolve

CREATOR = "opencreatorsoc.local"
LOCAL_SETTINGS = os.path.expanduser("~/printer_data/opencreator_notifier_data/config.json")
IMAGE_MAX = 2 * 1024 * 1024


def language():
    """Of the notifier of this SBC: "it", "en"..."""
    try:
        with open(LOCAL_SETTINGS, encoding="utf-8") as f:
            return json.load(f).get("language")
    except (OSError, ValueError, AttributeError):
        return None


def find():
    """(address, on this SBC) or None"""
    for local in (True, False):
        ip = "127.0.0.1" if local else resolve(CREATOR)
        if not ip:
            continue
        base = "http://%s:%s" % (ip, os.environ.get("OC_NOTIFIER_PORT") or 8888)
        try:
            with urllib.request.urlopen(base + "/api/host", timeout=4) as r:
                if b'"opencreator_notifier"' in r.read(4096):
                    return base, local
        except urllib.error.HTTPError:
            if not local:               # one before 0.10: it does not know this page
                return base, local
        except (OSError, ValueError):
            pass
    return None


def send(message, soc_mode, run):
    """(queued, why not). run(gcode): runs a macro on the printer"""
    found = find()
    if not found:
        return False, "not_found"
    base, local = found
    message, macro = dict(message, source="oc-spaghetti"), None
    path = message.get("image")
    if path and not local:              # the printer cannot read the files of the SBC
        del message["image"]
        try:
            with open(path, "rb") as f:
                data = f.read(IMAGE_MAX + 1)
            if len(data) > IMAGE_MAX:
                raise ValueError
            message["image_base64"] = base64.b64encode(data).decode()
        except (OSError, ValueError):
            message["photo"] = True
    if local and soc_mode:              # in SoC mode the Klipper of the SBC is not the one that prints
        macro = message.pop("macro", None)
    try:
        request = urllib.request.Request(base + "/api/plugin-event", data=json.dumps(message).encode(),
                                         headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=12) as r:
            answer = json.load(r)
        ok, why = bool(answer.get("accepted")), str(answer.get("reason") or "")
    except urllib.error.HTTPError as e:
        try:
            why = str(json.load(e).get("error"))
        except (ValueError, AttributeError, OSError):
            why = "HTTP %d" % e.code
        ok = False
    except (OSError, ValueError, AttributeError) as e:
        ok, why = False, str(e)
    if macro:
        run(macro)
    return ok, "" if ok else why or "refused"
