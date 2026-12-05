"""The fifth review (commit 4c7f620): uninstall must never drop the automatic
recovery while a thaw is unresolved; a failed desktop snapshot must never
leave freezer decisions on a stale map; Hyprland replies and event lines
are size-capped and event bursts don't stall the daemon."""

import importlib.machinery
import importlib.util
import os
import socket
import sys
import tempfile
import threading
import time
import types
import unittest

if "HYPRLAND_INSTANCE_SIGNATURE" not in os.environ:
    TMP = tempfile.mkdtemp(prefix="nap-test-")
    os.environ["XDG_RUNTIME_DIR"] = os.path.join(TMP, "run")
    os.environ["XDG_CONFIG_HOME"] = os.path.join(TMP, "config")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")
    os.environ["HYPRLAND_INSTANCE_SIGNATURE"] = "test"
    os.makedirs(os.environ["XDG_RUNTIME_DIR"], exist_ok=True)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "bin"))
sys.path.insert(0, HERE)

import napd  # noqa: E402
from fakehypr import FakeHyprland  # noqa: E402


def load_cli():
    path = os.path.join(HERE, "..", "bin", "nap")
    loader = importlib.machinery.SourceFileLoader("nap_cli_r5", path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def hypr_dir():
    return os.path.join(os.environ["XDG_RUNTIME_DIR"], "hypr", os.environ["HYPRLAND_INSTANCE_SIGNATURE"])


class Uninstall(unittest.TestCase):
    def setUp(self):
        self.cli = load_cli()
        os.makedirs(os.path.dirname(self.cli.UNIT_PATH), exist_ok=True)
        with open(self.cli.UNIT_PATH, "w") as fh:
            fh.write("[Service]\n")
        self.addCleanup(lambda: os.path.exists(self.cli.UNIT_PATH) and os.unlink(self.cli.UNIT_PATH))
        self.calls = []
        self.state = "ActiveState=inactive\nMainPID=0\n"
        self.show_rc = 0
        self.cli.subprocess = types.SimpleNamespace(
            run=lambda *a, **k: types.SimpleNamespace(returncode=self.show_rc, stdout=self.state),
            SubprocessError=Exception)
        self.cli.napd_pids = lambda: []
        self.cli.send = lambda msg: None
        self.cli.time = types.SimpleNamespace(sleep=lambda s: None)

    def fake_systemctl(self, stop_rc=0):
        def systemctl(*args):
            self.calls.append(args)
            return stop_rc if args[0] == "stop" else 0
        self.cli.systemctl = systemctl

    def test_still_active_removes_nothing(self):
        self.fake_systemctl(stop_rc=1)
        self.state = "ActiveState=deactivating\nMainPID=4242\n"
        self.cli.recover = lambda: self.fail("recovery must not run while systemd has a live instance")
        self.assertEqual(self.cli.uninstall(), 1)
        self.assertTrue(os.path.exists(self.cli.UNIT_PATH))
        self.assertNotIn(("disable", self.cli.UNIT_NAME), self.calls)

    def test_stop_is_asked_even_when_the_unit_file_is_gone(self):
        self.fake_systemctl()
        self.cli.recover = lambda: 0
        os.unlink(self.cli.UNIT_PATH)
        self.assertEqual(self.cli.uninstall(), 0)
        self.assertIn(("stop", self.cli.UNIT_NAME), self.calls)

    def test_inactive_with_a_main_pid_is_not_stopped(self):
        self.fake_systemctl()
        self.state = "ActiveState=inactive\nMainPID=4242\n"
        self.cli.recover = lambda: self.fail("recovery must not run")
        self.assertEqual(self.cli.uninstall(), 1)
        self.assertTrue(os.path.exists(self.cli.UNIT_PATH))

    def test_systemd_unreachable_removes_nothing(self):
        self.fake_systemctl()
        self.show_rc = 1
        self.cli.recover = lambda: self.fail("recovery must not run without systemd's word")
        self.assertEqual(self.cli.uninstall(), 1)
        self.assertTrue(os.path.exists(self.cli.UNIT_PATH))

    def test_stray_napd_process_removes_nothing(self):
        self.fake_systemctl()
        self.cli.napd_pids = lambda: [4242]
        self.cli.recover = lambda: self.fail("recovery must not run while a napd runs")
        self.assertEqual(self.cli.uninstall(), 1)
        self.assertTrue(os.path.exists(self.cli.UNIT_PATH))

    def test_unresolved_recovery_keeps_the_unit(self):
        self.fake_systemctl()
        self.cli.recover = lambda: 2
        self.assertEqual(self.cli.uninstall(), 2)
        self.assertTrue(os.path.exists(self.cli.UNIT_PATH))
        self.assertNotIn(("disable", self.cli.UNIT_NAME), self.calls)

    def test_unknown_recovery_keeps_the_unit(self):
        self.fake_systemctl()
        self.cli.recover = lambda: 4
        self.assertEqual(self.cli.uninstall(), 4)
        self.assertTrue(os.path.exists(self.cli.UNIT_PATH))

    def test_settled_recovery_removes_the_unit(self):
        self.fake_systemctl()
        self.cli.recover = lambda: 0
        self.assertEqual(self.cli.uninstall(), 0)
        self.assertFalse(os.path.exists(self.cli.UNIT_PATH))
        self.assertIn(("disable", self.cli.UNIT_NAME), self.calls)

    def test_napd_pids_ignores_recovery_mode(self):
        cli = load_cli()
        child = __import__("subprocess").Popen([sys.executable, "-c", "import time; time.sleep(30)",
                                                "/x/napd.py"])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        rec = __import__("subprocess").Popen([sys.executable, "-c", "import time; time.sleep(30)",
                                              "/x/napd.py", "--thaw-recorded"])
        self.addCleanup(rec.wait)
        self.addCleanup(rec.kill)
        time.sleep(0.2)
        pids = cli.napd_pids()
        self.assertIn(child.pid, pids)
        self.assertNotIn(rec.pid, pids)


class StopPostExit(unittest.TestCase):
    def run_with(self, report):
        old = napd.recover_record
        napd.recover_record = lambda cg, **kw: ([], report)
        self.addCleanup(setattr, napd, "recover_record", old)
        return napd.thaw_recorded([], cg=object())

    def test_settled_is_zero(self):
        self.assertEqual(self.run_with({"loaded": True, "items": []}), 0)

    def test_pending_thaw_fails_the_unit(self):
        self.assertEqual(self.run_with({"loaded": True, "items": [{"kind": "pending", "path": "/x"}]}), 1)

    def test_unknown_fails_the_unit(self):
        self.assertEqual(self.run_with({"unknown": True, "items": []}), 1)

    def test_lines_naming_no_app_do_not(self):
        self.assertEqual(self.run_with({"loaded": True, "items": [{"kind": "unreadable", "path": "/x"}]}), 0)


class StaleView(unittest.TestCase):
    def setUp(self):
        self.hypr = FakeHyprland(hypr_dir())
        self.addCleanup(self.hypr.close)
        self.d = napd.Napd()
        self.thawed = []

        def thaw(app, why=""):
            self.thawed.append(why)
            app.napping = False
        self.d.thaw = thaw

    def test_failed_snapshot_wakes_what_napped_and_blocks_freezing(self):
        self.assertTrue(self.d.refresh_windows())
        self.assertTrue(self.d.view_ok)
        app = types.SimpleNamespace(napping=True, reason="")
        self.d.apps["x"] = app
        with self.hypr._lock:
            self.hypr.clients = {"broken": True}  # not a list: the snapshot fails
        self.assertFalse(self.d.refresh_windows())
        self.assertFalse(self.d.view_ok)
        self.assertEqual(self.thawed, ["unsure"])
        self.assertEqual(app.reason, "unsure")
        other = types.SimpleNamespace(napping=False, reason="")
        self.assertFalse(self.d.freeze(other))
        self.assertEqual(other.reason, "unsure")
        # evaluate() makes no freezer decision on the stale map either.
        self.d.cfg["enabled"] = True
        self.d.evaluate()
        self.assertFalse(other.napping)
        with self.hypr._lock:
            self.hypr.clients = []
        self.assertTrue(self.d.refresh_windows())
        self.assertTrue(self.d.view_ok)

    def test_snapshot_that_raises_is_stale_too(self):
        self.assertTrue(self.d.refresh_windows())
        self.d._refresh_windows = lambda: 1 / 0
        with self.assertRaises(ZeroDivisionError):
            self.d.refresh_windows()
        self.assertFalse(self.d.view_ok)

    def test_no_freeze_before_the_first_snapshot(self):
        app = types.SimpleNamespace(napping=False, reason="")
        self.assertFalse(self.d.freeze(app))


class Limits(unittest.TestCase):
    def setUp(self):
        self.hypr = FakeHyprland(hypr_dir())
        self.addCleanup(self.hypr.close)
        self.h = napd.Hyprland()

    def test_oversized_reply_is_treated_as_broken(self):
        old = napd.MAX_REPLY_BYTES
        napd.MAX_REPLY_BYTES = 1000
        self.addCleanup(setattr, napd, "MAX_REPLY_BYTES", old)
        with self.hypr._lock:
            self.hypr.clients = [{"title": "x" * 200, "n": i} for i in range(20)]
        self.assertIsNone(self.h.json("clients"))
        with self.hypr._lock:
            self.hypr.clients = []
        self.assertEqual(self.h.json("clients"), [])

    def test_oversized_event_line_is_dropped(self):
        old = napd.MAX_EVENT_LINE
        napd.MAX_EVENT_LINE = 100
        self.addCleanup(setattr, napd, "MAX_EVENT_LINE", old)
        got, stop = [], threading.Event()
        self.addCleanup(stop.set)
        t = threading.Thread(target=self.h.events, args=(got.append, stop), daemon=True)
        t.start()
        end = time.monotonic() + 3
        while not self.hypr._event_conns and time.monotonic() < end:
            time.sleep(0.02)
        self.hypr.emit("workspace>>" + "9" * 500)
        self.hypr.emit("workspace>>2")
        end = time.monotonic() + 3
        while not got and time.monotonic() < end:
            time.sleep(0.02)
        self.assertEqual(got, ["workspace>>2"])

    def test_event_burst_is_coalesced_off_the_event_thread(self):
        d = napd.Napd()
        calls = []
        d.refresh_windows = lambda: calls.append(1) or time.sleep(0.05) or True
        t0 = time.monotonic()
        for _ in range(500):
            d.on_event("workspace>>2")
        self.assertLess(time.monotonic() - t0, 0.5)  # never blocked on a snapshot
        self.assertEqual(calls, [])
        th = threading.Thread(target=d.refresh_on_events, daemon=True)
        th.start()
        time.sleep(0.4)
        d.stop.set()
        th.join(2)
        self.assertLessEqual(len(calls), 3)
        self.assertGreaterEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
