"""Handing memory back (memory.reclaim) and turning saved CPU into energy."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import stubs  # noqa: E402

stubs.env_dirs("nap-mem-")
sys.path.insert(0, os.path.join(HERE, "..", "bin"))
import energy  # noqa: E402
import napd  # noqa: E402

MiB = 1 << 20


class ReclaimPolicy(unittest.TestCase):
    def setUp(self):
        self.cg = stubs.StubCgroups()
        self.h = stubs.StubHypr()
        self.u = stubs.unit("chat")
        self.cg.add(self.u, [701], mem=1000 * MiB)
        self.h.clients = [self.h.client(701, "Chat", 2)]
        self.d, self.clock = stubs.daemon(napd, self.cg, self.h, cfg={"reclaim": "always"})
        self.d.refresh_windows()
        self.app = self.d.apps[self.u]
        self.app.forced_until = self.clock() + 10
        self.d.evaluate()
        self.assertTrue(self.app.napping)

    def test_waits_for_a_long_nap(self):
        self.clock.advance(29 * 60)
        self.assertEqual(self.d.reclaim(), 0)
        self.clock.advance(61)
        self.assertEqual(self.d.reclaim(), 100 * MiB)   # a tenth of what it holds

    def test_steps_are_spaced_and_stop_at_half(self):
        self.clock.advance(31 * 60)
        total = 0
        for _ in range(40):
            total += self.d.reclaim()
            self.assertEqual(self.d.reclaim(), 0)        # at most one step per 10 minutes
            self.clock.advance(601)
        self.assertEqual(self.cg.units[self.u]["mem"], 500 * MiB)
        self.assertEqual(total, 500 * MiB)
        self.assertEqual(int(self.d.stats["ramFreedToday"]), 500 * MiB)
        self.assertEqual(self.d.snapshot()["memory"]["freedNow"], 500 * MiB)

    def test_steps_are_capped(self):
        self.cg.units[self.u]["mem"] = 8000 * MiB
        self.app.nap_mem = 8000 * MiB
        self.clock.advance(31 * 60)
        self.assertEqual(self.d.reclaim(), napd.Napd.RECLAIM_STEP_MAX)

    def test_small_apps_are_left_alone(self):
        self.cg.units[self.u]["mem"] = 60 * MiB
        self.app.nap_mem = 60 * MiB
        self.clock.advance(31 * 60)
        self.assertEqual(self.d.reclaim(), 0)

    def test_pressure_mode_waits_for_pressure(self):
        self.d.cfg["reclaim"] = "pressure"
        self.clock.advance(31 * 60)
        with mock.patch.object(napd.Napd, "memory_pressure", staticmethod(lambda *a: False)):
            self.assertEqual(self.d.reclaim(), 0)
        with mock.patch.object(napd.Napd, "memory_pressure", staticmethod(lambda *a: True)):
            self.assertGreater(self.d.reclaim(), 0)

    def test_off_and_unsupported(self):
        self.d.cfg["reclaim"] = "off"
        self.clock.advance(31 * 60)
        self.assertEqual(self.d.reclaim(), 0)
        self.d.cfg["reclaim"] = "always"
        self.cg.reclaim_ok = False
        self.assertEqual(self.d.reclaim(), 0)
        self.assertFalse(self.d.reclaim_supported)
        self.clock.advance(601)
        self.cg.log.clear()
        self.d.reclaim()
        self.assertEqual(self.cg.log, [])               # never asks again

    def test_a_recreated_unit_is_never_touched(self):
        self.clock.advance(31 * 60)
        self.cg.recreate(self.u)
        self.assertEqual(self.d.reclaim(), 0)

    def test_pressure_readings(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        mi, psi = os.path.join(tmp, "meminfo"), os.path.join(tmp, "psi")

        def write(avail, avg10):
            with open(mi, "w") as fh:
                fh.write("MemTotal: 1000000 kB\nMemFree: 1 kB\nMemAvailable: %d kB\n" % avail)
            with open(psi, "w") as fh:
                fh.write("some avg10=%.2f avg60=0.00 avg300=0.00 total=1\nfull avg10=0.00 avg60=0.00 avg300=0.00 total=0\n" % avg10)
        write(500000, 0.5)
        self.assertFalse(napd.Napd.memory_pressure(mi, psi))
        write(100000, 0.5)
        self.assertTrue(napd.Napd.memory_pressure(mi, psi))
        write(500000, 22.0)
        self.assertTrue(napd.Napd.memory_pressure(mi, psi))
        self.assertFalse(napd.Napd.memory_pressure(os.path.join(tmp, "x"), os.path.join(tmp, "y")))


APP_SLICE = "/user.slice/user-%d.slice/user@%d.service/app.slice" % (os.getuid(), os.getuid())


@unittest.skipUnless(os.environ.get("NAP_TEST_CGROUP") == "1", "needs a writable app cgroup (run tests/run.sh)")
class RealReclaim(unittest.TestCase):
    """memory.reclaim on a real frozen cgroup holding 64 MiB of page cache."""

    def test_reclaims_from_a_frozen_unit_through_the_bound_handle(self):
        unit = APP_SLICE + "/app-Hyprland-player-ab12cd.scope"
        path = "/sys/fs/cgroup" + unit
        if not os.path.exists(path + "/memory.reclaim"):
            self.skipTest("no memory.reclaim on this kernel or cgroup")
        # Beside the tests: a normal disk on a real machine. (This sandbox's
        # overlay root pins its page cache, so a blob there can't be reclaimed.)
        tmp = tempfile.mkdtemp(dir=HERE, prefix=".reclaim-")
        self.addCleanup(shutil.rmtree, tmp, True)
        blob = os.path.join(tmp, "blob")
        # Written and read from inside the test unit, so its 64 MiB of page
        # cache are charged there.
        code = ("import os,sys,time\nsys.stdin.readline()\nf=open(sys.argv[1],'wb')\n"
                "f.write(os.urandom(64<<20))\nf.flush()\nos.fsync(f.fileno())\nf.close()\n"
                "open(sys.argv[1],'rb').read()\nprint('r',flush=True)\ntime.sleep(60)")
        proc = subprocess.Popen([sys.executable, "-c", code, blob],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (proc.kill(), proc.wait()))
        subprocess.run(["sudo", "-n", "sh", "-c", "echo %d > %s/cgroup.procs" % (proc.pid, path)],
                       check=True, stderr=subprocess.DEVNULL)
        proc.stdin.write("go\n")
        proc.stdin.flush()
        self.assertEqual(proc.stdout.readline().strip(), "r")
        cg = napd.Cgroups()
        before = cg.memory(unit)
        self.assertGreater(before, 40 * MiB)
        ident = cg.ident(unit)
        self.assertTrue(cg.set_frozen(unit, True, ident))
        self.addCleanup(cg.thaw_checked, unit, ident)
        freed = cg.reclaim_bound(unit, ident, 32 * MiB)
        after = cg.memory(unit)
        self.assertGreaterEqual(freed, 16 * MiB, (before, after))
        self.assertLessEqual(after, before - 16 * MiB)
        # Bound: a stale ident touches nothing.
        self.assertEqual(cg.reclaim_bound(unit, ident + 12345, 32 * MiB), 0)
        print("\n  real reclaim: %d MiB -> %d MiB (asked 32, freed %d)" % (before >> 20, after >> 20, freed >> 20),
              file=sys.stderr)


class Energy(unittest.TestCase):
    def sysfs(self):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root)
        return root

    def write(self, path, value):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(str(value) + "\n")

    def test_battery_power_now_or_current_times_voltage(self):
        root = self.sysfs()
        self.write(os.path.join(root, "BAT0", "type"), "Battery")
        self.write(os.path.join(root, "BAT0", "status"), "Discharging")
        self.write(os.path.join(root, "BAT0", "power_now"), 12500000)
        self.write(os.path.join(root, "AC", "type"), "Mains")
        self.assertEqual(energy.battery_watts(root), (True, 12.5))
        os.unlink(os.path.join(root, "BAT0", "power_now"))
        self.write(os.path.join(root, "BAT0", "current_now"), 1000000)    # 1 A
        self.write(os.path.join(root, "BAT0", "voltage_now"), 11400000)   # 11.4 V
        d, w = energy.battery_watts(root)
        self.assertTrue(d)
        self.assertAlmostEqual(w, 11.4)
        self.assertTrue(energy.has_battery(root))
        self.assertEqual(energy.battery_watts(os.path.join(root, "none")), (False, None))

    def test_rapl_only_when_readable_and_wraps(self):
        root = self.sysfs()
        z = os.path.join(root, "intel-rapl:0")
        rng = 10 ** 10
        self.write(os.path.join(z, "energy_uj"), 1000)
        self.write(os.path.join(z, "max_energy_range_uj"), rng)
        self.write(os.path.join(root, "intel-rapl:0:0", "energy_uj"), 5)   # a subzone: not counted twice
        self.assertEqual(energy.rapl_zones(root), [z])
        stat = os.path.join(root, "stat")
        m = energy.Meter(powercap=root, supply=os.path.join(root, "ps"), stat=stat, clk_tck=100)
        # 10 readings, 30 s apart, between 0.5 and 3 busy cores at 4 W a core
        # over 6 W idle; the counter wraps once on the way.
        busy, uj = 0, rng - 10 ** 9
        for i in range(10):
            cores = 0.5 + (i % 4) * 0.8333
            self.write(stat, "cpu %d 0 0 %d 0 0 0 0 0 0\n" % (busy, 10 ** 6))
            self.write(os.path.join(z, "energy_uj"), uj % rng)
            m.sample(i * 30.0)
            busy += int(cores * 100 * 30)
            uj += int((6 + 4 * cores) * 30 * 1e6)
        self.assertEqual(m.source(), "rapl")
        self.assertAlmostEqual(m.watts_per_core(), 4.0, delta=0.15)

    def test_typical_until_measured_and_root_only_rapl(self):
        root = self.sysfs()
        z = os.path.join(root, "intel-rapl:0")
        os.makedirs(z)
        m = energy.Meter(powercap=root, supply=os.path.join(root, "ps"), stat=os.path.join(root, "stat"))
        self.assertEqual(energy.rapl_zones(root), [])          # no readable counter
        self.assertEqual(m.source(), "typical")
        self.assertEqual(m.watts_per_core(), energy.TYPICAL_W_PER_CORE)

    def test_fit_refuses_flat_or_absurd_data(self):
        self.assertIsNone(energy.fit_slope([(1.0, 10.0, 0)] * 20))                     # no spread
        self.assertIsNone(energy.fit_slope([(i * 0.1, 500.0 * i, 0) for i in range(20)]))  # 5000 W a core
        self.assertIsNone(energy.fit_slope([(0.1 * i, 5.0, 0) for i in range(4)]))     # too few
        self.assertAlmostEqual(energy.fit_slope([(0.2 * i, 5 + 3 * 0.2 * i, 0) for i in range(10)]), 3.0)

    def test_battery_minutes(self):
        self.assertAlmostEqual(energy.battery_minutes(3600 * 10, 10.0), 60.0)   # 10 Wh at 10 W: an hour
        self.assertEqual(energy.battery_minutes(100, None), 0.0)
        self.assertEqual(energy.battery_minutes(-1, 10), 0.0)

    def test_meter_state_survives_and_is_validated(self):
        m = energy.Meter(state={"samples": [[1, 2, 0], ["x"], [1, "a", 0]], "draw": 9e9})
        self.assertEqual(m.samples, [(1, 2, 0)])
        self.assertIsNone(m.draw)
        self.assertEqual(energy.Meter(state=m.to_state()).samples, [(1, 2, 0)])

    def test_daemon_credits_energy_and_battery(self):
        d, clock = stubs.daemon(napd)
        d.power = (True, 50)
        d.meter.draw = 10.0
        app = napd.App(stubs.unit("x"))
        app.away_nap = True
        d._add_saved(3600.0, app)    # an hour of one core saved, on battery
        snap = d.energy_snapshot()
        self.assertEqual(snap["source"], "typical")
        self.assertAlmostEqual(snap["todayWh"], energy.TYPICAL_W_PER_CORE, places=2)
        self.assertAlmostEqual(snap["batteryMinutesToday"], energy.TYPICAL_W_PER_CORE * 60 / 10.0, places=0)
        self.assertTrue(snap["estimate"])
        self.assertEqual(int(d.stats["awaySavedToday"]), 3600)


if __name__ == "__main__":
    unittest.main()
