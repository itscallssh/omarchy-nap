"""napd tests.

The unit tests need nothing. The integration tests (NAP_TEST_CGROUP=1) use
the real cgroup v2 freezer: they need a writable app unit cgroup laid out the
way systemd's user manager lays it out, which tests/run.sh prepares.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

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

APP_SLICE = "/user.slice/user-%d.slice/user@%d.service/app.slice" % (os.getuid(), os.getuid())


class ConfigTests(unittest.TestCase):
    def test_garbage_config_is_tamed(self):
        cfg = napd.sanitize_config({"napAfterMinutes": "lots", "breatheMs": 99999, "enabled": 0,
                                    "keepAwake": {"audio": 0, "bogus": True}, "neverNap": "x",
                                    "downloadKBps": float("nan")})
        self.assertEqual(cfg["napAfterMinutes"], 5)
        self.assertEqual(cfg["breatheMs"], 2000)
        self.assertFalse(cfg["enabled"])
        self.assertFalse(cfg["keepAwake"]["audio"])
        self.assertNotIn("bogus", cfg["keepAwake"])
        self.assertEqual(cfg["neverNap"], napd.DEFAULT_CONFIG["neverNap"])
        self.assertEqual(cfg["downloadKBps"], 150)

    def test_non_dict_config(self):
        self.assertEqual(napd.sanitize_config([1, 2])["napAfterMinutes"], 5)
        self.assertEqual(napd.sanitize_config({"napAfterMinutes": 0})["napAfterMinutes"], 1)

    def test_class_matching(self):
        never = ["Alacritty", "jetbrains-*"]
        self.assertTrue(napd.class_matches("alacritty", never))
        self.assertTrue(napd.class_matches("jetbrains-idea", never))
        self.assertFalse(napd.class_matches("chromium", never))
        self.assertFalse(napd.class_matches("", never))


class UnitPathTests(unittest.TestCase):
    def test_app_units_only(self):
        u = napd.Cgroups.unit_path
        self.assertEqual(u(APP_SLICE + "/app-Hyprland-firefox-1a2b3c.scope"), APP_SLICE + "/app-Hyprland-firefox-1a2b3c.scope")
        self.assertEqual(u(APP_SLICE + "/app-flatpak-org.x-1.scope/sub"), APP_SLICE + "/app-flatpak-org.x-1.scope")
        self.assertIsNone(u("/user.slice/user-1000.slice/session-2.scope"))
        self.assertIsNone(u("/user.slice/user-1000.slice/user@1000.service/session.slice/wayland-wm@hyprland.desktop.service"))
        self.assertIsNone(u("/user.slice/user-1000.slice/user@1000.service/app.slice/dbus.service"))
        self.assertIsNone(u("/system.slice/app.slice/app-x.scope"))
        uwsm = APP_SLICE + "/app-graphical.slice/app-Hyprland-firefox@a1b2.service"
        self.assertEqual(u(uwsm), uwsm)
        self.assertEqual(u(uwsm + "/sub/deeper"), uwsm)
        self.assertIsNone(u(APP_SLICE + "/app-graphical.slice"))
        self.assertIsNone(u(APP_SLICE + "/../../system.slice/app-x.scope"))
        self.assertIsNone(u("/user.slice/user-1000.slice/user@1000.service/background.slice/app-x.scope"))
        self.assertIsNone(u(None))
        self.assertIsNone(u(""))

    def test_visible_workspaces(self):
        mons = [{"activeWorkspace": {"id": 1}, "specialWorkspace": {"id": -98}},
                {"activeWorkspace": {"id": 4}, "specialWorkspace": {"id": 0}},
                {"activeWorkspace": {"id": 7}, "disabled": True}]
        self.assertEqual(napd.visible_workspaces(mons), {1, -98, 4})
        self.assertTrue(napd.window_visible({"pinned": True, "workspace": {"id": 9}}, {1}))
        self.assertFalse(napd.window_visible({"workspace": {"id": 9}}, {1}))

    def test_special_workspaces_are_visible(self):
        # Hyprland 0.57 reports special workspaces (quake console,
        # scratchpad) with no id, only a name/address such as
        # "special:qconsole".
        console = {"workspace": {"type": "special", "name": "special:qconsole",
                                 "address": "special:qconsole"}}
        scratchpad = {"workspace": {"type": "special", "name": "special:scratchpad",
                                    "address": "special:scratchpad"}}
        shown = napd.visible_workspaces([
            {"activeWorkspace": {"id": 1, "name": "1"},
             "specialWorkspace": {"type": "special", "name": "special:qconsole",
                                  "address": "special:qconsole"}}])
        self.assertTrue(napd.window_visible(console, shown))
        self.assertFalse(napd.window_visible(scratchpad, shown))

        hidden = napd.visible_workspaces([
            {"activeWorkspace": {"id": 1, "name": "1"}, "specialWorkspace": {}}])
        self.assertFalse(napd.window_visible(console, hidden))


class BreathTests(unittest.TestCase):
    def test_breathe_interval_answers_before_the_dialog(self):
        d = napd.Napd.__new__(napd.Napd)
        for missed in range(1, 21):
            d.anr_enabled = True
            d.anr_threshold = missed
            interval = d.breathe_interval()
            # Hyprland's dialog fires on the tick where `missed` pings are
            # unanswered: `missed * 1.5` s after the first unanswered ping.
            self.assertLess(interval + 0.5, max(1.5, missed * 1.5), missed)
        d.anr_enabled = False
        self.assertEqual(d.breathe_interval(), 20.0)


@unittest.skipUnless(os.environ.get("NAP_TEST_CGROUP") == "1", "needs a writable app cgroup (run tests/run.sh)")
class FreezerIntegration(unittest.TestCase):
    """Runs a real napd against the kernel freezer and a fake Hyprland."""

    def setUp(self):
        self.root = "/sys/fs/cgroup"
        self.units = {}
        self.procs = {}
        hdir = os.path.join(os.environ["XDG_RUNTIME_DIR"], "hypr", "test")
        self.hypr = FakeHyprland(hdir)
        self.addCleanup(self.hypr.close)
        for name in ("spin", "player", "term"):
            unit = APP_SLICE + "/app-Hyprland-%s-ab12cd.scope" % name
            path = self.root + unit
            if not os.path.isdir(path):
                self.skipTest("missing " + path)
            with open(path + "/cgroup.freeze", "w") as fh:
                fh.write("0")
            proc = subprocess.Popen([sys.executable, "-c", "while True: pass"])
            self.addCleanup(self._kill, proc)
            subprocess.run(["sudo", "-n", "sh", "-c", "echo %d > %s/cgroup.procs" % (proc.pid, path)],
                           check=True, stderr=subprocess.DEVNULL)
            self.units[name] = unit
            self.procs[name] = proc
        self.hypr.clients = [
            self.client("spin", "Spinner", 2),
            self.client("player", "Player", 3),
            self.client("term", "Alacritty", 4),
        ]
        cfg_dir = os.path.join(os.environ["XDG_CONFIG_HOME"], "omarchy", "nap")
        shutil.rmtree(cfg_dir, ignore_errors=True)
        self.d = napd.Napd()
        self.d.habits.apps = {}
        self.d.cfg["napAfterMinutes"] = 1
        self.thread = threading.Thread(target=self.d.run, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)
        self.wait(lambda: len(self.d.apps) == 3, "napd sees the three apps")

    def _kill(self, proc):
        proc.kill()
        proc.wait()

    def _stop(self):
        self.d.stop.set()
        self.d.dirty.set()
        self.thread.join(5)

    def client(self, name, klass, ws):
        return {"address": "0x%s" % name, "pid": self.procs[name].pid, "class": klass, "title": klass,
                "workspace": {"id": ws, "name": str(ws)}, "mapped": True, "pinned": False}

    def frozen(self, name):
        with open(self.root + self.units[name] + "/cgroup.events") as fh:
            return "frozen 1" in fh.read()

    def wait(self, cond, what, timeout=8.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if cond():
                return
            time.sleep(0.02)
        self.fail("timed out: " + what)

    def ctl(self, msg):
        return self.d.handle(msg)

    def app(self, name):
        return self.d.apps[self.units[name]]

    def test_hidden_app_naps_after_its_wait_and_wakes_on_screen(self):
        spin = self.app("spin")
        with self.d.lock:
            spin.hidden_since = self.d.clock() - 61
        self.d.force_eval = True
        self.d.dirty.set()
        self.wait(lambda: self.frozen("spin"), "spinner frozen")
        self.assertEqual(self.d.snapshot()["napping"], 1)
        # Show its workspace: it must wake straight away.
        t0 = time.monotonic()
        self.hypr.set_workspace(2)
        self.wait(lambda: not self.frozen("spin") and not spin.napping, "spinner thawed")
        self.assertLess(time.monotonic() - t0, 0.5)

    def test_smart_mode_learns_a_restless_nap_and_sees_focus(self):
        self.d.habits.apps = {}
        self.assertTrue(self.ctl({"cmd": "nap", "arg": "Spinner"})["ok"])
        self.wait(lambda: self.app("spin").napping, "napping")
        self.hypr.set_workspace(2)   # back within a minute: a restless nap
        self.wait(lambda: not self.app("spin").napping, "woke")
        habit = self.d.habits.get("spinner")
        self.assertEqual(habit["restless"], 1.0)
        self.hypr.set_workspace(1)
        self.hypr.active = {"class": "Game", "fullscreen": 2}
        self.d.dirty.set()
        self.wait(lambda: self.d.focus, "focus seen")
        self.d.force_eval = True
        self.d.dirty.set()
        self.wait(lambda: "restless" in self.app("spin").factors and "focus" in self.app("spin").factors, "factors")
        snap = self.d.snapshot()
        row = [a for a in snap["apps"] if a["klass"] == "Spinner"][0]
        self.assertTrue(snap["focus"])
        self.assertEqual(row["waitSeconds"], int(round(self.app("spin").wait_s)))
        # Off: the plain wait again.
        self.assertTrue(self.ctl({"cmd": "set", "key": "smart", "value": False})["ok"])
        self.d.force_eval = True
        self.d.dirty.set()
        self.wait(lambda: self.app("spin").factors == [] and self.app("spin").wait_s == self.d.cfg["napAfterMinutes"] * 60.0, "plain wait")
        self.assertTrue(self.ctl({"cmd": "forget", "arg": "Spinner"})["ok"])
        self.assertIsNone(self.d.habits.get("spinner"))

    def test_not_due_yet_stays_awake(self):
        self.d.force_eval = True
        self.d.dirty.set()
        time.sleep(1.0)
        self.assertFalse(self.frozen("spin"))
        snap = self.d.snapshot()
        self.assertEqual(snap["apps"][0]["status"], "waiting")
        self.assertGreater(snap["apps"][0]["napAt"], time.time())

    def test_nap_now_and_breathing_keeps_it_answering(self):
        self.assertTrue(self.ctl({"cmd": "nap", "arg": "Spinner"})["ok"])
        self.wait(lambda: self.app("spin").napping, "napping")
        usage0 = self.d.cg.cpu_usec(self.units["spin"])
        thawed_seen = False
        end = time.monotonic() + self.d.breathe_interval() + 1.5
        while time.monotonic() < end:
            if not self.frozen("spin"):
                thawed_seen = True
            time.sleep(0.01)
        usage1 = self.d.cg.cpu_usec(self.units["spin"])
        self.assertTrue(thawed_seen, "it must breathe")
        used = (usage1 - usage0) / 1e6
        window = self.d.breathe_interval() + 1.5
        # Awake it would burn ~window seconds; napping, only the breaths.
        self.assertLess(used, window * 0.35)
        self.assertGreater(used, 0.0)

    def test_never_list_and_visible_app_never_freeze(self):
        # A terminal spinning a core is busy under the smart terminal rule.
        r = self.ctl({"cmd": "nap", "arg": "Alacritty"})
        self.assertTrue(r["ok"])
        time.sleep(1.0)
        self.assertFalse(self.frozen("term"))
        self.assertEqual(self.app("term").reason, "busy")
        # With the rule off, terminals are held as before 1.5.
        self.assertTrue(self.ctl({"cmd": "set", "key": "smartTerminals", "value": False})["ok"])
        self.ctl({"cmd": "nap", "arg": "Alacritty"})
        time.sleep(1.0)
        self.assertFalse(self.frozen("term"))
        self.assertEqual(self.app("term").reason, "terminal")
        # And the keep-awake list still wins over everything.
        self.assertTrue(self.ctl({"cmd": "never", "arg": "Spinner"})["ok"])
        self.ctl({"cmd": "nap", "arg": "Spinner"})
        time.sleep(1.0)
        self.assertFalse(self.frozen("spin"))
        self.assertEqual(self.app("spin").reason, "never")
        self.ctl({"cmd": "allow", "arg": "Spinner"})
        self.ctl({"cmd": "set", "key": "smartTerminals", "value": True})
        self.hypr.set_workspace(3)
        self.wait(lambda: self.app("player").visible, "player on screen")
        r = self.ctl({"cmd": "nap", "arg": "Player"})
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"], "on screen")

    def test_pause_and_off_thaw_everything(self):
        self.ctl({"cmd": "nap", "arg": "Spinner"})
        self.wait(lambda: self.app("spin").napping, "napping")
        self.assertTrue(self.ctl({"cmd": "pause", "arg": 30})["ok"])
        self.wait(lambda: not self.app("spin").napping and not self.frozen("spin"), "pause thaws")
        self.assertGreater(self.d.snapshot()["pausedUntil"], 0)
        self.ctl({"cmd": "resume"})
        self.ctl({"cmd": "nap", "arg": "Spinner"})
        self.wait(lambda: self.app("spin").napping, "napping again")
        self.ctl({"cmd": "disable"})
        self.wait(lambda: not self.frozen("spin"), "off thaws")
        self.ctl({"cmd": "enable"})

    def test_never_and_allow_edit_the_config(self):
        self.assertTrue(self.ctl({"cmd": "never", "arg": "Spinner"})["ok"])
        self.assertIn("Spinner", napd.load_config()["neverNap"])
        self.assertTrue(self.ctl({"cmd": "allow", "arg": "spinner"})["ok"])
        self.assertNotIn("Spinner", napd.load_config()["neverNap"])
        self.assertFalse(self.ctl({"cmd": "never", "arg": ""})["ok"])
        self.assertTrue(self.ctl({"cmd": "set", "key": "napAfterMinutes", "value": 12})["ok"])
        self.assertEqual(napd.load_config()["napAfterMinutes"], 12)
        self.assertFalse(self.ctl({"cmd": "set", "key": "rm -rf", "value": 1})["ok"])

    def test_closing_its_windows_thaws_it(self):
        self.ctl({"cmd": "nap", "arg": "Spinner"})
        self.wait(lambda: self.app("spin").napping, "napping")
        self.hypr.clients = [c for c in self.hypr.clients if c["class"] != "Spinner"]
        self.hypr.emit("closewindow>>0xspin")
        self.wait(lambda: not self.frozen("spin"), "windowless unit thawed")

    def test_anr_dialog_wakes_everything(self):
        self.ctl({"cmd": "nap", "arg": "Spinner"})
        self.wait(lambda: self.app("spin").napping, "napping")
        self.hypr.emit("openwindow>>0xd1,9,hyprland-dialog,Not responding")
        self.wait(lambda: not self.app("spin").napping and not self.frozen("spin"), "dialog thaws all")
        self.assertGreater(self.d.breathe_backoff_until, self.d.clock())

    def test_clipboard_owner_stays_awake(self):
        self.d.clipboard_owner = self.units["spin"]
        self.ctl({"cmd": "nap", "arg": "Spinner"})
        time.sleep(1.0)
        self.assertFalse(self.frozen("spin"))
        self.assertEqual(self.app("spin").reason, "clipboard")
        self.d.clipboard_owner = None

    def test_stop_thaws_and_state_says_stopped(self):
        self.ctl({"cmd": "nap", "arg": "Spinner"})
        self.wait(lambda: self.app("spin").napping, "napping")
        with open(napd.FROZEN_RECORD) as fh:
            self.assertIn(self.units["spin"], fh.read())
        self._stop()
        self.assertFalse(self.frozen("spin"))
        with open(napd.STATE_PATH) as fh:
            self.assertFalse(json.load(fh)["running"])

    def test_cli_talks_to_the_daemon(self):
        cli = os.path.join(HERE, "..", "bin", "nap")
        self.wait(lambda: os.path.exists(napd.CONTROL_PATH), "control socket")
        out = subprocess.run([sys.executable, cli, "now", "Spinner"], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.wait(lambda: self.app("spin").napping, "napped from the CLI")
        out = subprocess.run([sys.executable, cli, "status", "--json"], capture_output=True, text=True)
        self.assertEqual(json.loads(out.stdout)["napping"], 1)
        out = subprocess.run([sys.executable, cli, "status"], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("Spinner", out.stdout)
        self.assertIn("napping for", out.stdout)
        out = subprocess.run([sys.executable, cli, "wake", "Spinner"], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.wait(lambda: not self.frozen("spin"), "woken from the CLI")
        out = subprocess.run([sys.executable, cli, "now", "Nothing"], capture_output=True, text=True)
        self.assertEqual(out.returncode, 1)
        self.assertIn("no such app", out.stderr)
        self.assertEqual(oct(os.stat(napd.CONTROL_PATH).st_mode & 0o777), "0o600")

    def test_state_file_for_the_panel(self):
        self.ctl({"cmd": "nap", "arg": "Spinner"})
        self.wait(lambda: self.app("spin").napping, "napping")
        self.d.write_state(force=True)
        with open(napd.STATE_PATH) as fh:
            state = json.load(fh)
        self.assertTrue(state["running"])
        self.assertEqual(state["napping"], 1)
        self.assertEqual(len(state["hours"]), 24)
        self.assertEqual(state["apps"][0]["name"], "Spinner")
        self.assertEqual(state["apps"][0]["status"], "napping")
        self.assertEqual(oct(os.stat(napd.STATE_PATH).st_mode & 0o777), "0o600")


@unittest.skipUnless(os.environ.get("NAP_TEST_CGROUP") == "1", "needs a writable app cgroup (run tests/run.sh)")
class CrashRecovery(unittest.TestCase):
    def test_sigkilled_napd_is_cleaned_up_by_thaw_recorded(self):
        unit = APP_SLICE + "/app-Hyprland-spin-ab12cd.scope"
        path = "/sys/fs/cgroup" + unit
        with open(path + "/cgroup.freeze", "w") as fh:
            fh.write("1")
        os.makedirs(napd.RUNTIME_DIR, exist_ok=True)
        with open(napd.FROZEN_RECORD, "w") as fh:
            fh.write("%s\t%d\n/etc/passwd\t1\n%s/../../../evil\t2\n" % (unit, os.stat(path).st_ino, APP_SLICE))
        env = dict(os.environ)
        subprocess.run([sys.executable, os.path.join(HERE, "..", "bin", "napd.py"), "--thaw-recorded"], env=env, check=True)
        self.addCleanup(lambda: os.path.exists(napd.FROZEN_RECORD) and os.unlink(napd.FROZEN_RECORD))
        with open(path + "/cgroup.freeze") as fh:
            self.assertEqual(fh.read().strip(), "0")
        # The bound entry is settled; the two lines naming no app are kept,
        # never acted on, and only go when the user asks.
        with open(napd.FROZEN_RECORD) as fh:
            self.assertEqual(fh.read(), "/etc/passwd\t1\n%s/../../../evil\t2\n" % APP_SLICE)
        subprocess.run([sys.executable, os.path.join(HERE, "..", "bin", "napd.py"), "--thaw-recorded",
                        "--drop-unreadable"], env=env, check=True)
        self.assertFalse(os.path.exists(napd.FROZEN_RECORD))


if __name__ == "__main__":
    unittest.main(verbosity=2)
