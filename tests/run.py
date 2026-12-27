#!/usr/bin/env python3
"""Runs the service against a fake printer, camera and notifier.
python3 tests/run.py                 the score is decided by the test
python3 tests/run.py VENV/bin/python  also a real picture through the real models"""
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
bad, tmp = [], tempfile.mkdtemp(prefix="oc-spaghetti-test-")
fake = {"state": "standby", "used": 0, "file": "a.gcode", "up": True, "frame": 0, "camera": True, "mode": b"on",
        "gcode": [], "events": [], "obey": True, "frozen": False}


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "   %s" % (detail,)))
    if not ok:
        bad.append(name)


def wait(test, seconds=10):
    end = time.time() + seconds
    while time.time() < end and not test():
        time.sleep(0.05)
    return test()


class Fake(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def out(self, body, code=200):
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/status":
            return self.out(fake["mode"])
        if self.path == "/api/host":
            return self.out({"app": "opencreator_notifier", "host": "sbc"})
        if self.path.startswith("/?action"):
            if not fake["camera"]:
                return self.out(b"no", 503)
            fake["frame"] += not fake["frozen"]
            return self.out(b"\xff\xd8 %d" % fake["frame"])
        if not fake["up"]:
            return self.out(b"no", 503)
        return self.out({"result": {"status": {"print_stats": {"state": fake["state"], "filename": fake["file"], "filament_used": fake["used"],
                                                               "print_duration": 3700, "info": {"current_layer": 3 if fake["used"] else 0, "total_layer": 9}}}}})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/plugin-event":
            if "image" in body:
                body["there"] = os.path.exists(body["image"])
            fake["events"].append(body)
            return self.out({"ok": True, "accepted": True})
        script = body["script"]
        fake["gcode"].append(script)
        if fake["obey"]:
            fake["state"] = {"PAUSE": "paused", "CANCEL_PRINT": "cancelled", "RESUME": "printing"}.get(script, fake["state"])
        return self.out({"result": "ok"})


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
threading.Thread(target=server.serve_forever, daemon=True).start()
F = "http://127.0.0.1:%d" % server.server_port
risk, stub = os.path.join(tmp, "risk"), os.path.join(tmp, "stub.py")
with open(stub, "w") as f:
    f.write("""#!%s -u
import json, sys
print('{"ready": true}', flush=True)
for line in iter(sys.stdin.buffer.readline, b""):
    sys.stdin.buffer.read(json.loads(line)["size"])
    s = float(open(%r).read())
    if s < 0: sys.exit(1)
    print(json.dumps({"score": s, "tiles": 1, "width": 8, "height": 8, "tile": [0] * 8, "decode_ms": 1, "infer_ms": 2}), flush=True)
""" % (sys.executable, risk))
os.chmod(stub, 0o755)


def score(v):
    with open(risk + ".t", "w") as f:
        f.write(str(v))
    os.replace(risk + ".t", risk)


score(0.1)
data = os.path.join(tmp, "data")
os.makedirs(data)
with open(os.path.join(data, "config.json"), "w") as f:
    json.dump({"camera_url": F + "/?action=snapshot", "interval": 1, "consecutive": 2, "cooldown": 0, "lang": "en"}, f)
service = subprocess.Popen([sys.executable, "-B", os.path.join(ROOT, "app", "oc_spaghetti.py"), "--data-dir", data, "--port", "18793", "--python", stub],
                           env=dict(os.environ, OC_MODE_MONITOR=F, OC_LOCAL_MOONRAKER=F, OC_NOTIFIER_PORT=str(server.server_port), HOME=tmp),
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)


def call(path, body=None):
    raw = None if body is None else body if isinstance(body, bytes) else json.dumps(body).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:18793" + path, data=raw), timeout=30) as r:
            text = r.read()
            return r.status, json.loads(text) if path.startswith("/api") and path != "/api/frame" else text
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def now():
    return call("/api/status")[1]


def fresh(name, **settings):
    """A new print, being watched."""
    score(0.1)
    fake.update(state="standby", obey=True, camera=True, frozen=False, up=True)
    wait(lambda: now()["printer_state"] == "standby")
    call("/api/config", dict({"action": "pause", "nt_macro": "", "cooldown": 0, "camera_loss_pause": False}, **settings))
    fake["gcode"].clear()
    fake["events"].clear()
    fake.update(state="printing", used=5, file=name)
    return wait(lambda: now()["watching"] and now()["score_age"] >= 0 and now()["filename"] == name)


try:
    def up():
        try:
            return call("/api/status")[0] == 200
        except OSError:
            return False
    check("starts", wait(up) and b"OC Spaghetti" in call("/")[1])
    check("printer read, nothing to watch", wait(lambda: now()["moonraker_ok"]) and not now()["watching"] and now()["model_loaded"] == "")
    fake.update(state="printing", used=0)
    time.sleep(2.5)
    check("heating: not watched yet", now()["printer_state"] == "printing" and not now()["watching"])
    check("a good print", fresh("good.gcode") and now()["model_loaded"] == "standard" and now()["score"] == 0.1 and not fake["gcode"])
    score(0.9)
    check("spaghetti: pause", wait(lambda: "PAUSE" in fake["gcode"]), fake["gcode"])
    check("message with the photo", wait(lambda: fake["events"]) and fake["events"][0]["there"] and fake["events"][0]["message"] ==
          "Possible print failure!\nRisk: 90%\nFile: good.gcode\nLayer: 3/9\nAction: pause" and fake["events"][0]["source"] == "oc-spaghetti", fake["events"])
    photos = call("/api/alerts")[1]
    check("photo in the page", len(photos) == 1 and call("/alerts/" + photos[0])[1][:2] == b"\xff\xd8")
    check("only photos", [call(p)[0] for p in ("/alerts/..%2fconfig.json", "/alerts/../config.json", "/alerts/x.txt", "/x")] == [404] * 4)
    score(0.1)
    check("resume from the page", call("/api/action", {"cmd": "resume"})[0] == 200 and "RESUME" in fake["gcode"] and wait(lambda: now()["watching"]))

    fresh("again.gcode")
    fake["obey"] = False
    score(0.9)
    wait(lambda: "PAUSE" in fake["gcode"])
    score(0.1)
    check("pause without effect: once more", wait(lambda: fake["gcode"].count("PAUSE") >= 2, 25) and any("still printing" in e["message"] for e in fake["events"]))
    fresh("ignored.gcode")
    call("/api/action", {"cmd": "ignore"})
    score(0.95)
    time.sleep(3.5)
    check("ignored until the end of the print", not any("PAUSE" in g for g in fake["gcode"]) and now()["ignored"])
    check("the next print is watched again", fresh("next.gcode") and not now()["ignored"])
    fresh("notify.gcode", action="notify", cooldown=600)
    score(0.9)
    check("alert only", wait(lambda: fake["events"]) and not any("PAUSE" in g for g in fake["gcode"]))
    fake["mode"] = b"off"
    call("/api/config", {"moonraker_url": F})
    wait(lambda: now()["mode"] == "soc")
    fresh("soc.gcode", action="cancel", nt_macro="MYMACRO")
    score(0.9)
    check("SoC mode: cancelled, the macro runs on the printer", wait(lambda: {"CANCEL_PRINT", "MYMACRO"} <= set(fake["gcode"]))
          and "macro" not in fake["events"][0], fake["gcode"])
    fake["mode"] = b"on"

    fresh("camera.gcode")
    fake["camera"] = False
    check("camera missing", wait(lambda: now()["last_error"] == "camera not answering") and not now()["camera_ok"])
    fake.update(camera=True, frozen=True)
    check("camera frozen", wait(lambda: now()["last_error"] == "camera frozen", 18))
    fake["frozen"] = False
    check("camera back", wait(lambda: now()["camera_ok"] and now()["last_error"] == ""))
    fake["up"] = False
    time.sleep(2.5)
    check("Moonraker missing for a moment: still watching", now()["watching"] and not now()["moonraker_ok"])
    fake["up"] = True
    score(-1)
    check("detector dead: said, not hidden", wait(lambda: "cannot run" in now()["last_error"]))
    score(0.2)
    check("and started again", wait(lambda: now()["last_error"] == "" and now()["score"] == 0.2, 15), now())

    check("test of the page", call("/api/test", {})[1]["score"] == 0.2 and call("/api/frame")[1][:2] == b"\xff\xd8")
    fake["events"].clear()
    def test(state, macro):
        fake.update(state=state)
        wait(lambda: now()["printer_state"] == state)
        call("/api/config", {"nt_macro": macro})
        fake["gcode"].clear()
        fake["events"].clear()
        answer = call("/api/notify-test", {})[1]
        wait(lambda: len(fake["gcode"]) >= (2 if answer["macro"] == "run" else 1))
        time.sleep(0.3)
        return answer, ["TEST" if "TEST" in g else g for g in fake["gcode"]]
    check("test message", test("standby", "") == ({"sent": True, "reason": "", "macro": ""}, ["TEST"]) and fake["events"][0]["title"] == "TEST - Print alert")
    check("test: console, then the macro", test("standby", "MY_ALERT A=1") == ({"sent": True, "reason": "", "macro": "run"}, ["TEST", "MY_ALERT A=1"]), fake["gcode"])
    check("test: the macro goes once", "macro" not in fake["events"][0])
    check("test: never PAUSE", test("standby", "pause") == ({"sent": True, "reason": "", "macro": "skipped"}, ["TEST"]), fake["gcode"])
    check("test during a print: no macro", test("printing", "MY_ALERT") == ({"sent": True, "reason": "", "macro": "busy"}, ["TEST"]), fake["gcode"])
    before = call("/api/config")[1]
    after = call("/api/config", {"interval": 99, "threshold": "x", "action": "boom", "quad": [1, 2], "camera_url": "file:///etc/passwd", "model": 5, "lang": []})
    check("bad settings", after[0] == 200 and after[1] == dict(before, interval=30.0), after)
    check("wrong requests", [call(p, b)[0] for p, b in (("/api/config", b"{"), ("/api/config", b"[]"), ("/api/action", {}), ("/api/x", {}))] == [400, 400, 400, 404])
    hist = call("/api/history")[1]
    check("history", hist["recent"] and max(m[2] for m in hist["minutes"]) >= 0.9)
    check("photos deleted", call("/api/alerts/clear", {})[1] == [])
    service.terminate()
    log = service.communicate(timeout=10)[0]
    check("stops, without errors", service.returncode == 0 and "Traceback" not in log and "ERROR" not in log, log[-2000:])
finally:
    service.kill()

if len(sys.argv) > 1:
    p = subprocess.run([sys.argv[1], "-c", "import sys,io; from PIL import Image; b=io.BytesIO(); Image.new('RGB',(1280,720),(40,40,44)).save(b,'JPEG'); sys.stdout.buffer.write(b.getvalue())"], stdout=subprocess.PIPE)
    sys.path.insert(0, os.path.join(ROOT, "app"))
    import oc_spaghetti
    for kind in ("standard", "light"):
        m = oc_spaghetti.Model(sys.argv[1])
        r = m.score(kind, p.stdout, oc_spaghetti.DEFAULTS["quad"])
        check("real %s model: an empty plate is not spaghetti" % kind, 0 <= r["score"] < 0.5, r)
        m.stop()
print("ALL OK" if not bad else "FAILED: " + ", ".join(bad))
sys.exit(bool(bad))
