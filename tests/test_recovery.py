"""The recovery record is written before a freeze, kept until a thaw is
confirmed, and bound to the exact cgroup instance (its inode), so a unit
recreated at the same path never inherits an old freeze or thaw."""
import errno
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

        def spy(cg, frozen, ident):
            seen.append((frozen, napd.read_record()))
            return real(cg, frozen, ident)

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
        with mock.patch.object(napd.Cgroups, "_write_at", side_effect=OSError("busy")):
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
        with mock.patch.object(napd.Cgroups, "_write_at", side_effect=OSError("busy")):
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

    def test_records_without_an_inode_are_not_bound_entries(self):
        os.makedirs(os.path.dirname(self.rec), exist_ok=True)
        with open(self.rec, "w") as fh:
            fh.write(UNIT + "\n/etc/passwd\t1\n" + UNIT + "/../../x\t5\n/etc\n")
        legacy = {}
        self.assertEqual(napd.read_record(legacy=legacy), {})
        self.assertEqual(list(legacy), [UNIT])

    def test_write_goes_to_the_verified_instance_even_if_recreated_mid_call(self):
        """The unit is recreated after the identity check but before the
        write: the write must land on the old instance, never the new one."""
        d, app = self.daemon()
        old_dir = self.path() + ".old"
        real = napd.Cgroups._write_at

        def racing(dfd, name, value):
            if not os.path.exists(old_dir):
                self.recreate_unit()
            return real(dfd, name, value)

        with mock.patch.object(napd, "comm_of", return_value="spin"), \
                mock.patch.object(napd.Cgroups, "_write_at", side_effect=racing):
            d.freeze(app)
        self.assertEqual(self.freeze_file(), "0")
        with open(os.path.join(old_dir, "cgroup.freeze")) as fh:
            self.assertEqual(fh.read().strip(), "1")

    def test_breathing_never_touches_a_recreated_unit(self):
        d, app = self.daemon()
        with mock.patch.object(napd, "comm_of", return_value="spin"):
            self.assertTrue(d.freeze(app))
        self.recreate_unit()
        self.assertFalse(self.cg.set_frozen(UNIT, False, app.ident))
        self.assertFalse(self.cg.set_frozen(UNIT, True, app.ident))
        self.assertEqual(self.freeze_file(), "0")


class Legacy(Base):
    """Path-only lines written by 1.4.0 and earlier."""

    def legacy_record(self, age=0):
        os.makedirs(os.path.dirname(self.rec), exist_ok=True)
        with open(self.rec, "w") as fh:
            fh.write(UNIT + "\n")
        if age:
            t = os.stat(self.path()).st_ctime + age
            os.utime(self.rec, (t, t))

    def frozen_now(self):
        with open(os.path.join(self.path(), "cgroup.freeze"), "w") as fh:
            fh.write("1")

    def test_a_frozen_cgroup_older_than_the_record_is_thawed(self):
        self.frozen_now()
        self.legacy_record(age=5)
        self.assertEqual(napd.thaw_record(self.cg), {})
        self.assertEqual(self.freeze_file(), "0")
        self.assertFalse(os.path.exists(self.rec))

    def test_a_newer_ctime_is_kept_and_surfaced_not_dropped(self):
        """A newer ctime may only mean chmod/chown: it proves nothing either
        way, so the line stays, the app stays as it is, and it's reported."""
        self.frozen_now()
        self.legacy_record(age=-5)
        _left, report = napd.recover_record(self.cg)
        self.assertEqual(self.freeze_file(), "1")
        self.assertEqual(report["items"], [{"path": UNIT, "kind": "unverified"}])
        legacy = {}
        napd.read_record(legacy=legacy)
        self.assertIn(UNIT, legacy)
        # Only the user's explicit nap recover --legacy thaws it.
        _left, report = napd.recover_record(self.cg, force_legacy=True)
        self.assertEqual(self.freeze_file(), "0")
        self.assertEqual(report["items"], [])
        self.assertFalse(os.path.exists(self.rec))

    def test_an_unknown_age_is_unverified(self):
        self.frozen_now()
        os.makedirs(os.path.dirname(self.rec), exist_ok=True)
        with open(self.rec, "w") as fh:
            fh.write(UNIT + "\tlegacy@garbage\n")
        _left, report = napd.recover_record(self.cg)
        self.assertEqual(report["items"], [{"path": UNIT, "kind": "unverified"}])
        self.assertEqual(self.freeze_file(), "1")
        self.assertTrue(os.path.exists(self.rec))

    def test_an_unfrozen_or_missing_cgroup_needs_nothing(self):
        self.legacy_record(age=5)
        self.assertEqual(napd.thaw_record(self.cg), {})
        self.assertEqual(self.freeze_file(), "0")
        shutil.rmtree(self.path())
        self.legacy_record()
        self.assertEqual(napd.thaw_record(self.cg), {})
        self.assertFalse(os.path.exists(self.rec))

    def test_a_legacy_line_that_will_not_thaw_is_kept_with_its_age(self):
        self.frozen_now()
        self.legacy_record(age=5)
        since = os.stat(self.rec).st_mtime
        with mock.patch.object(napd.Cgroups, "_write_at", side_effect=OSError("busy")):
            napd.thaw_record(self.cg)
        legacy = {}
        napd.read_record(legacy=legacy)
        self.assertAlmostEqual(legacy[UNIT], since, places=3)
        self.assertEqual(napd.thaw_record(self.cg), {})
        self.assertEqual(self.freeze_file(), "0")
        self.assertFalse(os.path.exists(self.rec))

    def test_the_daemon_keeps_legacy_lines_when_it_rewrites_the_record(self):
        self.frozen_now()
        self.legacy_record(age=5)
        with mock.patch.object(napd.Cgroups, "_write_at", side_effect=OSError("busy")):
            napd.thaw_record(self.cg)
        other = UNIT.replace("ab12cd", "ef34gh")
        napd.write_record({other: 7})
        legacy = {}
        self.assertEqual(napd.read_record(legacy=legacy), {other: 7})
        self.assertIn(UNIT, legacy)
        napd.write_record({})
        self.assertTrue(os.path.exists(self.rec))
        self.assertEqual(napd.thaw_record(self.cg), {})
        self.assertEqual(self.freeze_file(), "0")
        self.assertFalse(os.path.exists(self.rec))

    def test_the_running_daemon_retries_legacy_lines(self):
        self.frozen_now()
        self.legacy_record(age=5)
        d, _app = self.daemon()
        d.apps = {}
        with mock.patch.object(napd.Cgroups, "_write_at", side_effect=OSError("busy")):
            d.recover()
        self.assertEqual(d.recovery["items"], [{"path": UNIT, "kind": "legacy"}])
        d.retry_thaws()
        self.assertEqual(d.recovery["items"], [])
        self.assertEqual(self.freeze_file(), "0")
        self.assertFalse(os.path.exists(self.rec))



