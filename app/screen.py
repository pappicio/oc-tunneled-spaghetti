"""What the page of OC Spaghetti on the printer's touchscreen shows and does."""
from happypage import HappyPage

PAGE = "oc-spaghetti"
PARTS = {
    "risk": ("bar", "Risk now", {}),
    "enabled": ("switch", "Detection during the prints", {}),
    "print": ("switch", "Watch this print", {}),
    "resume": ("button", "Resume print", {"colour": "success", "confirm": "Tap again to resume the print"}),
    "test": ("button", "Test the picture of now", {}),
    "notify": ("button", "Test notification", {}),
}
WHY = {"not_found": "no notifier found", "disabled": "switched off in the notifier", "no_services": "no service is on in the notifier",
       "service_off": "the notifier is off"}


class Screen(HappyPage):
    def __init__(self, watch, version, path, printer, log, port):
        self.watch = watch
        super().__init__(PAGE, "oc-spaghetti-screen", "oc_spaghetti", version, path, printer, lambda: watch.base, log, watch.stop, port)

    def parts(self):
        return PARTS

    def values(self):
        s = self.watch.status()
        return {"risk": round(s["score"] * 100) if 0 <= s["score_age"] < 30 else 0, "enabled": self.watch.cfg["enabled"],
                "print": not s["ignored"] and s["manual"] != "off"}

    def hidden(self):
        state = self.watch.status()["printer_state"]
        return ["resume"] * (state != "paused") + ["print"] * (state not in ("printing", "paused") or not self.watch.cfg["enabled"])

    def line(self):
        s, c = self.watch.status(), self.watch.cfg
        paused = s["printer_state"] == "paused"
        if not s["moonraker_ok"]:
            return "Moonraker is not answering", "danger"
        if s["alerts_print"] and s["last_alert"] and s["printer_state"] in ("printing", "paused"):
            at, risk = s["last_alert"][9:13], s["last_alert"][-7:-4]        # 20261228-140530_risk_093.jpg
            return "ALERT at %s:%s: risk %d%%%s" % (at[:2], at[2:], int(risk), ", the print is paused" * paused), "danger"
        if not c["enabled"]:
            return "Detection is off", "warning"
        if s["ignored"] or s["manual"] == "off":
            return "Not watching until this print ends", "warning"
        if not s["watching"]:
            return "The print is paused" if paused else "Waiting for a print", "dim"
        if s["last_error"]:
            return s["last_error"][:1].upper() + s["last_error"][1:], "danger"
        if not 0 <= s["score_age"] < 30:
            return "Watching: the first picture is on its way", "dim"
        return "Watching" if s["score_age"] < 15 else "Watching, last check %d s ago" % s["score_age"], \
            "warning" if s["score"] >= c["threshold"] else "success"

    def tap(self, ident, value):
        s = self.watch.status()
        if ident == "enabled":
            self.watch.save({"enabled": value})
        elif ident == "print":
            self.watch.command(("watch" if s["ignored"] or s["manual"] == "off" else "start") if value else "stop")
        elif ident == "resume":
            if s["printer_state"] != "paused":
                raise ValueError("The print is not paused")
            self.later("Resuming...", lambda: ("Resumed", "success") if self.watch.command("resume") else ("It did not resume", "danger"))
        elif ident == "test":
            self.later("Testing: a few seconds...", self.test)
        else:
            self.later("Sending...", self.notify)

    def test(self):
        risk, limit = self.watch.test_frame()["score"], self.watch.cfg["threshold"]
        return "Test: risk %d%%, the alert is at %d%%" % (round(risk * 100), round(limit * 100)), "warning" if risk >= limit else "success"

    def notify(self):
        r = self.watch.test_message()
        return ("Notification sent", "success") if r["sent"] else ("Not sent: %s" % WHY.get(r["reason"], r["reason"]), "danger")
