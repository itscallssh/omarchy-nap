"""Telling apart several copies of one app: numbers, selectors, titles."""
import os
import sys
import tempfile
import threading
import time
import unittest

# napd reads these when it is imported; keep them away from the real session.
_TMP = tempfile.mkdtemp(prefix="nap-inst-")
for _k in ("XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "XDG_STATE_HOME"):
    os.environ.setdefault(_k, os.path.join(_TMP, _k.lower()))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bin"))
import napd  # noqa: E402


def make(unit, klass, wins):
    app = napd.App("/user.slice/app.slice/" + unit)
    app.classes = [klass]
    app.wins = [{"address": "0x%s%d" % (unit[:4], i), "ws": str(ws), "wsId": ws, "title": t, "visible": vis}
                for i, (ws, t, vis) in enumerate(wins)]
    app.workspaces = []
    for w in app.wins:
        if w["ws"] not in app.workspaces:
            app.workspaces.append(w["ws"])
    app.visible = any(w["visible"] for w in app.wins)
    return app


class Instances(unittest.TestCase):
    def setUp(self):
        d = napd.Napd.__new__(napd.Napd)
        d.apps = {}
        for app in (make("app-folio-b.scope", "Folio", [(5, "thesis.pdf - Folio", False)]),
                    make("app-folio-a.scope", "Folio", [(3, "notes.pdf — Folio", False)]),
                    make("app-firefox.scope", "firefox", [(1, "Inbox — Mozilla Firefox", True),
                                                          (4, "Docs — Mozilla Firefox", False)])):
            d.apps[app.unit] = app
        self.d = d

    def names(self, apps):
        return [self.d.label(a) for a in apps]

    def test_copies_are_numbered_by_workspace(self):
        nums = self.d.instances()
        self.assertEqual(nums["app-folio-a.scope"], (1, 2))
        self.assertEqual(nums["app-folio-b.scope"], (2, 2))
        self.assertEqual(nums["app-firefox.scope"], (1, 1))

    def test_selectors(self):
        self.assertEqual(self.names(self.d.find_all("folio")), ["Folio#1", "Folio#2"])
        self.assertEqual(self.names(self.d.find_all("Folio#2")), ["Folio#2"])
        self.assertEqual(self.names(self.d.find_all("folio@3")), ["Folio#1"])
        self.assertEqual(self.names(self.d.find_all("@4")), ["firefox"])
        self.assertEqual(self.names(self.d.find_all("app-folio-b.scope")), ["Folio#2"])
        self.assertEqual(self.d.find_all("folio#9"), [])
        self.assertEqual(self.d.find_all(""), [])
        self.assertIsNone(self.d.find("folio"))

    def test_go_asks_which_one_and_prefers_the_hidden_window(self):
        self.d.lock = threading.RLock()
        self.d.clock = time.monotonic
        self.d.cfg = {"napAfterMinutes": 5}
        self.d.dirty = threading.Event()
        r = self.d._handle({"cmd": "go", "arg": "folio"})
        self.assertFalse(r["ok"])
        self.assertIn("Folio#1 (workspace 3)", r["error"])
        self.assertIn("Folio#2 (workspace 5)", r["error"])
        r = self.d._handle({"cmd": "go", "arg": "firefox"})
        self.assertTrue(r["ok"])
        self.assertEqual(r["address"], "0xapp-1")
        r = self.d._handle({"cmd": "nap", "arg": "folio"})
        self.assertEqual(r["apps"], ["Folio#1", "Folio#2"])

    def test_short_title(self):
        st = napd.short_title
        self.assertEqual(st("notes.pdf — Folio", ["Folio"]), "notes.pdf")
        self.assertEqual(st("Inbox — Mozilla Firefox", ["firefox"]), "Inbox")
        self.assertEqual(st("Folio", ["Folio"]), "")
        self.assertEqual(st("a - b", ["Folio"]), "a - b")
        self.assertEqual(len(st("x" * 300, ["y"])), 80)


if __name__ == "__main__":
    unittest.main()