class Transient(Base):
    """A failure that proves nothing never removes a record line."""

    def frozen_record(self):
        with open(os.path.join(self.path(), "cgroup.freeze"), "w") as fh:
            fh.write("1")
        ident = self.cg.ident(UNIT)
        napd.write_record({UNIT: ident})
        return ident

    def assert_kept(self, ident, report):
        self.assertEqual(napd.read_record(), {UNIT: ident})
        self.assertEqual(report["items"], [{"path": UNIT, "kind": "pending"}])

    def test_open_failure_keeps_the_record(self):
        ident = self.frozen_record()
        real = os.open

        def flaky(path, flags, *a, **k):
            if flags & os.O_DIRECTORY:
                raise OSError(errno.EMFILE, "Too many open files")
            return real(path, flags, *a, **k)

        with mock.patch.object(napd.os, "open", side_effect=flaky):
            left, report = napd.recover_record(self.cg)
        self.assertEqual(left, {UNIT: ident})
        self.assert_kept(ident, report)
        self.assertEqual(self.freeze_file(), "1")

    def test_identity_check_failure_keeps_the_record(self):
        ident = self.frozen_record()
        with mock.patch.object(napd.os, "fstat", side_effect=OSError(errno.EIO, "I/O error")):
            _left, report = napd.recover_record(self.cg)
        self.assert_kept(ident, report)

    def test_unconfirmed_read_back_keeps_the_record(self):
        ident = self.frozen_record()
        with mock.patch.object(napd.Cgroups, "_read_at", side_effect=OSError(errno.EIO, "I/O error")):
            _left, report = napd.recover_record(self.cg)
        self.assert_kept(ident, report)

    def test_missing_ident_is_never_proof(self):
        self.assertEqual(self.cg.thaw_bound(UNIT, None), napd.Cgroups.PENDING)

    def test_gone_only_on_proof(self):
        ident = self.frozen_record()
        shutil.rmtree(self.path())
        left, report = napd.recover_record(self.cg)
        self.assertEqual((left, report["items"]), ({}, []))
        self.assertFalse(os.path.exists(self.rec))
        del ident

    def test_an_unreadable_record_is_left_untouched(self):
        self.frozen_record()
        with open(self.rec) as fh:
            before = fh.read()
        with mock.patch.object(napd.Record, "load", side_effect=napd.RecordError("EIO")):
            left, report = napd.recover_record(self.cg)
            self.assertFalse(napd.write_record({}))
        self.assertEqual(left, {})
        self.assertIn("error", report)
        with open(self.rec) as fh:
            self.assertEqual(fh.read(), before)
        self.assertEqual(self.freeze_file(), "1")

    def test_unknown_lines_are_kept_and_surfaced(self):
        os.makedirs(os.path.dirname(self.rec), exist_ok=True)
        with open(self.rec, "w") as fh:
            fh.write("/etc/passwd\t1\nsomething odd\n")
        _left, report = napd.recover_record(self.cg)
        self.assertEqual([i["kind"] for i in report["items"]], ["unreadable", "unreadable"])
        napd.write_record({})
        with open(self.rec) as fh:
            self.assertEqual(fh.read(), "/etc/passwd\t1\nsomething odd\n")

    def test_a_runtime_thaw_failure_is_surfaced(self):
        d, app = self.daemon()
        d.recovery = {"items": []}
        with mock.patch.object(napd, "comm_of", return_value="spin"):
            self.assertTrue(d.freeze(app))
        with mock.patch.object(napd.Cgroups, "_write_at", side_effect=OSError("busy")):
            d.thaw(app, "test")
            d.retry_thaws()
        self.assertEqual(d.recovery["items"], [{"path": UNIT, "kind": "pending"}])
        d.retry_thaws()
        self.assertEqual(d.recovery["items"], [])
        self.assertEqual(self.freeze_file(), "0")


if __name__ == "__main__":
    unittest.main()
