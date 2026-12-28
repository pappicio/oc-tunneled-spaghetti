"""The page of the touchscreen: the choice, the agent and what it asks for.   python3 tests/test_happyscreen.py"""
import json, os, subprocess, sys, tempfile, threading, time, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
bad, PAGE = [], "oc-spaghetti"
board = {"value": "", "pages": [], "up": True}
printer = {"state": "standby", "gcode": [], "events": [], "camera": True, "frame": 0}
screen = {"agent": None, "ask": [], "answers": [], "links": 0}


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "   %s" % (detail,)))
    if not ok: bad.append(name)


def wait(test, seconds=9):
    end = time.time() + seconds
    while time.time() < end and not test(): time.sleep(0.05)
    return test()


class Fake(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def out(self, body, code=200):
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def body(self): return self.rfile.read(int(self.headers["Content-Length"])).decode()


class Api(Fake):
    def do_GET(self):
        if not board["up"]: return self.out({}, 503)
        self.out({"value": board["value"]} if board["value"] else {}, 200 if board["value"] else 404)
    def do_POST(self):
        raw = self.body()
        if self.path == "/api/cmd/oc-happyscreen":
            board["pages"].append(json.loads(raw)); return self.out({"success": True, "stdout": "page %s\n" % list(json.loads(raw))[0]})
        board["value"] = raw; self.out({"success": True})


class Moon(Fake):
    def frame(self):
        head = self.rfile.read(2); size = head[1] & 0x7F
        size = int.from_bytes(self.rfile.read(2), "big") if size == 126 else size
        mask = self.rfile.read(4)
        if head[0] & 15 != 1: self.rfile.read(size); return self.frame()        # "are you there?"
        return json.loads(bytes(b ^ mask[k & 3] for k, b in enumerate(self.rfile.read(size))))
    def tell(self, message):
        raw = json.dumps(message).encode()
        self.wfile.write(b"\x81" + (bytes([len(raw)]) if len(raw) < 126 else b"\x7e" + len(raw).to_bytes(2, "big")) + raw); self.wfile.flush()
    def do_GET(self):
        if self.path == "/websocket":
            self.send_response(101); self.end_headers(); self.close_connection = True
            screen["agent"] = self.frame()["params"]; screen["links"] += 1; me = screen["links"]
            self.tell({"jsonrpc": "2.0", "result": {"connection_id": 1}, "id": 1})
            while screen["links"] == me:
                if screen["ask"]:
                    self.tell(dict(screen["ask"].pop(0), jsonrpc="2.0", id=77)); screen["answers"].append(self.frame())
                time.sleep(0.02)
            return None
        if self.path == "/status": return self.out(b"on")
        if self.path == "/api/host": return self.out({"app": "opencreator_notifier", "host": "sbc"})
        if self.path.startswith("/?action"):
            printer["frame"] += 1; return self.out(b"\xff\xd8 %d" % printer["frame"]) if printer["camera"] else self.out({}, 503)
        self.out({"result": {"status": {"print_stats": {"state": printer["state"], "filename": "a.gcode", "filament_used": 5, "print_duration": 60, "info": {}}}}})
    def do_POST(self):
        body = json.loads(self.body())
        if self.path == "/api/plugin-event": printer["events"].append(body); return self.out({"ok": True, "accepted": True})
        printer["gcode"].append(body["script"])
        printer["state"] = {"PAUSE": "paused", "RESUME": "printing"}.get(body["script"], printer["state"]); self.out({"result": "ok"})


def serve(kind):
    s = ThreadingHTTPServer(("127.0.0.1", 0), kind); threading.Thread(target=s.serve_forever, daemon=True).start(); return s.server_port


api, moon = serve(Api), serve(Moon)
data, F = tempfile.mkdtemp(), "http://127.0.0.1:%d" % moon
risk, stub = data + "/risk", data + "/stub.py"
with open(stub, "w") as f: f.write("""#!%s -u
import json, sys
print('{"ready": true}', flush=True)
for line in iter(sys.stdin.buffer.readline, b""):
    sys.stdin.buffer.read(json.loads(line)["size"])
    print(json.dumps({"score": float(open(%r).read()), "tiles": 1, "width": 8, "height": 8, "tile": [0] * 8, "decode_ms": 1, "infer_ms": 2}), flush=True)
""" % (sys.executable, risk))
os.chmod(stub, 0o755)


def score(v):
    with open(risk + ".t", "w") as f: f.write(str(v))
    os.replace(risk + ".t", risk)


score(0.12)
with open(data + "/config.json", "w") as f: json.dump({"camera_url": F + "/?action=snapshot", "interval": 1, "consecutive": 2, "lang": "en"}, f)
env = dict(os.environ, OC_MODE_MONITOR=F, OC_LOCAL_MOONRAKER=F, OC_NOTIFIER_PORT=str(moon), HOME=data, OC_PRINTER_HOST="127.0.0.1", OC_PRINTER_API_PORT=str(api))
service = subprocess.Popen([sys.executable, "-B", ROOT + "/app/oc_spaghetti.py", "--data-dir", data, "--port", "18793", "--python", stub],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)


def call(path, body=None):
    r = urllib.request.Request("http://127.0.0.1:18793" + path, None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=20) as x: return x.status, json.load(x)
    except urllib.error.HTTPError as e: return e.code, json.load(e)
    except OSError: return 0, {}


def touch(method, **params):
    count = len(screen["answers"]); screen["ask"].append({"method": method, "params": params})
    wait(lambda: len(screen["answers"]) > count); return screen["answers"][-1]


def state(): return touch("state")["result"]
def line(text, seconds=9): return wait(lambda: text in state()["line"]["text"], seconds)


ALL = ["risk", "enabled", "print", "resume", "test", "notify"]
try:
    check("starts", wait(lambda: call("/api/screen")[0] == 200, 20))
    check("off until it is wanted", call("/api/screen")[1] == {"rev": 0, "on": False, "items": [], "note": "", "parts": call("/api/screen")[1]["parts"]}
          and [p["id"] for p in call("/api/screen")[1]["parts"]] == ALL and not board["pages"]
          and not board["value"] and screen["agent"] is None, (board, screen))
    got = call("/api/screen", {"on": True})[1]
    check("switched on: everything, the page is put there", got["on"] and got["items"] == ALL
          and wait(lambda: board["pages"] == [{"install": PAGE}] and json.loads(board["value"])["on"]), (got, board))
    check("signed up to Moonraker", wait(lambda: screen["agent"]) and screen["agent"]["client_name"] == "oc_spaghetti")
    b = touch("buttons")["result"]
    check("parts", [(i["id"], i["kind"]) for i in b["items"]] == [("risk", "bar"), ("enabled", "switch"), ("print", "switch"), ("resume", "button"),
                                                                  ("test", "button"), ("notify", "button")] and b["items"][3]["confirm"], b)
    check("waiting", line("Waiting for a print") and sorted(state()["hidden"]) == ["print", "resume"], state())
    touch("tap", id="test")
    check("test", line("risk 12%, the alert is at 75%"), state())
    touch("tap", id="notify")
    check("notification", line("Notification sent") and len(printer["events"]) == 1, state())
    check("no resume without a pause", "not paused" in touch("tap", id="resume").get("error", {}).get("message", "") and "RESUME" not in printer["gcode"])
    printer["state"] = "printing"
    check("watching", line("Watching", 15) and wait(lambda: state()["values"]["risk"] == 12) and state()["values"] == {"risk": 12, "enabled": True, "print": True}
          and state()["hidden"] == ["resume"], state())
    touch("tap", id="print", value=False)
    check("not this print", line("Not watching") and not state()["values"]["print"] and wait(lambda: not call("/api/status")[1]["watching"]))
    touch("tap", id="print", value=True)
    check("this print again", line("Watching") and state()["values"]["print"] and wait(lambda: call("/api/status")[1]["watching"]))
    touch("tap", id="enabled", value=False)
    check("detection off, and saved", line("Detection is off") and call("/api/config")[1]["enabled"] is False and "print" in state()["hidden"], state())
    touch("tap", id="enabled", value=True)
    printer["camera"] = False
    check("camera missing is said", line("Camera not answering"), state())
    printer["camera"] = True; score(0.91)
    check("alert, paused", line("ALERT at", 15) and line("risk 91%, the print is paused") and state()["hidden"] == [], state())
    touch("tap", id="resume")
    check("resume", wait(lambda: "RESUME" in printer["gcode"]) and line("Resumed"), (state(), printer["gcode"]))
    score(0.1)
    check("and it is not paused once more", not wait(lambda: printer["gcode"].count("PAUSE") > 1, 17) and printer["state"] == "printing", printer["gcode"])
    check("wrong requests", all("error" in touch(m, **a) for m, a in (("tap", {"id": "zz"}), ("tap", {"id": "risk", "value": 3}), ("tap", {"id": "enabled"}), ("config", {}))))
    call("/api/screen", {"items": ["risk"]})
    check("not ticked, not there", "error" in touch("tap", id="enabled", value=False) and [i["id"] for i in touch("buttons")["result"]["items"]] == ["risk"])
    check("wrong choices", [call("/api/screen", b)[0] for b in ({}, {"items": ["zz"]}, {"items": ["risk", "risk"]}, {"items": "x"}, {"on": 1}, {"items": [3]})] == [400] * 6)
    rev = call("/api/screen")[1]["rev"]
    board["value"] = json.dumps({"rev": rev + 5, "on": True, "items": ["test"]})
    touch("state", opened=True)
    check("the other plugin changed them: read when the page opens", wait(lambda: state()["rev"].startswith("%d." % (rev + 5))))
    call("/api/screen", {"on": False}); links = screen["links"]
    check("switched off: page away, choice kept", wait(lambda: board["pages"][-1] == {"remove": PAGE}) and call("/api/screen")[1]["items"] == ["test"], board)
    screen["links"] += 1; time.sleep(3)
    check("and no agent any more", screen["links"] == links + 1)
    board["pages"].clear()
    subprocess.run([sys.executable, "-B", ROOT + "/app/oc_spaghetti.py", "--remove-page"], env=env, timeout=30)
    check("uninstall takes the page away", board["pages"] == [{"remove": PAGE}], board)
finally:
    service.terminate(); log = service.communicate()[0]
check("no errors in the log", "Traceback" not in log and "ERROR" not in log, log[-1500:])
print("ALL OK" if not bad else "FAILED: " + ", ".join(bad)); sys.exit(bool(bad))
