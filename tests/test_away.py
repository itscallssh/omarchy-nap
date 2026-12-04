"""Away mode: lock, screensaver, display off and idle, on Omarchy 4 (the
shell's session lock and layer-surface screensaver) and Omarchy 3 (hyprlock,
hypridle and the "Screensaver" Alacritty window)."""
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import stubs  # noqa: E402

stubs.env_dirs("nap-away-")
sys.path.insert(0, os.path.join(HERE, "..", "bin"))
import away  # noqa: E402
import napd  # noqa: E402

MON = {"id": 0, "name": "eDP-1", "activeWorkspace": {"id": 1}, "dpmsStatus": True, "solitaryBlockedBy": ["WINDOWS"]}


class ScreenState(unittest.TestCase):
    def test_omarchy4_session_lock(self):
        locked = dict(MON, solitaryBlockedBy=["WINDOWS", "LOCK"])
        self.assertTrue(away.screen_state([locked])["locked"])
        self.assertFalse(away.screen_state([MON])["locked"])
        self.assertTrue(away.screen_state([MON])["lockKnown"])
        # A LOCK on any one monitor is the session lock.
        self.assertTrue(away.screen_state([MON, locked])["locked"])

    def test_old_hyprland_falls_back_on_hyprlock(self):
        old = {"id": 0, "activeWorkspace": {"id": 1}, "dpmsStatus": True}
        self.assertFalse(away.screen_state([old])["locked"])
        self.assertTrue(away.screen_state([old], hyprlock=True)["locked"])
        # When Hyprland reports the lock, a stray hyprlock process doesn't
        # override it.
        self.assertFalse(away.screen_state([MON], hyprlock=True)["locked"])

    def test_screensaver_layer_any_nesting(self):
        layers = {"eDP-1": {"levels": {"0": [], "3": [{"namespace": "org.omarchy.screensaver"}]}}}
        self.assertTrue(away.screen_state([MON], layers)["screensaver"])
        self.assertTrue(away.screen_state([MON], [[{"namespace": "org.omarchy.screensaver"}]])["screensaver"])
        self.assertFalse(away.screen_state([MON], {"x": {"levels": {"2": [{"namespace": "walker"}]}}})["screensaver"])
        self.assertFalse(away.screen_state([MON], "garbage")["screensaver"])

    def test_omarchy3_screensaver_window(self):
        saver = {"class": "Screensaver", "mapped": True}
        self.assertTrue(away.screen_state([MON], clients=[saver])["screensaver"])
        self.assertFalse(away.screen_state([MON], clients=[dict(saver, mapped=False)])["screensaver"])
        self.assertFalse(away.screen_state([MON], clients=[{"class": "Alacritty"}])["screensaver"])

    def test_display_off_needs_every_enabled_monitor_dark(self):
        off = dict(MON, dpmsStatus=False)
        on = dict(MON, id=1, dpmsStatus=True)
        gone = dict(MON, id=2, dpmsStatus=True, disabled=True)
        self.assertTrue(away.screen_state([off])["displayOff"])
        self.assertFalse(away.screen_state([off, on])["displayOff"])
        self.assertTrue(away.screen_state([off, gone])["displayOff"])
        self.assertFalse(away.screen_state([])["displayOff"])
        self.assertFalse(away.screen_state([{"id": 0}])["displayOff"])

    def test_hyprlock_by_comm_of_this_user_only(self):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root)
        os.makedirs(os.path.join(root, "42"))
        with open(os.path.join(root, "42", "comm"), "w") as fh:
            fh.write("hyprlock\n")
        os.makedirs(os.path.join(root, "self"))
        self.assertTrue(away.hyprlock_running(proc=root))
        self.assertFalse(away.hyprlock_running(uid=os.getuid() + 1, proc=root))
        self.assertFalse(away.hyprlock_running(proc=os.path.join(root, "missing")))


class StateMachine(unittest.TestCase):
    def test_reasons_and_since(self):
        s = away.AwayState()
        self.assertFalse(s.update(1.0, screen={}, idle=False))
        self.assertTrue(s.update(2.0, idle=True))
        self.assertEqual((s.why, s.since, s.covered), ("idle", 2.0, False))
        # Locking while idle keeps the original start.
        self.assertTrue(s.update(3.0, screen={"locked": True}))
        self.assertEqual((s.why, s.since, s.covered), ("locked", 2.0, True))
        self.assertTrue(s.update(4.0, screen={}, idle=False))
        self.assertEqual((s.why, s.since, s.away), ("", None, False))

    def test_screen_wins_over_idle_order(self):
        s = away.AwayState()
        s.update(1.0, screen={"screensaver": True, "displayOff": True}, idle=True)
        self.assertEqual(s.why, "screensaver")


