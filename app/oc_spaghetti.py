#!/usr/bin/env python3
"""OC Tunneled Spaghetti: watches the camera of the printer during a print, from the SBC, and acts when the print fails.
The Python version of oc-spaghetti, which runs on the printer: same models, same page, same settings. Port 8793.
SPDX-License-Identifier: AGPL-3.0-only

This process uses only the standard library. The model runs in another one (detector.py), only while a print is watched."""
import argparse
import collections
import hashlib
import json
import os
import re
import select
import signal
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import notifier  # noqa: E402
from happyscreen import ask  # noqa: E402
from net import by_ip, resolve  # noqa: E402
from screen import PAGE, Screen  # noqa: E402

ROOT = os.path.dirname(HERE)
with open(os.path.join(ROOT, "opencreator-plugin.json"), encoding="utf-8") as _f:
    VERSION = json.load(_f)["version"]
CREATOR = "opencreatorsoc.local"
MONITOR = os.environ.get("OC_MODE_MONITOR") or "http://127.0.0.1:8765"
LOCAL_MOONRAKER = os.environ.get("OC_LOCAL_MOONRAKER") or "http://127.0.0.1:7125"
API_PORT = int(os.environ.get("OC_PRINTER_API_PORT") or 8765)
JPEG_MAX = 4 * 1024 * 1024
ALERTS_PER_PRINT, ALERTS_KEEP = 40, 200
PHOTO = re.compile(r"[A-Za-z0-9._-]{1,86}\.jpg")
ACTIONS = ("notify", "pause", "pause_safe", "cancel", "custom")
SWITCHES = ("enabled", "camera_loss_pause", "nt_enabled", "nt_risk", "nt_file", "nt_layer", "nt_time", "nt_action",
            "nt_photo", "nt_extra")
NUMBERS = {"interval": (1, 30), "threshold": (0.05, 0.95), "consecutive": (1, 30), "cooldown": (0, 600),
           "safe_minutes": (1, 240), "camera_grace": (10, 600)}
TEXTS = {"nt_macro": 127, "nt_text": 1023, "custom_gcode": 511}
DEFAULTS = {
    "nt_enabled": True, "nt_risk": True, "nt_file": True, "nt_layer": True, "nt_time": False, "nt_action": True,
    "nt_photo": True, "nt_extra": True, "nt_macro": "", "nt_text": "", "enabled": True, "model": "standard",
    "interval": 2.0, "threshold": 0.75, "consecutive": 3, "cooldown": 60, "action": "pause", "safe_minutes": 15,
    "custom_gcode": "", "camera_url": "http://%s:8080/?action=snapshot" % CREATOR, "camera_loss_pause": False,
    "camera_grace": 60, "moonraker_url": "", "lang": "auto",
    # the plate of the Creator 5 as its camera sees it: corners tl, tr, br, bl in %
    "quad": [49.1, 20.9, 92.2, 27.4, 52.0, 75.3, 7.4, 29.5]}


def log(text):
    print("[OC Tunneled Spaghetti] %s %s" % (time.strftime("%d/%m %H:%M:%S"), text), flush=True)


def printer_ip():
    return resolve(os.environ.get("OC_PRINTER_HOST") or CREATOR)


def merged(old, new):
    """The settings with what is valid in "new"."""
    out = dict(old)
    for key in SWITCHES:
        if key in new:
            out[key] = bool(new[key])
    for key, (low, high) in NUMBERS.items():
        try:
            value = float(new[key])
        except (KeyError, TypeError, ValueError):
            continue
        if value == value:
            value = min(high, max(low, value))
            out[key] = value if key in ("interval", "threshold") else int(value)
    for key, longest in TEXTS.items():
        if isinstance(new.get(key), str):
            out[key] = new[key][:longest] if key == "custom_gcode" else new[key].strip()[:longest]
    for key, allowed in (("model", ("standard", "light")), ("action", ACTIONS), ("lang", ("auto", "it", "en"))):
        if new.get(key) in allowed:
            out[key] = new[key]
    for key in ("camera_url", "moonraker_url"):
        value = new.get(key)
        if isinstance(value, str) and (value.startswith("http://") or (not value and key == "moonraker_url")):
            out[key] = value[:255].rstrip("/") if key == "moonraker_url" else value[:255]
    quad = new.get("quad")
    if isinstance(quad, list) and len(quad) == 8:
        try:
            quad = [float(v) for v in quad]
        except (TypeError, ValueError):
            return out
        if all(v == v for v in quad):
            out["quad"] = [round(min(100.0, max(0.0, v)), 1) for v in quad]
    return out


