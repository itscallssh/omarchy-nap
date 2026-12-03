import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bin"))
import smart  # noqa: E402

BASE = 300.0


class SmartWait(unittest.TestCase):
    def test_no_history_keeps_the_base(self):
        self.assertEqual(smart.smart_wait(BASE), (BASE, []))

    def test_frequent_returns_wait_longer(self):
        habit = {"gaps": [240, 330, 400, 280, 360], "restless": 0}
        wait, factors = smart.smart_wait(BASE, habit)
        self.assertIn("habit.longer", factors)
        self.assertGreater(wait, 360)
        self.assertLessEqual(wait, BASE * smart.MAX_FACTOR)

    def test_rare_returns_nap_sooner(self):
        habit = {"gaps": [3600, 5400, 2400, 7200], "restless": 0}
        wait, factors = smart.smart_wait(BASE, habit)
        self.assertEqual(factors, ["habit.sooner"])
        self.assertEqual(wait, 150)

    def test_quick_returns_dont_change_it(self):
        # Alt-tab flicks never reach the wait, so they say nothing about it.
        habit = {"gaps": [10, 12, 8, 15], "restless": 0}
        self.assertEqual(smart.smart_wait(BASE, habit), (BASE, []))

    def test_restless_waits_longer_and_beats_heavy(self):
        wait, factors = smart.smart_wait(BASE, {"gaps": [], "restless": 2}, bg_rate=0.9)
        self.assertEqual(factors, ["restless"])
        self.assertAlmostEqual(wait, BASE * 1.7)

    def test_heavy_battery_focus_stack_but_floor_at_a_minute(self):
        wait, factors = smart.smart_wait(BASE, None, bg_rate=0.5, on_battery=True, battery=80, focus=True)
        self.assertEqual(factors, ["heavy", "battery", "focus"])
        self.assertAlmostEqual(wait, max(60, BASE * 0.6 * 0.6 * 0.5))
        wait, factors = smart.smart_wait(BASE, None, on_battery=True, battery=12)
        self.assertEqual(factors, ["lowBattery"])
        self.assertEqual(wait, 105)
        self.assertEqual(smart.smart_wait(60, None, bg_rate=1, focus=True)[0], 60)


class HabitsStore(unittest.TestCase):
    def test_learns_and_persists(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "habits.json")
            h = smart.Habits(path)
            for gap in (200, 300, 3, 400):
                h.came_back("Discord", gap)
            h.napped("discord")
            h.woke_after("discord", 20)
            h.woke_after("discord", 600)
            h.save()
            again = smart.Habits(path)
            e = again.get("DISCORD")
            self.assertEqual(e["gaps"], [200, 300, 400])
            self.assertEqual(e["naps"], 1)
            self.assertEqual(e["restless"], 1.0)
            summary = smart.habit_summary("discord", e, BASE)
            self.assertEqual(summary["returns"], 3)
            self.assertEqual(summary["typicalGap"], 300)
            again.forget("discord")
            self.assertIsNone(again.get("discord"))

    def test_bad_file_is_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "habits.json")
            with open(path, "w") as fh:
                fh.write("{not json")
            self.assertEqual(smart.Habits(path).apps, {})
            with open(path, "w") as fh:
                fh.write('{"apps": {"x": {"gaps": ["a", -1, 50, 1e9], "restless": 99}}}')
            e = smart.Habits(path).get("x")
            self.assertEqual(e["gaps"], [50.0])
            self.assertEqual(e["restless"], 10.0)

    def test_history_is_capped(self):
        h = smart.Habits()
        for i in range(100):
            h.came_back("a", 100 + i)
        self.assertEqual(len(h.get("a")["gaps"]), smart.HISTORY)


class Power(unittest.TestCase):
    def make(self, d, name, **files):
        os.makedirs(os.path.join(d, name))
        for k, v in files.items():
            with open(os.path.join(d, name, k), "w") as fh:
                fh.write(v + "\n")

    def test_laptop_and_desktop(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(smart.read_power(d), (False, None))
            self.make(d, "BAT0", type="Battery", status="Discharging", capacity="41")
            self.make(d, "hidpp_battery_0", type="Battery", scope="Device", status="Discharging", capacity="5")
            self.assertEqual(smart.read_power(d), (True, 41))
            self.make(d, "AC", type="Mains", online="1")
            self.assertEqual(smart.read_power(d), (False, 41))
        self.assertEqual(smart.read_power("/nonexistent"), (False, None))


if __name__ == "__main__":
    unittest.main()
