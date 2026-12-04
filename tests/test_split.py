"""A browser split across two units, the way Omarchy runs Chromium: the main
process (which owns the windows) moves into app-org.chromium.Chromium-PID.scope
while its zygote and renderers stay in omarchy-browser-prewarm.service.
Real-kernel tests: they need NAP_TEST_CGROUP=1 (tests/run.sh lays out app.slice)."""

import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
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

APP_SLICE = "/user.slice/user-%d.slice/user@%d.service/app.slice" % (os.getuid(), os.getuid())
ROOT = "/sys/fs/cgroup"
SCOPE = APP_SLICE + "/app-org.chromium.Chromium-9.scope"
HELPER = APP_SLICE + "/omarchy-browser-prewarm.service"

BROWSER = r"""
import os, subprocess, sys, time
kid = subprocess.Popen([sys.executable, "-c", "while True: pass"])
print(kid.pid, flush=True)
time.sleep(600)
"""


def move(pid, cg):
    subprocess.run(["sudo", "-n", "sh", "-c", "echo %d > %s/cgroup.procs" % (pid, ROOT + cg)],
                   check=True, stderr=subprocess.DEVNULL)


def frozen(cg):
    with open(ROOT + cg + "/cgroup.events") as fh:
        return "frozen 1" in fh.read()


def cpu_ticks(pid):
    with open("/proc/%d/stat" % pid) as fh:
        f = fh.read().rsplit(")", 1)[1].split()
    return int(f[11]) + int(f[12])


@unittest.skipUnless(os.environ.get("NAP_TEST_CGROUP") == "1", "needs NAP_TEST_CGROUP=1")
class SplitBrowser(unittest.TestCase):
    def setUp(self):
        for cg in (SCOPE, HELPER):
            if not os.path.isdir(ROOT + cg):
                subprocess.run(["sudo", "-n", "mkdir", "-p", ROOT + cg], check=True)
                subprocess.run(["sudo", "-n", "chown", "-R", "%d:%d" % (os.getuid(), os.getgid()), ROOT + cg], check=True)
            with open(ROOT + cg + "/cgroup.freeze", "w") as fh:
                fh.write("0")
        # A fake Chromium install: its own directory with a crash handler,
        # so Nap treats it as a singleton app.
        self.lib = tempfile.mkdtemp(prefix="nap-chromium-")
        self.addCleanup(shutil.rmtree, self.lib, True)
        self.exe = os.path.join(self.lib, "chromium")
        shutil.copy(sys.executable, self.exe)
        open(os.path.join(self.lib, "chrome_crashpad_handler"), "w").close()
        self.browser = subprocess.Popen([self.exe, "-c", BROWSER], stdout=subprocess.PIPE, text=True)
        self.addCleanup(self._kill, self.browser)
        self.addCleanup(self.browser.stdout.close)
        self.kid = int(self.browser.stdout.readline())
        self.addCleanup(self._kill_pid, self.kid)
        move(self.browser.pid, SCOPE)
        move(self.kid, HELPER)
        self.hypr = FakeHyprland(os.path.join(os.environ["XDG_RUNTIME_DIR"], "hypr", os.environ["HYPRLAND_INSTANCE_SIGNATURE"]))
        self.addCleanup(self.hypr.close)
        self.hypr.clients = [{"address": "0xb", "pid": self.browser.pid, "class": "chromium", "title": "Busy",
                              "workspace": {"id": 3, "name": "3"}, "mapped": True, "pinned": False}]
        shutil.rmtree(os.path.join(os.environ["XDG_CONFIG_HOME"], "omarchy", "nap"), ignore_errors=True)
        self.d = napd.Napd()
        self.d.habits.apps = {}
        self.d.cfg["napAfterMinutes"] = 1
        self.thread = threading.Thread(target=self.d.run, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)
        self.wait(lambda: SCOPE in self.d.apps, "napd sees the browser")

    def _stop(self):
        self.d.stop.set()
        self.d.dirty.set()
        self.thread.join(5)
        for cg in (SCOPE, HELPER):
            with open(ROOT + cg + "/cgroup.freeze", "w") as fh:
                fh.write("0")

    def _kill(self, proc):
        self._kill_pid(proc.pid)
        proc.wait()

    @staticmethod
    def _kill_pid(pid):
        try:
            os.kill(pid, 9)
        except OSError:
            pass

    def wait(self, cond, what, timeout=8.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if cond():
                return
            time.sleep(0.02)
        self.fail("timed out: " + what)

    def nap_now(self):
        app = self.d.apps[SCOPE]
        with self.d.lock:
            app.hidden_since = self.d.clock() - 61
        self.d.force_eval = True
        self.d.dirty.set()
        return app

    def row(self):
        return next(a for a in self.d.snapshot()["apps"] if a["id"] == SCOPE.rsplit("/", 1)[1])

    def test_renderers_in_the_prewarm_unit_are_frozen_too(self):
        self.wait(lambda: HELPER in self.d.apps[SCOPE].extra, "the prewarm unit is found as a helper")
        self.nap_now()
        self.wait(lambda: frozen(SCOPE) and frozen(HELPER), "both units frozen")
        self.d.cfg["breatheMs"] = 100
        t0 = cpu_ticks(self.kid)
        time.sleep(1.0)
        # Breaths thaw it for a moment; a running renderer would use ~100 ticks.
        self.assertLess(cpu_ticks(self.kid) - t0, 30)
        self.wait(lambda: self.row()["status"] == "napping" and self.row()["confirmed"], "napping, confirmed")
        self.assertIn("omarchy-browser-prewarm.service", self.row()["helpers"])
        # Back on screen: every unit thaws.
        self.hypr.set_workspace(3)
        self.wait(lambda: not frozen(SCOPE) and not frozen(HELPER), "both thawed")
        self.assertEqual(self.d.frozen_by_us, {})

    def test_a_foreign_program_in_the_helper_unit_means_no_nap(self):
        other = subprocess.Popen(["sleep", "600"])
        self.addCleanup(self._kill, other)
        move(other.pid, HELPER)
        self.wait(lambda: self.d.apps[SCOPE].shared == "omarchy-browser-prewarm.service", "the unit is marked split")
        self.nap_now()
        self.wait(lambda: self.row()["reason"] == "split", "held awake as split")
        self.assertFalse(frozen(SCOPE) or frozen(HELPER))

    def test_a_launch_handoff_wakes_the_browser_at_once(self):
        prof = tempfile.mkdtemp(prefix="nap-profile-")
        self.addCleanup(shutil.rmtree, prof, True)
        os.symlink("host-%d" % self.browser.pid, os.path.join(prof, "SingletonLock"))
        self.wait(lambda: HELPER in self.d.apps[SCOPE].extra, "helper found")
        self.nap_now()
        self.wait(lambda: frozen(SCOPE) and frozen(HELPER), "napping")
        socat = os.path.join(self.lib, "socat")
        shutil.copy(sys.executable, socat)
        t0 = time.monotonic()
        hand = subprocess.Popen([socat, "-c", "import time; time.sleep(3)", "-t2", "-",
                                 "UNIX-CONNECT:%s/SingletonSocket" % prof])
        self.addCleanup(self._kill, hand)
        self.wait(lambda: not frozen(SCOPE) and not frozen(HELPER), "woken for the launch", timeout=2.0)
        self.assertLess(time.monotonic() - t0, 1.5)
        # And it stays up while the new window opens.
        self.wait(lambda: self.row()["status"] == "held" and self.row()["reason"] == "woken", "held awake")
        self.assertFalse(frozen(SCOPE) or frozen(HELPER))


if __name__ == "__main__":
    unittest.main()