class Wire(unittest.TestCase):
    def test_messages_roundtrip(self):
        msg = away.message(5, 1, struct.pack("=I", 9) + away._string("wl_seat") + struct.pack("=II", 1, 3))
        msgs, rest = away.parse_messages(msg + msg[:5])
        self.assertEqual(rest, msg[:5])
        obj, op, payload = msgs[0]
        self.assertEqual((obj, op), (5, 1))
        name, off = away.read_string(payload, 4)
        self.assertEqual(name, "wl_seat")
        self.assertEqual(off % 4, 0)
        self.assertEqual(len(away._string("abc")) % 4, 0)   # "abc\0": no padding needed
        self.assertEqual(len(away._string("abcd")), 4 + 8)  # "abcd\0" padded to 8

    def test_bad_input_raises_not_hangs(self):
        with self.assertRaises(ValueError):
            away.parse_messages(struct.pack("=II", 1, (4 << 16)))
        with self.assertRaises((ValueError, struct.error)):
            away.read_string(struct.pack("=I", 50) + b"ab", 0)

    def test_socket_path(self):
        rt = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, rt)
        open(os.path.join(rt, "wayland-3"), "w").close()
        open(os.path.join(rt, "wayland-3.lock"), "w").close()
        self.assertEqual(away.wayland_socket_path({"XDG_RUNTIME_DIR": rt}), os.path.join(rt, "wayland-3"))
        self.assertEqual(away.wayland_socket_path({"XDG_RUNTIME_DIR": rt, "WAYLAND_DISPLAY": "wayland-3"}),
                         os.path.join(rt, "wayland-3"))
        self.assertIsNone(away.wayland_socket_path({"XDG_RUNTIME_DIR": os.path.join(rt, "none")}))


class FakeCompositor:
    """The server side of just enough Wayland: a registry with the globals
    asked for, and an idle notification that can be fired by hand."""

    def __init__(self, path, idle_notify=True):
        self.path = path
        self.idle_notify = idle_notify
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(path)
        self.srv.listen(4)
        self.conn = None
        self.note = None
        self.timeout_ms = None
        self.binds = []
        self.ready = threading.Event()
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        conn, _ = self.srv.accept()
        self.conn = conn
        buf = b""
        registry = None
        while True:
            try:
                data = conn.recv(4096)
            except OSError:
                return
            if not data:
                return
            msgs, buf = away.parse_messages(buf + data)
            for obj, op, payload in msgs:
                if obj == 1 and op == 1:
                    (registry,) = struct.unpack_from("=I", payload)
                    globs = [(1, "wl_compositor", 5), (2, "wl_seat", 7)]
                    if self.idle_notify:
                        globs.append((3, "ext_idle_notifier_v1", 2))
                    for name, iface, ver in globs:
                        conn.sendall(away.message(registry, 0, struct.pack("=I", name) + away._string(iface) + struct.pack("=I", ver)))
                elif obj == 1 and op == 0:
                    (cb,) = struct.unpack_from("=I", payload)
                    conn.sendall(away.message(cb, 0, struct.pack("=I", 0)))
                elif obj == registry and op == 0:
                    (name,) = struct.unpack_from("=I", payload)
                    iface, off = away.read_string(payload, 4)
                    ver, new = struct.unpack_from("=II", payload, off)
                    self.binds.append((name, iface, ver, new))
                elif op == 1 and self.binds and obj == self.binds[-1][3]:
                    self.note, self.timeout_ms, seat = struct.unpack_from("=III", payload)
                    self.seat = seat
                    self.ready.set()

    def fire(self, op):
        self.conn.sendall(away.message(self.note, op))

    def close(self):
        for s in (self.conn, self.srv):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except (OSError, AttributeError):
                pass
            try:
                s.close()
            except (OSError, AttributeError):
                pass


