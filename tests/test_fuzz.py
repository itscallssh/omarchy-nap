"""Property and fuzz tests, seeded so any failure replays exactly.

  * config: any JSON at all sanitizes to a bounded config, idempotently.
  * Hyprland: malformed clients, monitors and layers never crash napd.
  * the state machine: random walks through locks, screensavers, display
    off, idle, workspace switches, audio, terminal jobs and messenger
    breaths, checking the safety invariants after every step.
  * the process table and the Wayland wire never crash or hang.
"""
import json
import os
import random
import struct
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import stubs  # noqa: E402

stubs.env_dirs("nap-fuzz-")
sys.path.insert(0, os.path.join(HERE, "..", "bin"))
import away  # noqa: E402
import napd  # noqa: E402
import terminals  # noqa: E402

SEEDS = int(os.environ.get("NAP_FUZZ_SEEDS", "40"))
ATOMS = [None, True, False, 0, -1, 1, 3.5, 1e308, float("nan"), "", "x", "on", "pressure", "always",
         "special:qconsole", "LOCK", "Alacritty", "*", "\u0000\u001b[2J", "9" * 400, [], {}]
KEYS = list(napd.DEFAULT_CONFIG) + ["keepAwake", "bogus", "neverNap", "terminals", "messengers"]


def rand_json(rng, depth=0):
    r = rng.random()
    if depth > 3 or r < 0.5:
        return rng.choice(ATOMS)
    if r < 0.75:
        return [rand_json(rng, depth + 1) for _ in range(rng.randint(0, 5))]
    return {rng.choice(KEYS + ["a", "id", "name"]): rand_json(rng, depth + 1) for _ in range(rng.randint(0, 6))}


class ConfigFuzz(unittest.TestCase):
    def test_any_json_is_tamed(self):
        for seed in range(SEEDS * 25):
            rng = random.Random(seed)
            raw = {k: rand_json(rng) for k in rng.sample(KEYS, rng.randint(0, len(KEYS)))}
            raw2, _ = napd.migrate_config(raw)
            cfg = napd.sanitize_config(raw2)
            self.assertIsInstance(cfg["enabled"], bool, seed)
            self.assertTrue(1 <= cfg["napAfterMinutes"] <= 240, seed)
            self.assertTrue(10 <= cfg["awayAfterSeconds"] <= 3600, seed)
            self.assertTrue(30 <= cfg["awayIdleSeconds"] <= 3600, seed)
            self.assertTrue(0.5 <= cfg["messengerBreatheEvery"] <= 3.0, seed)
            self.assertIn(cfg["reclaim"], ("off", "pressure", "always"), seed)
            for key in ("neverNap", "terminals", "messengers"):
                self.assertTrue(all(isinstance(x, str) and len(x) <= 200 for x in cfg[key]), (seed, key))
            self.assertEqual(set(cfg["keepAwake"]), set(napd.DEFAULT_CONFIG["keepAwake"]))
            self.assertEqual(napd.sanitize_config(cfg), cfg, seed)       # idempotent
            json.dumps(cfg, allow_nan=False)                               # writable, no NaN


def rand_ws(rng):
    return rng.choice([
        {"id": rng.randint(-99, 10), "name": str(rng.randint(1, 9))},
        {"type": "special", "name": "special:" + rng.choice(["qconsole", "scratchpad", ""]), "address": "special:qconsole"},
        {"id": -98, "name": "special:qconsole"}, {"id": 0, "name": ""}, {}, None, "3", [], {"id": "x"},
        {"id": [1], "name": {"a": 1}}, {"id": True, "name": False}, {"id": 2.5, "address": [None]},
    ])