def write_atomic(path, data):
    with open(path + ".tmp", "wb") as f:
        f.write(data)
    os.replace(path + ".tmp", path)


# ---------------------------------------------------------------- printer and camera

class Printer:
    """Moonraker: the one of this SBC in tunneled mode, the one of the Creator in SoC mode."""

    def __init__(self):
        self.mode, self.asked = "tunneled", -9e9

    def base(self, forced):
        now = time.monotonic()
        if now - self.asked >= 5.0:             # the Mode Monitor knows the mode; if it does not answer, the last one stays
            self.asked = now
            try:
                with urllib.request.urlopen(MONITOR + "/status", timeout=2) as r:
                    self.mode = {b"on": "tunneled", b"off": "soc"}.get(r.read(16).strip(), self.mode)
            except (OSError, ValueError):
                pass
        if forced:
            return by_ip(forced)
        if self.mode == "tunneled":
            return LOCAL_MOONRAKER
        return "http://%s:7125" % (resolve(CREATOR) or CREATOR)

    @staticmethod
    def print_stats(base):
        try:
            with urllib.request.urlopen(base + "/printer/objects/query?print_stats", timeout=4) as r:
                stats = json.load(r)["result"]["status"]["print_stats"]
            info = stats.get("info") or {}
            layer = int(info.get("current_layer") or 0)
            return {"state": str(stats.get("state") or "unknown"), "file": str(stats.get("filename") or ""),
                    "started": (stats.get("filament_used") or 0) > 0 or layer >= 1, "layer": layer,
                    "layers": int(info.get("total_layer") or 0), "seconds": float(stats.get("print_duration") or 0)}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None

    @staticmethod
    def gcode(base, script):
        try:
            request = urllib.request.Request(base + "/printer/gcode/script", data=json.dumps({"script": script}).encode(),
                                             headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=90) as r:
                r.read()
            return True
        except (OSError, ValueError) as e:
            log("gcode failed (%s): %s" % (script, e))
            return False


def camera(url):
    """A JPEG, or None"""
    try:
        with urllib.request.urlopen(urllib.request.Request(by_ip(url), headers={"Accept": "image/jpeg"}), timeout=4) as r:
            data = r.read(JPEG_MAX + 1)
    except (OSError, ValueError):
        return None
    return data if 4 <= len(data) <= JPEG_MAX and data[:2] == b"\xff\xd8" else None


class Model:
    """detector.py, one request at a time."""

    def __init__(self, python):
        self.python, self.lock, self.process, self.kind = python, threading.Lock(), None, None

    def loaded(self):
        return self.kind if self.process and self.process.poll() is None else ""

    def stop(self):
        with self.lock:
            return self._stop()

    def _stop(self):
        p, self.process, self.kind = self.process, None, None
        if p:
            p.kill()
            p.wait()
            for pipe in (p.stdin, p.stdout):
                try:
                    pipe.close()
                except OSError:
                    pass
        return bool(p)

    def _answer(self, seconds):
        if not select.select([self.process.stdout], [], [], seconds)[0]:
            raise OSError("the detector does not answer")
        line = self.process.stdout.readline()
        if not line:
            raise OSError("the detector stopped")
        return json.loads(line)

    def score(self, kind, jpeg, quad, keep=True):
        """The answer of the detector. OSError: it does not work. ValueError: this picture is not good."""
        with self.lock:
            had = self.loaded()
            try:
                if had != kind:
                    self._stop()
                    self.process = subprocess.Popen([self.python, os.path.join(HERE, "detector.py"), os.path.join(ROOT, "models"), kind],
                                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE)
                    self.kind = kind
                    self._answer(90)
                self.process.stdin.write(json.dumps({"quad": quad, "size": len(jpeg)}).encode() + b"\n" + jpeg)
                self.process.stdin.flush()
                answer = self._answer(60)
            except (OSError, ValueError):
                self._stop()
                raise OSError("cannot run the %s model" % kind)
            if not keep and not had:
                self._stop()
        if "error" in answer:
            raise ValueError(answer["error"])
        return answer