class IdleClient(unittest.TestCase):
    def start(self, idle_notify=True, timeout=7):
        rt = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, rt)
        comp = FakeCompositor(os.path.join(rt, "wayland-1"), idle_notify)
        self.addCleanup(comp.close)
        events = []
        w = away.IdleWatcher(timeout, events.append, path=comp.path)
        self.addCleanup(w.close)
        threading.Thread(target=w.run, daemon=True).start()
        return comp, w, events

    def wait(self, cond, what):
        end = time.monotonic() + 3
        while time.monotonic() < end:
            if cond():
                return
            time.sleep(0.01)
        self.fail("timed out: " + what)

    def test_binds_seat_and_notifier_and_follows_events(self):
        comp, w, events = self.start()
        self.assertTrue(comp.ready.wait(3))
        self.assertEqual([(b[1], b[2]) for b in comp.binds], [("wl_seat", 1), ("ext_idle_notifier_v1", 1)])
        self.assertEqual(comp.seat, comp.binds[0][3])
        self.assertEqual(comp.timeout_ms, 7000)
        self.wait(lambda: w.status == "ok", "ok")
        comp.fire(0)
        self.wait(lambda: events == [True], "idled")
        comp.fire(1)
        self.wait(lambda: events == [True, False], "resumed")

    def test_unsupported_compositor(self):
        comp, w, events = self.start(idle_notify=False)
        self.wait(lambda: w.status == "unsupported", "unsupported")
        self.assertEqual(events, [])

    def test_lost_link_is_never_left_idle(self):
        comp, w, events = self.start()
        self.assertTrue(comp.ready.wait(3))
        self.wait(lambda: w.status == "ok", "ok")
        comp.fire(0)
        self.wait(lambda: events == [True], "idled")
        comp.close()
        self.wait(lambda: events == [True, False], "not idle after the link dropped")