class HyprlandFuzz(unittest.TestCase):
    def test_malformed_ipc_never_crashes(self):
        for seed in range(SEEDS * 5):
            rng = random.Random(seed)
            cg = stubs.StubCgroups()
            h = stubs.StubHypr()
            units = []
            for i in range(4):
                u = stubs.unit("f%d" % i)
                cg.add(u, [900 + i])
                units.append(u)
            d, clock = stubs.daemon(napd, cg, h)
            for _ in range(15):
                h.clients = [rng.choice([
                    {"pid": rng.choice([900, 901, 902, 903, -1, 0, 1, "x", None]), "class": rng.choice(ATOMS + ["Folio", "kitty"]),
                     "workspace": rand_ws(rng), "mapped": rng.choice([True, False, None]),
                     "pinned": rng.choice([True, False, "yes"]), "address": rng.choice(["0x1", None, 5, "x" * 99])},
                    rand_json(rng)]) for _ in range(rng.randint(0, 6))]
                h.monitors = rng.choice([
                    [{"activeWorkspace": rand_ws(rng), "specialWorkspace": rand_ws(rng),
                      "dpmsStatus": rng.choice([True, False, None, "on"]),
                      "solitaryBlockedBy": rng.choice([["LOCK"], [], None, "LOCK", [None]]),
                      "disabled": rng.choice([False, True, None])} for _ in range(rng.randint(0, 3))],
                    rand_json(rng), None, {}, [None, 3]])
                h.layers = rand_json(rng)
                h.active = rand_json(rng)
                clock.advance(rng.choice([0.1, 5, 400]))
                try:
                    d.refresh_windows()
                    d.evaluate()
                    d.doze_tick()
                    json.dumps(d.snapshot())
                except Exception as exc:  # noqa: BLE001
                    self.fail("seed %d: %r" % (seed, exc))
            d.thaw_all()
            self.assertFalse(any(cg.frozen(u) for u in units), seed)


class Walk(unittest.TestCase):
    """Random walks through everything a session does."""

    APPS = [("folio", "Folio"), ("chat", "org.telegram.desktop"), ("term", "kitty"),
            ("pass", "1Password"), ("player", "Player"), ("web", "chrome-web.whatsapp.com__-Default")]

    def check(self, d, cg, h, signals, seed, step, evaluated):
        where = "seed %d step %d" % (seed, step)
        covered = d.cfg["away"] and d.away.covered
        vis = napd.visible_workspaces(h.monitors)
        on_screen = {stubs.unit(n) for n, _ in self.APPS
                     for c in h.clients if c["pid"] == self.pid[n] and napd.window_visible(c, vis)}
        for name, klass in self.APPS:
            u = stubs.unit(name)
            frozen = cg.frozen(u)
            app = d.apps.get(u)
            if frozen:
                # Write-ahead: whatever is frozen is in the recovery record.
                self.assertIn(u, d.frozen_by_us, where)
                self.assertTrue(app is not None and app.napping, where)
                self.assertNotIn(klass, ("1Password",), where)
                if not covered:
                    self.assertNotIn(u, on_screen, "%s: %s frozen on screen" % (where, name))
                # Holds once an evaluation has seen the stream (napd runs one
                # at most 5 s apart, and at once on a new stream).
                if evaluated and self.pid[name] in signals.get("audio", set()):
                    self.fail("%s: %s frozen while playing audio" % (where, name))
            if app is not None and app.tier == "doze" and app.napping:
                self.assertTrue(napd.class_matches(klass, d.cfg["messengers"]), where)

    def test_random_sessions_keep_every_invariant(self):
        for seed in range(SEEDS):
            rng = random.Random(1000 + seed)
            cg = stubs.StubCgroups()
            h = stubs.StubHypr()
            self.pid = {}
            for i, (name, klass) in enumerate(self.APPS):
                self.pid[name] = 1000 + i
                cg.add(stubs.unit(name), [1000 + i])
            h.clients = [h.client(self.pid[n], k, ws=(i % 3) + 1) for i, (n, k) in enumerate(self.APPS)]
            d, clock = stubs.daemon(napd, cg, h, cfg={"napAfterMinutes": 1, "reclaim": "always",
                                                      "reclaimAfterMinutes": 5})
            d.anr_enabled, d.anr_threshold = True, 3
            signals = {}
            d.gather_signals = lambda c: signals
            tables = {self.pid["term"]: stubs.proc_row(self.pid["term"], "kitty", tty=0, tpgid=-1)}
            idle = type("W", (), {"idle": False, "status": "ok"})()
            d.idle_watcher = idle
            with mock.patch.object(terminals, "table", lambda pids, proc="/proc": {p: dict(tables[p]) for p in pids if p in tables}):
                for step in range(250):
                    ev = rng.random()
                    if ev < 0.10:
                        h.lock(rng.random() < 0.5)
                    elif ev < 0.15:
                        h.dpms(rng.random() < 0.6)
                    elif ev < 0.20:
                        h.screensaver(rng.random() < 0.4)
                    elif ev < 0.28:
                        idle.idle = rng.random() < 0.5
                        d.on_idle(idle.idle)
                    elif ev < 0.45:
                        ws = rng.randint(1, 4)
                        h.monitors[0]["activeWorkspace"] = {"id": ws, "name": str(ws)}
                    elif ev < 0.50:
                        h.monitors[0]["specialWorkspace"] = rng.choice([{"id": 0, "name": ""},
                                                                        {"type": "special", "name": "special:qconsole"}])
                        c = rng.choice(h.clients)
                        c["workspace"] = rng.choice([{"id": rng.randint(1, 3), "name": "1"},
                                                     {"type": "special", "name": "special:qconsole"}])
                    elif ev < 0.56:
                        signals["audio"] = {rng.choice(list(self.pid.values()))} if rng.random() < 0.5 else set()
                    elif ev < 0.60:
                        t = self.pid["term"]
                        tables[t + 50] = stubs.proc_row(t + 50, rng.choice(["cargo", "zsh", "claude", "nvim"]), ppid=t)
                        cg.units[stubs.unit("term")]["pids"] = [t, t + 50]
                    elif ev < 0.63:
                        name = rng.choice([n for n, _ in self.APPS])
                        d.handle({"cmd": rng.choice(["wake", "nap", "go"]), "arg": name})
                    elif ev < 0.65:
                        # A unit is recreated under the same path.
                        cg.recreate(stubs.unit(rng.choice([n for n, _ in self.APPS])))
                    elif ev < 0.67:
                        d.cfg["away"] = rng.random() < 0.8
                        d.cfg["messengerTier"] = rng.random() < 0.8
                    for c in cg.units.values():
                        c["cpu"] += rng.choice([0, 0, 1000, 400000])
                    clock.advance(rng.choice([0.05, 0.2, 1.0, 5.0, 30.0, 120.0]))
                    d.refresh_windows()
                    evaluated = rng.random() < 0.5
                    if evaluated:
                        d.account_cpu()
                        d.evaluate()
                    d.doze_tick()
                    d.retry_thaws()
                    if rng.random() < 0.1:
                        d.reclaim()
                    self.check(d, cg, h, signals, seed, step, evaluated)
                d.thaw_all("stop")
                frozen = [u for u in cg.units if cg.frozen(u)]
                self.assertEqual(frozen, [], seed)
                # Every write went to the instance it was meant for.
                for op, cgp, ident, ok in [e for e in cg.log if e[0] in ("freeze", "thaw")]:
                    if ok:
                        self.assertIsNotNone(ident)


