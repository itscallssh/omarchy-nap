"""1.5 on the real kernel freezer (NAP_TEST_CGROUP=1, see tests/run.sh):
away mode wakes on unlock, messengers answer within a second while dozing,
and a napd killed with SIGKILL at any moment leaves nothing frozen once its
ExecStopPost (napd --thaw-recorded) runs."""
import json
import os
import random
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import stubs  # noqa: E402

stubs.env_dirs("nap-real-")
os.environ["HYPRLAND_INSTANCE_SIGNATURE"] = "test"
os.makedirs(os.environ["XDG_RUNTIME_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(HERE, "..", "bin"))
import napd  # noqa: E402
from fakehypr import FakeHyprland  # noqa: E402

APP_SLICE = "/user.slice/user-%d.slice/user@%d.service/app.slice" % (os.getuid(), os.getuid())
ROOT = "/sys/fs/cgroup"
NAPD = os.path.join(HERE, "..", "bin", "napd.py")

ECHO = r"""
import socket, sys
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.bind(("127.0.0.1", 0))
print(s.getsockname()[1], flush=True)
while True:
    data, addr = s.recvfrom(64)
    s.sendto(data, addr)
"""


def real():
    return os.environ.get("NAP_TEST_CGROUP") == "1"


class Units:
    def __init__(self, test):
        self.test = test
        self.procs = {}
        self.units = {}

    def start(self, name, code):
        unit = APP_SLICE + "/app-Hyprland-%s-ab12cd.scope" % name
        path = ROOT + unit
        if not os.path.isdir(path):
            self.test.skipTest("missing " + path)
        with open(path + "/cgroup.freeze", "w") as fh:
            fh.write("0")
        proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        self.test.addCleanup(lambda: (proc.kill(), proc.wait()))
        subprocess.run(["sudo", "-n", "sh", "-c", "echo %d > %s/cgroup.procs" % (proc.pid, path)],
                       check=True, stderr=subprocess.DEVNULL)
        self.procs[name], self.units[name] = proc, unit
        return proc

    def frozen(self, name):
        with open(ROOT + self.units[name] + "/cgroup.events") as fh:
            return "frozen 1" in fh.read()

    def thaw_all(self):
        for unit in self.units.values():
            with open(ROOT + unit + "/cgroup.freeze", "w") as fh:
                fh.write("0")


def wait(test, cond, what, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        time.sleep(0.01)
    test.fail("timed out: " + what)


def client(pid, klass, ws, addr):
    return {"address": addr, "pid": pid, "class": klass, "title": klass,
            "workspace": {"id": ws, "name": str(ws)}, "mapped": True, "pinned": False}


def fresh_config(extra=None):
    cfg_dir = os.path.join(os.environ["XDG_CONFIG_HOME"], "omarchy", "nap")
    shutil.rmtree(cfg_dir, ignore_errors=True)
    os.makedirs(cfg_dir)
    cfg = {"configVersion": 2, "napAfterMinutes": 1, "awayAfterSeconds": 10, "reclaim": "off"}
    cfg.update(extra or {})
    with open(os.path.join(cfg_dir, "config.json"), "w") as fh:
        json.dump(cfg, fh)


def udp_rtt(port, timeout=5.0):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        t0 = time.monotonic()
        s.sendto(b"ping", ("127.0.0.1", port))
        s.recvfrom(64)
        return time.monotonic() - t0
    finally:
        s.close()


@unittest.skipUnless(real(), "needs a writable app cgroup (run tests/run.sh with NAP_TEST_CGROUP=1)")
class RealAwayAndDoze(unittest.TestCase):
    def setUp(self):
        hdir = os.path.join(os.environ["XDG_RUNTIME_DIR"], "hypr", "test")
        self.hypr = FakeHyprland(hdir)
        self.addCleanup(self.hypr.close)
        self.u = Units(self)
        self.addCleanup(self.u.thaw_all)
        spin = self.u.start("spin", "while True: pass")
        chat = self.u.start("player", ECHO)
        self.port = int(chat.stdout.readline())
        self.hypr.clients = [client(spin.pid, "Spinner", 1, "0x1"),
                             client(chat.pid, "org.telegram.desktop", 2, "0x2")]
        fresh_config()
        self.d = napd.Napd()
        self.d.habits.apps = {}
        self.thread = threading.Thread(target=self.d.run, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)
        wait(self, lambda: len(self.d.apps) == 2, "napd sees both apps")

    def stop(self):
        self.d.stop.set()
        self.d.dirty.set()
        self.thread.join(5)

    def test_lock_naps_the_app_on_screen_and_unlock_wakes_it_at_once(self):
        spin = self.d.apps[self.u.units["spin"]]
        self.assertTrue(spin.visible)
        self.hypr.lock(True)
        self.hypr.emit("activewindowv2>>")
        wait(self, lambda: self.d.away.why == "locked", "locked seen")
        wait(self, lambda: self.u.frozen("spin"), "on-screen app frozen while locked", timeout=20)
        self.assertTrue(spin.away_nap)
        t0 = time.monotonic()
        self.hypr.lock(False)          # no event: napd polls while the screen is covered
        wait(self, lambda: not self.u.frozen("spin"), "thawed on unlock", timeout=3)
        latency = time.monotonic() - t0
        print("\n  unlock to thawed: %.0f ms" % (latency * 1000), file=sys.stderr)
        self.assertLess(latency, 0.5)
        self.assertIsNone(self.d.habits.get("spinner"))

    def test_a_dozing_messenger_answers_within_about_a_second(self):
        self.assertTrue(self.d.handle({"cmd": "nap", "arg": "org.telegram.desktop"})["ok"])
        app = self.d.apps[self.u.units["player"]]
        wait(self, lambda: app.napping and self.u.frozen("player"), "dozing")
        self.assertEqual(app.tier, "doze")
        rtts = []
        for _ in range(8):
            time.sleep(random.Random(len(rtts)).uniform(0.1, 0.9))
            rtts.append(udp_rtt(self.port))
        self.assertTrue(app.napping)
        print("\n  dozing messenger round trips (ms): %s" % " ".join("%.0f" % (r * 1000) for r in rtts), file=sys.stderr)
        self.assertLess(max(rtts), 1.5)
        # A plain nap answers only on its breaths (every breathe_interval s).
        self.d.cfg["messengerTier"] = False
        self.d.handle({"cmd": "wake", "arg": "org.telegram.desktop"})
        app.woken_until = 0
        self.d.handle({"cmd": "nap", "arg": "org.telegram.desktop"})
        wait(self, lambda: app.napping and app.tier == "" and self.u.frozen("player"), "plain nap")
        slow = [udp_rtt(self.port) for _ in range(3)]
        print("  same app on a plain nap (ms): %s" % " ".join("%.0f" % (r * 1000) for r in slow), file=sys.stderr)
        self.assertGreater(max(slow), max(rtts))


@unittest.skipUnless(real(), "needs a writable app cgroup (run tests/run.sh with NAP_TEST_CGROUP=1)")
class KillNine(unittest.TestCase):
    """SIGKILL a real napd process mid-nap and mid-breath, again and again."""

    def test_sigkill_at_random_moments_never_leaves_anything_frozen(self):
        hdir = os.path.join(os.environ["XDG_RUNTIME_DIR"], "hypr", "test")
        hypr = FakeHyprland(hdir)
        self.addCleanup(hypr.close)
        u = Units(self)
        self.addCleanup(u.thaw_all)
        spin = u.start("spin", "while True: pass")
        chat = u.start("player", ECHO)
        int(chat.stdout.readline())
        hypr.clients = [client(spin.pid, "Spinner", 2, "0x1"), client(chat.pid, "org.telegram.desktop", 3, "0x2")]
        fresh_config()
        rng = random.Random(9)
        ctl = os.path.join(os.environ["XDG_RUNTIME_DIR"], "omarchy-nap", "control.sock")
        frozen_at_kill = 0
        for round_ in range(6):
            proc = subprocess.Popen([sys.executable, NAPD], stderr=subprocess.DEVNULL)
            try:
                wait(self, lambda: os.path.exists(ctl), "control socket", timeout=10)
                for target in ("Spinner", "org.telegram.desktop"):
                    for _ in range(50):
                        if napd_cmd(ctl, {"cmd": "nap", "arg": target}).get("ok"):
                            break
                        time.sleep(0.1)
                wait(self, lambda: u.frozen("spin") and (u.frozen("player") or True), "napping", timeout=10)
                time.sleep(rng.uniform(0.05, 2.5))     # anywhere: mid-breath or frozen
                frozen_at_kill += sum(u.frozen(n) for n in ("spin", "player"))
            finally:
                proc.send_signal(signal.SIGKILL)
                proc.wait()
            # What systemd's ExecStopPost runs.
            subprocess.run([sys.executable, NAPD, "--thaw-recorded"], check=True, stderr=subprocess.DEVNULL)
            self.assertFalse(u.frozen("spin"), round_)
            self.assertFalse(u.frozen("player"), round_)
            with open(ROOT + u.units["spin"] + "/cgroup.freeze") as fh:
                self.assertEqual(fh.read().strip(), "0")
            self.assertFalse(os.path.exists(napd.FROZEN_RECORD), round_)
            os.unlink(ctl) if os.path.exists(ctl) else None
        # The kills really did land on frozen apps.
        self.assertGreater(frozen_at_kill, 0)

    def test_a_fresh_napd_recovers_what_a_killed_one_froze(self):
        hdir = os.path.join(os.environ["XDG_RUNTIME_DIR"], "hypr", "test")
        hypr = FakeHyprland(hdir)
        self.addCleanup(hypr.close)
        u = Units(self)
        self.addCleanup(u.thaw_all)
        spin = u.start("spin", "while True: pass")
        hypr.clients = [client(spin.pid, "Spinner", 2, "0x1")]
        fresh_config()
        ctl = os.path.join(os.environ["XDG_RUNTIME_DIR"], "omarchy-nap", "control.sock")
        proc = subprocess.Popen([sys.executable, NAPD], stderr=subprocess.DEVNULL)
        wait(self, lambda: os.path.exists(ctl), "control socket")
        for _ in range(50):
            if napd_cmd(ctl, {"cmd": "nap", "arg": "Spinner"}).get("ok"):
                break
            time.sleep(0.1)
        wait(self, lambda: u.frozen("spin"), "frozen")
        proc.send_signal(signal.SIGKILL)
        proc.wait()
        self.assertTrue(u.frozen("spin"))
        # No ExecStopPost this time: the next napd's startup recovery thaws it
        # (the app is on screen now, so it stays awake).
        hypr.set_workspace(2)
        os.unlink(ctl)
        proc = subprocess.Popen([sys.executable, NAPD], stderr=subprocess.DEVNULL)
        try:
            wait(self, lambda: not u.frozen("spin"), "thawed by the next napd")
        finally:
            proc.terminate()
            proc.wait(5)
        self.assertFalse(u.frozen("spin"))


def napd_cmd(path, msg):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(3)
    try:
        s.connect(path)
        s.sendall((json.dumps(msg) + "\n").encode())
        data = b""
        while not data.endswith(b"\n"):
            chunk = s.recv(4096)
            if not chunk:
                break
            data += chunk
        return json.loads(data.decode() or "{}")
    except (OSError, ValueError):
        return {}
    finally:
        s.close()


if __name__ == "__main__":
    unittest.main()