@unittest.skipUnless(shutil.which("sway"), "sway isn't installed (a real compositor with ext-idle-notify-v1)")
class RealCompositor(unittest.TestCase):
    """The same client against wlroots: sway 1.10 headless."""

    def test_idled_and_resumed_from_real_sway(self):
        rt = tempfile.mkdtemp(prefix="nap-sway-")
        os.chmod(rt, 0o700)
        self.addCleanup(shutil.rmtree, rt, True)
        env = dict(os.environ, XDG_RUNTIME_DIR=rt, WLR_BACKENDS="headless", WLR_LIBINPUT_NO_DEVICES="1",
                   WLR_RENDERER="pixman")
        env.pop("WAYLAND_DISPLAY", None)
        proc = subprocess.Popen(["sway", "-c", "/dev/null"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (proc.terminate(), proc.wait(5)))
        end = time.monotonic() + 10
        path = None
        while time.monotonic() < end and path is None:
            path = away.wayland_socket_path({"XDG_RUNTIME_DIR": rt})
            time.sleep(0.05)
        if path is None:
            self.skipTest("sway didn't start here")
        events = []
        t0 = time.monotonic()
        w = away.IdleWatcher(1.0, lambda i: events.append((time.monotonic() - t0, i)), path=path)
        self.addCleanup(w.close)
        threading.Thread(target=w.run, daemon=True).start()
        end = time.monotonic() + 5
        while time.monotonic() < end and not events:
            time.sleep(0.02)
        self.assertEqual(w.status, "ok")
        self.assertTrue(events and events[0][1] is True, events)
        self.assertGreaterEqual(events[0][0], 0.9)
        ipc = [n for n in os.listdir(rt) if n.startswith("sway-ipc")]
        subprocess.run(["swaymsg", "-s", os.path.join(rt, ipc[0]), "seat", "-", "cursor", "move", "3", "3"],
                       capture_output=True, check=True)
        end = time.monotonic() + 3
        while time.monotonic() < end and len(events) < 2:
            time.sleep(0.02)
        self.assertEqual([e[1] for e in events[:2]], [True, False])


class DaemonAway(unittest.TestCase):
    """The daemon's away decisions, with stub cgroups and Hyprland."""

    def setUp(self):
        self.cg = stubs.StubCgroups()
        self.h = stubs.StubHypr()
        self.ed = stubs.unit("editor")
        self.br = stubs.unit("browser")
        self.saver = stubs.unit("saver")
        self.pw = stubs.unit("onepass")
        self.cg.add(self.ed, [101])
        self.cg.add(self.br, [201])
        self.cg.add(self.saver, [301])
        self.cg.add(self.pw, [401])
        self.h.clients = [self.h.client(101, "Folio", 1), self.h.client(201, "Browser", 2),
                          self.h.client(401, "1Password", 3)]
        self.d, self.clock = stubs.daemon(napd, self.cg, self.h)
        self.d.refresh_windows()

    def step(self, dt=0.0):
        self.clock.advance(dt)
        self.d.refresh_windows()
        self.d.evaluate()

    def app(self, cg):
        return self.d.apps[cg]

    def test_lock_naps_the_visible_app_after_the_short_wait_and_unlock_wakes_it(self):
        self.step()
        self.assertTrue(self.app(self.ed).visible)
        self.h.lock(True)
        self.step(1)
        self.assertEqual(self.d.away.why, "locked")
        self.assertFalse(self.app(self.ed).visible)
        self.step(30)
        self.assertFalse(self.app(self.ed).napping)
        self.step(31)
        self.assertTrue(self.app(self.ed).napping)
        self.assertTrue(self.app(self.ed).away_nap)
        self.assertIn("away", self.app(self.ed).factors)
        self.h.lock(False)
        self.clock.advance(1)
        self.d.refresh_windows()      # no evaluation needed: it wakes on sight
        self.assertFalse(self.app(self.ed).napping)
        self.assertFalse(self.cg.frozen(self.ed))
        # The browser was off screen before and after: it stays asleep.
        self.assertTrue(self.app(self.br).napping)

    def test_unlock_teaches_smart_mode_nothing(self):
        self.step()
        self.h.lock(True)
        self.step(1)
        self.step(120)
        self.h.lock(False)
        self.step(1)
        self.assertIsNone(self.d.habits.get("folio"))
        self.assertEqual(int(self.d.stats.get("awayNapsToday", 0)) > 0, True)

    def test_screensaver_window_and_1password_are_never_frozen(self):
        self.h.clients.append(dict(self.h.client(301, "Screensaver", 1)))
        self.step()
        self.assertEqual(self.d.away.why, "screensaver")
        self.step(600)
        self.assertFalse(self.cg.frozen(self.saver))
        self.assertFalse(self.cg.frozen(self.pw))
        self.assertEqual(self.app(self.saver).reason, "protected")
        self.assertEqual(self.app(self.pw).reason, "protected")
        self.assertTrue(self.cg.frozen(self.ed))

    def test_screensaver_layer_and_display_off(self):
        self.h.screensaver(True)
        self.step(1)
        self.assertEqual(self.d.away.why, "screensaver")
        self.h.screensaver(False)
        self.step(1)
        self.assertFalse(self.d.away.away)
        self.h.dpms(False)
        self.step(1)
        self.assertEqual(self.d.away.why, "displayOff")
        self.step(61)
        self.assertTrue(self.app(self.ed).napping)
        self.h.dpms(True)
        self.d.refresh_windows()
        self.assertFalse(self.app(self.ed).napping)

    def test_idle_only_naps_what_is_off_screen(self):
        # Idle with a lit, unlocked screen: someone may be reading it, so
        # the window on screen stays awake; the hidden browser naps soon.
        self.step()
        self.d.idle_watcher = type("W", (), {"idle": True, "status": "ok"})()
        self.step(1)
        self.assertEqual(self.d.away.why, "idle")
        self.step(61)
        self.assertFalse(self.app(self.ed).napping)
        self.assertTrue(self.app(self.br).napping)
        self.assertTrue(self.app(self.br).away_nap)

    def test_away_wait_counts_from_when_the_user_left(self):
        self.step()
        self.step(200)                # the browser has been hidden 200 s
        self.h.lock(True)
        self.step(1)
        self.step(58)                 # 58 s after the lock was seen
        self.assertFalse(self.app(self.br).napping)
        self.step(2)                  # 60 s: the away wait is up
        self.assertTrue(self.app(self.br).napping)

    def test_keep_awake_reasons_still_hold_while_away(self):
        self.d.gather_signals = lambda c: {"audio": {201}}
        self.h.lock(True)
        self.step(1)
        self.step(600)
        self.assertFalse(self.app(self.br).napping)
        self.assertEqual(self.app(self.br).reason, "audio")

    def test_away_off_changes_nothing(self):
        self.d.cfg["away"] = False
        self.h.lock(True)
        self.step(1)
        self.step(120)
        self.assertFalse(self.d.away.away)
        self.assertFalse(self.app(self.ed).napping)
        self.assertTrue(self.app(self.ed).visible)

    def test_snapshot_reports_away(self):
        self.h.lock(True)
        self.step(1)
        snap = self.d.snapshot()
        self.assertTrue(snap["away"]["active"])
        self.assertEqual(snap["away"]["why"], "locked")
        self.assertGreater(snap["away"]["since"], 0)


if __name__ == "__main__":
    unittest.main()