# ---------------------------------------------------------------- the watch

class Watch:
    def __init__(self, data, model):
        self.file, self.alerts = os.path.join(data, "config.json"), os.path.join(data, "alerts")
        os.makedirs(self.alerts, exist_ok=True)
        try:
            with open(self.file, encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, ValueError):
            raw = {}
        self.cfg = merged(DEFAULTS, raw if isinstance(raw, dict) else {})
        self.model, self.printer, self.lock = model, Printer(), threading.RLock()
        self.stop = threading.Event()
        self.base, self.moon_ok, self.cam_ok = "", False, False
        self.state, self.filename = "unknown", ""
        self.printing = self.watching = False
        self.layer = self.layers = 0
        self.seconds = 0.0
        self.last, self.last_at = None, None        # the last answer of the detector
        self.last_score = self.peak = self.total = 0.0
        self.frames = self.above = self.alerts_total = 0
        self.last_alert = self.last_error = ""
        self.recent, self.minutes = collections.deque(maxlen=240), collections.OrderedDict()
        self.new_print()

    def new_print(self):
        self.ignored, self.manual = False, None     # manual: None, True (watch), False (do not), until the end of the print
        self.streak = self.alerts_print = 0
        self.cam_paused = self.check_warned = False
        self.cam_fault = self.safety = self.check = None        # check: (when, command)
        self.cooldown = 0.0

    def save(self, new):
        with self.lock:
            self.cfg = merged(self.cfg, new)
            write_atomic(self.file, json.dumps(self.cfg, indent=2).encode())
            log("settings saved (model %s, action %s)" % (self.cfg["model"], self.cfg["action"]))
            return self.cfg

    # ---- messages

    def italian(self, c):
        return (notifier.language() if c["lang"] == "auto" else c["lang"]) == "it"

    def text(self, c, it, score, why, sample=None):
        name, layer, layers, seconds = sample or (self.filename, self.layer, self.layers, self.seconds)
        if why == "camera":
            lines = ["Camera assente o bloccata" if it else "Camera lost or frozen"]
        else:
            lines = [c["nt_text"] or ("Possibili spaghetti!" if it else "Possible print failure!")]
            if c["nt_risk"]:
                lines.append("%s: %d%%" % ("Rischio" if it else "Risk", int(score * 100 + 0.5)))
        if c["nt_file"] and name:
            lines.append("File: " + name)
        if c["nt_layer"] and layer > 0:
            lines.append("Layer: %d" % layer + ("/%d" % layers if layers > 0 else ""))
        if c["nt_time"] and seconds >= 1:
            lines.append("%s: %dh %02dm" % ("Tempo di stampa" if it else "Print time", seconds // 3600, seconds // 60 % 60))
        if c["nt_action"]:
            what = {"pause": ("pausa", "pause"), "cancel": ("stampa annullata", "print cancelled"),
                    "pause_safe": ("pausa, ugelli spenti tra %d min" % c["safe_minutes"], "pause, nozzles off in %d min" % c["safe_minutes"]),
                    "custom": ("G-code personalizzato", "custom G-code"), "notify": ("solo avviso", "alert only")}[c["action"]]
            lines.append("%s: %s" % (("Azione", what[0]) if it else ("Action", what[1])))
        return "\n".join(lines)

    def send(self, message):
        return notifier.send(message, self.printer.mode == "soc", lambda macro: self.printer.gcode(self.base, macro))

    def send_later(self, message):
        """In the background: the pause never waits for the notifier."""
        def work():
            ok, why = self.send(message)
            log("notifier: queued" if ok else "WARNING: notifier: not sent (%s)" % why)
        threading.Thread(target=work, daemon=True).start()

    def warn(self, c, it, en):
        if c["nt_enabled"] and c["nt_extra"]:
            self.send_later({"title": "OC Spaghetti", "message": it if self.italian(c) else en, "photo": False})

    # ---- alarm

    def photos(self):
        return sorted((n for n in os.listdir(self.alerts) if PHOTO.fullmatch(n)), reverse=True)

    def alarm(self, c, jpeg, score, why):
        now, camera_fault = time.monotonic(), why == "camera"
        with self.lock:
            self.alerts_print += 1
            self.alerts_total += 1
            self.cooldown, self.streak, self.check_warned = now + c["cooldown"], 0, False
            keep = jpeg if self.alerts_print <= ALERTS_PER_PRINT else None
        name = "%s_%s_%03d.jpg" % (time.strftime("%Y%m%d-%H%M%S"), why, int(score * 100 + 0.5))
        path = os.path.join(self.alerts, name)
        try:
            if keep:
                write_atomic(path, keep)
            for old in self.photos()[ALERTS_KEEP:]:
                os.unlink(os.path.join(self.alerts, old))
        except OSError as e:
            log("WARNING: photo not saved: %s" % e)
            keep = None
        if c["nt_enabled"]:         # before the action: Moonraker answers only when the pause is over
            it = self.italian(c)
            message = {"title": "Allarme stampa" if it else "Print alert", "message": self.text(c, it, score, why)}
            if c["nt_macro"] and not camera_fault:
                message["macro"] = c["nt_macro"]
            if c["nt_photo"] and keep and not camera_fault:
                message["image"] = path
            else:
                message["photo"] = c["nt_photo"] and not camera_fault
            self.send_later(message)
        self.printer.gcode(self.base, 'RESPOND TYPE=error MSG="oc-spaghetti: %s"' % (
            "camera lost or frozen" if camera_fault else "print failure detected (risk %.2f)" % score))
        g = {"pause": "PAUSE", "pause_safe": "PAUSE", "cancel": "CANCEL_PRINT", "custom": c["custom_gcode"]}.get(c["action"])
        log("ALERT %s risk=%.3f action=%s" % (why, score, g or "notify only"))
        if g:
            self.printer.gcode(self.base, g)
        with self.lock:
            self.last_alert = name
            if g in ("PAUSE", "CANCEL_PRINT"):
                self.check = (now + 15, g)
            if c["action"] == "pause_safe":
                self.safety = now + c["safe_minutes"] * 60.0

    def look_after(self, c, now, really_printing):
        """What an alarm left to do: nozzles off if nobody answers, and once more if the pause did not work."""
        with self.lock:
            safety, check = self.safety is not None and now >= self.safety, self.check
            if safety:
                self.safety = None
            due = check is not None and now >= check[0]
            if due:
                self.check = None
        if safety:
            for name in ("extruder", "extruder1", "extruder2", "extruder3"):
                self.printer.gcode(self.base, "SET_HEATER_TEMPERATURE HEATER=%s TARGET=0" % name)
            self.printer.gcode(self.base, 'RESPOND TYPE=error MSG="oc-spaghetti: no answer after the alert, nozzle heaters off (bed kept warm)"')
            log("safety: nozzle heaters off")
            self.warn(c, "Nessuna risposta dopo l'allarme: ugelli spenti, piatto ancora caldo",
                      "No answer after the alert: nozzles off, bed still warm")
        if due and really_printing:
            log("WARNING: %s not confirmed, once more" % check[1])
            if not self.check_warned:
                self.check_warned = True
                self.warn(c, "ATTENZIONE: la stampante sta ancora stampando dopo l'allarme, riprovo",
                          "WARNING: the printer is still printing after the alert, retrying")
            self.printer.gcode(self.base, check[1])
            with self.lock:
                self.check = (time.monotonic() + 30, check[1])

    # ---- one round

    def follow(self, c):
        """Reads the printer. True if the print must be watched."""
        base = self.printer.base(c["moonraker_url"])
        got = self.printer.print_stats(base)
        with self.lock:
            self.base, self.moon_ok = base, got is not None
            state, started = (got["state"], got["started"]) if got else (self.state, self.printing)   # no answer: as before
            busy = state in ("printing", "paused")
            if got:
                if (not busy and self.state in ("printing", "paused")) or (busy and got["file"] != self.filename):
                    self.new_print()
                self.filename, self.layer, self.layers, self.seconds = got["file"], got["layer"], got["layers"], got["seconds"]
            self.state, self.printing = state, state == "printing" and started
            if state != "paused":
                self.safety = None
            if got and state != "printing":
                self.check = None               # the pause worked: printing again later is the user's own choice
            self.watching = bool(c["enabled"] and state == "printing" and not self.ignored and self.manual is not False
                                 and (started or self.manual))
        self.look_after(c, time.monotonic(), got is not None and state == "printing")
        return self.watching

    def camera_fault(self, c, jpeg, why, now):
        with self.lock:
            self.cam_ok, self.streak, self.last_error = False, 0, why
            self.cam_fault = now if self.cam_fault is None else self.cam_fault
            act = c["camera_loss_pause"] and not self.cam_paused and now - self.cam_fault >= c["camera_grace"]
            self.cam_paused = self.cam_paused or act
        if act:
            self.alarm(dict(c, action="pause"), jpeg, 0.0, "camera")

    def run(self):
        last_hash = frozen = idle = None
        while not self.stop.is_set():
            c, t0 = self.cfg, time.monotonic()
            if not self.follow(c):
                self.streak, self.cam_fault, frozen = 0, None, None
                idle = t0 if idle is None else idle
                if t0 - idle > 30 and self.model.loaded() and self.model.stop():
                    log("model unloaded")
                self.stop.wait(2)
                continue
            idle, jpeg, now = None, camera(c["camera_url"]), time.monotonic()
            digest = hashlib.blake2b(jpeg).digest() if jpeg else None
            frozen = (now if frozen is None else frozen) if jpeg and digest == last_hash else None
            last_hash = digest
            if not jpeg or (frozen is not None and now - frozen > 10):
                self.camera_fault(c, jpeg, "camera frozen" if jpeg else "camera not answering", now)
                self.stop.wait(2)
                continue
            try:
                r = self.model.score(c["model"], jpeg, c["quad"])
            except (OSError, ValueError) as e:
                with self.lock:
                    self.cam_ok, self.last_error = True, str(e)
                self.stop.wait(5 if isinstance(e, OSError) else c["interval"])
                continue
            with self.lock:
                score = r["score"]
                self.cam_ok, self.cam_fault, self.last_error = True, None, ""
                self.last, self.last_at, self.last_score = r, now, score
                self.frames += 1
                self.total += score
                self.peak = max(self.peak, score)
                high = score >= c["threshold"]
                self.above += high
                self.streak = self.streak + 1 if high else 0
                self.recent.append((now, score))
                minute = int(time.time() // 60)
                n, total, top = self.minutes.get(minute, (0, 0.0, 0.0))
                self.minutes[minute] = (n + 1, total + score, max(top, score))
                while len(self.minutes) > 1440:
                    self.minutes.popitem(last=False)
                fire = self.streak >= c["consecutive"] and now >= self.cooldown
            if fire:
                self.alarm(c, jpeg, score, "risk")
            self.stop.wait(max(0.01, c["interval"] - (time.monotonic() - t0)))

    # ---- page

    def test_frame(self):
        """The frame of now with the saved settings, and no action."""
        jpeg = camera(self.cfg["camera_url"])
        if not jpeg:
            raise ConnectionError("camera not answering")
        return self.model.score(self.cfg["model"], jpeg, self.cfg["quad"], keep=False)

    def status(self):
        with self.lock:
            now, r = time.monotonic(), self.last or {}
            return {
                "version": VERSION, "mode": self.printer.mode, "moonraker": self.base, "moonraker_ok": self.moon_ok,
                "printer_state": self.state, "filename": self.filename, "printing": self.printing, "watching": self.watching,
                "camera_ok": self.cam_ok, "model_loaded": self.model.loaded(), "ignored": self.ignored,
                "manual": {None: "auto", True: "on", False: "off"}[self.manual], "score": self.last_score,
                "score_age": now - self.last_at if self.last_at else -1, "streak": self.streak,
                "decode_ms": round(r.get("decode_ms", 0)), "infer_ms": round(r.get("infer_ms", 0)), "tiles": r.get("tiles", 0),
                "frame_w": r.get("width", 0), "frame_h": r.get("height", 0),
                "best_tile": [round(v, 1) for v in r.get("tile", [0] * 8)], "cooldown_left": max(0, self.cooldown - now),
                "safety_left": max(0, (self.safety or 0) - now), "alerts_print": self.alerts_print,
                "last_alert": self.last_alert, "last_error": self.last_error, "frames": self.frames, "above": self.above,
                "alerts_total": self.alerts_total, "avg": self.total / self.frames if self.frames else 0, "peak": self.peak}

    def history(self):
        with self.lock:
            now, first = time.monotonic(), time.time() // 60 - 1440
            return {"recent": [[round(t - now, 1), round(s, 3)] for t, s in self.recent],
                    "minutes": [[m * 60, round(total / n, 3), round(top, 3)]
                                for m, (n, total, top) in self.minutes.items() if m > first]}

    def command(self, cmd):
        if cmd not in ("ignore", "watch", "stop", "start", "resume"):
            return False
        with self.lock:
            if cmd == "ignore":
                self.ignored = True
            elif cmd == "watch":
                self.ignored, self.manual = False, None
            elif cmd == "stop":
                self.manual = False
            elif cmd == "start":
                self.ignored, self.manual = False, True
            else:
                self.safety, self.check, self.cooldown = None, None, time.monotonic() + self.cfg["cooldown"]
            if cmd in ("ignore", "stop", "resume"):
                self.streak = 0
        if cmd in ("ignore", "stop"):
            log("detection: %s until the end of the print" % cmd)
        return cmd != "resume" or self.printer.gcode(self.printer.base(self.cfg["moonraker_url"]), "RESUME")

    def test_message(self):
        """What an alert shows: the text in the console of Mainsail, the macro, the message. The macro only with the printer
        at rest, and never one that pauses, cancels or stops."""
        c = self.cfg
        run, words = "", c["nt_macro"].replace(";", " ").split()
        if words:
            run = ("skipped" if words[0].upper() in ("PAUSE", "CANCEL_PRINT", "M25", "M112") else
                   "run" if self.state in ("standby", "complete", "cancelled") else "busy")

        def console():
            self.printer.gcode(self.base, 'RESPOND TYPE=error MSG="oc-spaghetti: TEST, print failure detected (risk %.2f)"' % c["threshold"])
            if run == "run":
                self.printer.gcode(self.base, c["nt_macro"])
        threading.Thread(target=console, daemon=True).start()
        it = self.italian(c)
        sample = (self.filename or "test.gcode", self.layer or 12, self.layers if self.layer else 200, self.seconds if self.seconds >= 1 else 4980)
        ok, why = self.send({"title": "PROVA - Allarme stampa" if it else "TEST - Print alert",
                             "message": self.text(c, it, c["threshold"], "risk", sample), "photo": c["nt_photo"]})
        return {"sent": ok, "reason": why, "macro": run}


class Handler(BaseHTTPRequestHandler):
    watch, screen, timeout = None, None, 15

    def log_message(self, *args):
        pass

    def reply(self, code, body, kind="application/json"):
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def file(self, path, kind):
        try:
            with open(path, "rb") as f:
                body = f.read()
        except OSError:
            return self.reply(404, {"error": "not found"})
        return self.reply(200, body, kind)

    def do_GET(self):
        path, w = urllib.parse.urlsplit(self.path).path, self.watch
        if path in ("/", "/index.html"):
            return self.file(os.path.join(ROOT, "web", "index.html"), "text/html; charset=utf-8")
        if path.startswith("/alerts/") and PHOTO.fullmatch(path[8:]):
            return self.file(os.path.join(w.alerts, path[8:]), "image/jpeg")
        if path == "/api/frame":
            jpeg = camera(w.cfg["camera_url"])
            return self.reply(200, jpeg, "image/jpeg") if jpeg else self.reply(502, {"error": "camera not answering"})
        if path == "/api/screen":
            return self.reply(200, self.screen.for_web(self.screen.fresh()))
        work = {"/api/status": w.status, "/api/history": w.history, "/api/config": lambda: w.cfg, "/api/alerts": w.photos}.get(path)
        return self.reply(200, work()) if work else self.reply(404, {"error": "not found"})

    def do_POST(self):
        path, w = urllib.parse.urlsplit(self.path).path, self.watch
        try:
            size = int(self.headers.get("Content-Length") or 0)
            if not 0 <= size <= 65536:
                self.close_connection = True
                raise ValueError
            data = json.loads(self.rfile.read(size) or b"{}")
            if not isinstance(data, dict):
                raise ValueError
        except ValueError:
            return self.reply(400, {"error": "bad json"})
        if path == "/api/config":
            try:
                return self.reply(200, w.save(data))
            except OSError:
                return self.reply(500, {"error": "cannot save"})
        if path == "/api/action":
            return self.reply(200, w.status()) if w.command(data.get("cmd")) else self.reply(400, {"error": "action failed"})
        if path == "/api/notify-test":
            return self.reply(200, w.test_message())
        if path == "/api/screen":
            try:
                return self.reply(200, self.screen.for_web(self.screen.set(data)))
            except ValueError as e:
                return self.reply(400, {"error": str(e)})
            except OSError:
                return self.reply(500, {"error": "cannot save"})
        if path == "/api/test":
            try:
                r = w.test_frame()
            except ConnectionError as e:
                return self.reply(502, {"error": str(e)})
            except (OSError, ValueError) as e:
                return self.reply(500, {"error": str(e)})
            return self.reply(200, {"score": r["score"], "tiles": r["tiles"], "decode_ms": round(r["decode_ms"]),
                                    "infer_ms": round(r["infer_ms"]), "best_tile": [round(v, 1) for v in r["tile"]]})
        if path == "/api/alerts/clear":
            for name in w.photos():
                try:
                    os.unlink(os.path.join(w.alerts, name))
                except OSError:
                    pass
            return self.reply(200, w.photos())
        return self.reply(404, {"error": "not found"})


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--data-dir", default=os.path.expanduser("~/printer_data/oc_spaghetti_data"))
    p.add_argument("--port", type=int, default=8793)
    p.add_argument("--python", default=os.path.expanduser("~/oc_spaghetti_venv/bin/python"), help="the one with ncnn")
    p.add_argument("--remove-page", action="store_true", help="take the page off the touchscreen, and end")
    a = p.parse_args()
    if a.remove_page:
        try:
            print(ask(printer_ip(), API_PORT, "cmd/oc-happyscreen", json.dumps({"remove": PAGE}).encode()).get("stdout", "").strip())
        except (OSError, ValueError):
            pass                # no page there, or the printer is off
        return
    try:
        os.nice(10)             # Klipper comes first
    except OSError:
        pass
    Handler.watch = w = Watch(a.data_dir, Model(a.python))
    Handler.screen = Screen(w, VERSION, os.path.join(a.data_dir, "screen.json"), printer_ip, log, API_PORT)
    server = ThreadingHTTPServer(("0.0.0.0", a.port), Handler)
    server.daemon_threads = True

    def forever():
        while not w.stop.is_set():
            try:
                w.run()
            except Exception as e:      # the watch must not stop for one bad moment
                log("ERROR: %s: %s" % (type(e).__name__, e))
                w.stop.wait(5)
    threading.Thread(target=forever, daemon=True).start()
    Handler.screen.start()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: threading.Thread(target=server.shutdown, daemon=True).start())
    log("%s, web page on port %d" % (VERSION, a.port))
    server.serve_forever()
    w.stop.set()
    w.model.stop()
    log("stopped")


if __name__ == "__main__":
    main()
