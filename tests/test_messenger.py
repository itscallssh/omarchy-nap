"""The messenger tier: dozing apps breathe every second so messages arrive."""
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import stubs  # noqa: E402

stubs.env_dirs("nap-msg-")
sys.path.insert(0, os.path.join(HERE, "..", "bin"))
import napd  # noqa: E402

OMARCHY = os.environ.get("OMARCHY_PATH") or "/workspace/work/omarchy"


class Classes(unittest.TestCase):
    MESSENGERS = napd.DEFAULT_CONFIG["messengers"]

    def test_omarchys_own_web_app_classes(self):
        # StartupWMClass in Omarchy's applications/*.desktop, as
        # omarchy-webapp-window-class prints them.
        for klass in ("chrome-discord.com__channels_@me-Default", "chrome-web.whatsapp.com__-Default",
                      "chrome-messages.google.com__web_conversations-Default"):
            self.assertTrue(napd.class_matches(klass, self.MESSENGERS), klass)

    @unittest.skipUnless(os.path.exists(os.path.join(OMARCHY, "bin", "omarchy-webapp-window-class")), "no Omarchy checkout")
    def test_classes_the_omarchy_script_makes(self):
        script = os.path.join(OMARCHY, "bin", "omarchy-webapp-window-class")
        for url in ("https://web.whatsapp.com/", "https://app.slack.com/client", "https://discord.com/channels/@me",
                    "https://web.telegram.org/a/", "https://teams.microsoft.com/v2/", "https://chat.google.com/",
                    "https://www.messenger.com/", "https://app.element.io/"):
            klass = subprocess.run(["bash", script, url], capture_output=True, text=True).stdout.strip()
            self.assertTrue(napd.class_matches(klass, self.MESSENGERS), (url, klass))
        # Other web apps are not messengers.
        for url in ("https://youtube.com/", "https://x.com/", "https://app.hey.com/", "https://basecamp.com/"):
            klass = subprocess.run(["bash", script, url], capture_output=True, text=True).stdout.strip()
            self.assertFalse(napd.class_matches(klass, self.MESSENGERS), (url, klass))

    def test_native_and_other_browsers(self):
        for klass in ("org.telegram.desktop", "discord", "vesktop", "Slack", "signal", "Element",
                      "com.rtosta.zapzap", "brave-web.whatsapp.com__-Default", "chromium-app.slack.com__client-Profile_1"):
            self.assertTrue(napd.class_matches(klass, self.MESSENGERS), klass)
        for klass in ("chromium", "firefox", "Alacritty", "spotify"):
            self.assertFalse(napd.class_matches(klass, self.MESSENGERS), klass)


