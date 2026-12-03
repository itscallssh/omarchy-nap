"""The recovery record is written before a freeze, kept until a thaw is
confirmed, and bound to the exact cgroup instance (its inode), so a unit
recreated at the same path never inherits an old freeze or thaw."""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

_TMP = tempfile.mkdtemp(prefix="nap-rec-")
for _k in ("XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "XDG_STATE_HOME"):
    os.environ.setdefault(_k, os.path.join(_TMP, _k.lower()))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bin"))
import napd  # noqa: E402

UNIT = "/user.slice/user-1000.slice/user@1000.service/app.slice/app-Hyprland-spin-ab12cd.scope"


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="cgroot-")
        self.rec = os.path.join(self.root, "run", "frozen")
        p = mock.patch.object(napd, "FROZEN_RECORD", self.rec)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.root, True)
        self.cg = napd.Cgroups(root=os.path.join(self.root, "cg"))
        self.make_unit()

    def path(self):
        return os.path.join(self.cg.root, UNIT.lstrip("/"))

    def make_unit(self):
        os.makedirs(self.path())
        with open(os.path.join(self.path(), "cgroup.freeze"), "w") as fh:
            fh.write("0")
        with open(os.path.join(self.path(), "cgroup.procs"), "w") as fh:
            fh.write("4242\n")

    def recreate_unit(self):
        # Keep the old directory alive elsewhere so the new one gets a new inode,
        # as cgroupfs always gives a new cgroup.
        os.rename(self.path(), self.path() + ".old")
        self.make_unit()

    def freeze_file(self):
        with open(os.path.join(self.path(), "cgroup.freeze")) as fh:
            return fh.read().strip()

    def daemon(self):
        d = napd.Napd.__new__(napd.Napd)
        d.cg = self.cg
        d.cfg = napd.sanitize_config({})
        d.clock = lambda: 100.0
        d.stats = {"todayNaps": 0}
        d.habits = mock.Mock()
        d.my_pid = os.getpid()
        d.frozen_by_us = {}
        d.apps = {}
        d.lock = __import__("threading").RLock()
        app = napd.App(UNIT, self.cg.ident(UNIT))
        app.classes = ["Spin"]
        d.apps[UNIT] = app
        return d, app


class WriteAhead(Base):
    def test_record_names_the_cgroup_before_it_is_frozen(self):
        d, app = self.daemon()
        seen = []
        real = self.cg.set_frozen

        def spy(cg, frozen):
            seen.append((frozen, napd.read_record()))
            return real(cg, frozen)

        with mock.patch.object(self.cg, "set_frozen", side_effect=spy), \
                mock.patch.object(napd, "comm_of", return_value="spin"):
            self.assertTrue(d.freeze(app))
        self.assertEqual(seen[0], (True, {UNIT: app.ident}))
        self.assertEqual(self.freeze_file(), "1")

    def test_no_freeze_when_the_record_cannot_be_written(self):
        d, app = self.daemon()
        with mock.patch.object(napd, "write_record", return_value=False), \
                mock.patch.object(napd, "comm_of", return_value="spin"):
            self.assertFalse(d.freeze(app))
        self.assertEqual(self.freeze_file(), "0")
        self.assertFalse(app.napping)
        self.assertEqual(d.frozen_by_us, {})

    def test_a_failed_thaw_stays_recorded_and_is_retried(self):
        d, app = self.daemon()
        with mock.patch.object(napd, "comm_of", return_value="spin"):
            self.assertTrue(d.freeze(app))
        with mock.patch.object(self.cg, "set_frozen", return_value=False):
            d.thaw(app, "test")
        self.assertEqual(self.freeze_file(), "1")
        self.assertEqual(napd.read_record(), {UNIT: app.ident})
        self.assertIn(UNIT, d.frozen_by_us)
        d.retry_thaws()
        self.assertEqual(self.freeze_file(), "0")
        self.assertFalse(os.path.exists(self.rec))
        self.assertEqual(d.frozen_by_us, {})

    def test_recovery_keeps_what_would_not_thaw(self):
        with open(os.path.join(self.path(), "cgroup.freeze"), "w") as fh:
            fh.write("1")
        napd.write_record({UNIT: self.cg.ident(UNIT)})
        with mock.patch.object(self.cg, "set_frozen", return_value=False):
            left = napd.thaw_record(self.cg)
        self.assertEqual(left, {UNIT: self.cg.ident(UNIT)})
        self.assertEqual(napd.read_record(), left)
        self.assertEqual(napd.thaw_record(self.cg), {})
        self.assertEqual(self.freeze_file(), "0")
        self.assertFalse(os.path.exists(self.rec))


class Identity(Base):
    def test_recovery_never_touches_a_recreated_unit(self):
        napd.write_record({UNIT: self.cg.ident(UNIT)})
        self.recreate_unit()
        # Something else froze the new instance; it is not ours to thaw.
        with open(os.path.join(self.path(), "cgroup.freeze"), "w") as fh:
            fh.write("1")
        self.assertEqual(napd.thaw_record(self.cg), {})
        self.assertEqual(self.freeze_file(), "1")
        self.assertFalse(os.path.exists(self.rec))

    def test_no_freeze_for_an_app_bound_to_an_old_instance(self):
        d, app = self.daemon()
        self.recreate_unit()
        with mock.patch.object(napd, "comm_of", return_value="spin"):
            self.assertFalse(d.freeze(app))
        self.assertEqual(self.freeze_file(), "0")
        self.assertEqual(d.frozen_by_us, {})

    def test_thaw_after_recreation_leaves_the_new_unit_alone(self):
        d, app = self.daemon()
        with mock.patch.object(napd, "comm_of", return_value="spin"):
            self.assertTrue(d.freeze(app))
        self.recreate_unit()
        with open(os.path.join(self.path(), "cgroup.freeze"), "w") as fh:
            fh.write("1")
        d.thaw(app, "test")
        self.assertEqual(self.freeze_file(), "1")
        self.assertEqual(d.frozen_by_us, {})
        self.assertFalse(os.path.exists(self.rec))

    def test_records_without_an_inode_are_ignored(self):
        os.makedirs(os.path.dirname(self.rec), exist_ok=True)
        with open(self.rec, "w") as fh:
            fh.write(UNIT + "\n/etc/passwd\t1\n" + UNIT + "/../../x\t5\n")
        self.assertEqual(napd.read_record(), {})


if __name__ == "__main__":
    unittest.main()