class ProcFuzz(unittest.TestCase):
    COMMS = sorted(terminals.SHELLS | terminals.EDITORS | terminals.IDLE_TUIS | terminals.AGENTS
                   | terminals.WORKERS) + ["", "weird", "x" * 40]

    def test_random_tables_never_crash_or_loop(self):
        for seed in range(SEEDS * 10):
            rng = random.Random(seed)
            pids = rng.sample(range(2, 60), rng.randint(0, 25))
            procs = {}
            for p in pids:
                procs[p] = {"pid": p, "comm": rng.choice(self.COMMS), "state": rng.choice("SRZXD"),
                            "ppid": rng.choice(pids + [0, 1, 999]), "pgrp": rng.choice(pids + [0]),
                            "session": 1, "tty": rng.choice([0, 34816, -5]), "tpgid": rng.choice(pids + [-1, 0]),
                            "cpu": 0, "argv": [rng.choice(self.COMMS) for _ in range(rng.randint(0, 4))],
                            "wchar": rng.randint(0, 10)}
            reason, pid = terminals.holders(procs, set(rng.sample(pids, min(2, len(pids)))), set(rng.sample(pids, min(1, len(pids)))))
            self.assertIn(reason, ("", "agent", "job", "build", "serving"))
            self.assertTrue(pid is None or pid in procs)
            terminals.mux_servers(procs)
            terminals.mux_clients(procs)


class WireFuzz(unittest.TestCase):
    def test_random_bytes(self):
        for seed in range(SEEDS * 25):
            rng = random.Random(seed)
            data = bytes(rng.getrandbits(8) for _ in range(rng.randint(0, 64)))
            if rng.random() < 0.5 and len(data) >= 8:
                size = rng.randint(8, 40)
                data = struct.pack("=II", 3, (size << 16) | 1) + data[8:]
            try:
                msgs, rest = away.parse_messages(data)
            except ValueError:
                continue
            self.assertLessEqual(len(rest), len(data))
            for _obj, _op, payload in msgs:
                try:
                    away.read_string(payload, 0)
                except (ValueError, struct.error):
                    pass


if __name__ == "__main__":
    unittest.main()