class Doze(unittest.TestCase):
    def setUp(self):
        self.cg = stubs.StubCgroups()
        self.h = stubs.StubHypr()
        self.tg = stubs.unit("telegram")
        self.ed = stubs.unit("folio")
        self.cg.add(self.tg, [501])
        self.cg.add(self.ed, [601])
        self.h.clients = [self.h.client(501, "org.telegram.desktop", 2), self.h.client(601, "Folio", 3)]
        self.d, self.clock = stubs.daemon(napd, self.cg, self.h)
        self.d.anr_enabled, self.d.anr_threshold = True, 3
        self.d.refresh_windows()
        for app in self.d.apps.values():
            app.forced_until = self.clock() + 10
        self.d.evaluate()
        self.app = self.d.apps[self.tg]

    def run_for(self, seconds, busy=None, dt=0.01):
        """Drives doze_tick like the main loop does. busy(t) says whether the
        app would use its whole breath at time t. Returns breath spans."""
        spans = []
        end = self.clock() + seconds
        opened = None
        while self.clock() < end:
            if self.app.doze_open and busy is not None and busy(self.clock()):
                self.cg.units[self.tg]["cpu"] += int(dt * 1e6)
            was = self.app.doze_open
            self.d.doze_tick()
            if not was and self.app.doze_open:
                opened = self.clock()
            if was and not self.app.doze_open:
                spans.append((opened, self.clock() - opened))
            self.clock.advance(dt)
        return spans

    def test_tiers(self):
        self.assertTrue(self.app.napping)
        self.assertEqual(self.app.tier, "doze")
        self.assertEqual(self.d.apps[self.ed].tier, "")

    def test_breathes_every_second_for_200ms(self):
        spans = self.run_for(10.0)
        self.assertGreaterEqual(len(spans), 7)
        starts = [s[0] for s in spans]
        gaps = [b - a for a, b in zip(starts, starts[1:])]
        # Closed for 1 s between breaths of 0.2 s: a message waits at most ~1.2 s.
        self.assertTrue(all(1.15 <= g <= 1.25 for g in gaps), gaps)
        self.assertTrue(all(0.19 <= s[1] <= 0.22 for s in spans), spans)
        self.assertTrue(self.cg.frozen(self.tg))

    def test_a_busy_breath_is_stretched_but_bounded(self):
        # Work arrives at t0+3 and takes 1 s of CPU.
        t0 = self.clock()
        spans = self.run_for(8.0, busy=lambda t: t0 + 3 <= t < t0 + 4)
        longest = max(s[1] for s in spans)
        self.assertGreater(longest, 0.7)
        # Never longer than the breath plus the 2 s cap (and one step).
        self.assertLess(longest, 0.2 + napd.Napd.DOZE_MAX_EXTRA + napd.Napd.DOZE_STEP + 0.05)
        # Endless work still gets frozen again: the cap holds.
        spans = self.run_for(12.0, busy=lambda t: True)
        self.assertTrue(all(s[1] < 2.5 for s in spans), spans)
        self.assertTrue(self.d.force_eval)

    def test_a_messenger_that_is_always_busy_is_still_held_down(self):
        spans = self.run_for(60.0, busy=lambda t: True)
        open_time = sum(sp[1] for sp in spans[3:])
        window = spans[-1][0] + spans[-1][1] - spans[3][0]
        duty = open_time / window
        # Plain breaths alone are 0.2 / 1.2 = 17%; the bucket adds ~0.1 s a second.
        self.assertLess(duty, 0.30, duty)
        self.assertGreater(duty, 0.15, duty)

    def test_a_burst_after_a_quiet_spell_gets_the_whole_stretch(self):
        self.run_for(30.0)                       # quiet: the bucket refills
        t0 = self.clock()
        spans = self.run_for(6.0, busy=lambda t: t0 + 1 <= t < t0 + 3)
        self.assertGreater(max(sp[1] for sp in spans), 1.5)

    def test_never_writes_to_a_recreated_unit(self):
        self.run_for(1.5)
        new = self.cg.recreate(self.tg)
        self.cg.log.clear()
        self.run_for(3.0)
        self.assertFalse(any(e[2] == new for e in self.cg.log))

    def test_on_screen_wakes_it_mid_breath(self):
        while not self.app.doze_open:
            self.d.doze_tick()
            self.clock.advance(0.01)
        self.h.monitors[0]["activeWorkspace"] = {"id": 2, "name": "2"}
        self.d.refresh_windows()
        self.assertFalse(self.app.napping)
        self.assertFalse(self.cg.frozen(self.tg))
        self.run_for(3.0)
        self.assertFalse(self.cg.frozen(self.tg))

    def test_breath_interval_stays_under_hyprlands_dialog(self):
        for missed in (1, 2, 3, 5):
            self.d.anr_threshold = missed
            self.assertLess(self.d.doze_interval() + 0.2, max(1.5, missed * 1.5))

    def test_tier_off_naps_it_fully(self):
        self.d.cfg["messengerTier"] = False
        self.d.handle({"cmd": "wake", "arg": "all"})
        for app in self.d.apps.values():
            app.woken_until = 0
            app.forced_until = self.clock() + 10
        self.d.evaluate()
        self.assertTrue(self.app.napping)
        self.assertEqual(self.app.tier, "")
        self.assertIsNone(self.d.doze_tick())

    def test_snapshot(self):
        snap = self.d.snapshot()
        row = [a for a in snap["apps"] if a["klass"] == "org.telegram.desktop"][0]
        self.assertEqual(row["tier"], "doze")
        self.assertEqual(snap["dozing"], 1)


if __name__ == "__main__":
    unittest.main()
