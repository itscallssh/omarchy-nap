"""Smart nap for terminals and editors, and the 1.5 config migration."""
import json
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import stubs  # noqa: E402
from stubs import proc_row as row  # noqa: E402

stubs.env_dirs("nap-term-")
sys.path.insert(0, os.path.join(HERE, "..", "bin"))
import napd  # noqa: E402
import terminals  # noqa: E402

EMU = 10    # the terminal emulator (owns the window)
SH = 11     # its shell


def tbl(*rows):
    return {r["pid"]: r for r in rows}


def emu():
    return row(EMU, "alacritty", tty=0, tpgid=-1)


def shell(fg=None):
    return row(SH, "zsh", ppid=EMU, pgrp=SH, tpgid=SH if fg is None else fg)


class Holders(unittest.TestCase):
    def hold(self, procs, listeners=()):
        return terminals.holders(procs, {EMU}, listeners)[0]

    def test_a_shell_at_its_prompt_is_idle(self):
        self.assertEqual(self.hold(tbl(emu(), shell())), "")

    def test_foreground_job_holds(self):
        self.assertEqual(self.hold(tbl(emu(), shell(fg=20), row(20, "cargo", ppid=SH, pgrp=20))), "job")
        # An unknown program in the foreground holds too: it may be working.
        self.assertEqual(self.hold(tbl(emu(), shell(fg=21), row(21, "mytool", ppid=SH, pgrp=21))), "job")

    def test_editors_and_key_driven_tuis_in_the_foreground_are_idle(self):
        for comm in ("nvim", "hx", "less", "btop", "lazygit", "yazi"):
            self.assertEqual(self.hold(tbl(emu(), shell(fg=20), row(20, comm, ppid=SH, pgrp=20))), "", comm)

    def test_background_worker_from_a_shell_holds(self):
        # npm run dev & : not in the foreground, still working.
        procs = tbl(emu(), shell(), row(30, "node", ppid=SH, pgrp=30, tpgid=SH, argv=["node", "vite"]))
        self.assertEqual(self.hold(procs), "build")

    def test_language_server_under_an_editor_does_not_hold(self):
        procs = tbl(emu(), shell(fg=20), row(20, "nvim", ppid=SH, pgrp=20),
                    row(40, "node", ppid=20, pgrp=20, argv=["node", "/usr/lib/node_modules/typescript-language-server"]),
                    row(41, "rust-analyzer", ppid=20, pgrp=20))
        self.assertEqual(self.hold(procs), "")

    def test_shell_inside_an_editor_runs_real_jobs(self):
        # nvim :terminal -> zsh -> make
        procs = tbl(emu(), shell(fg=20), row(20, "nvim", ppid=SH, pgrp=20),
                    row(50, "zsh", ppid=20, pgrp=50, tpgid=51), row(51, "make", ppid=50, pgrp=51, tpgid=51))
        self.assertEqual(self.hold(procs), "job")

    def test_agents_hold_anywhere_by_comm_or_script(self):
        self.assertEqual(self.hold(tbl(emu(), shell(fg=60), row(60, "claude", ppid=SH, pgrp=60))), "agent")
        # node /usr/bin/gemini: comm is node.
        self.assertEqual(self.hold(tbl(emu(), shell(fg=61), row(61, "node", ppid=SH, pgrp=61,
                                                                argv=["node", "/usr/bin/gemini"]))), "agent")
        self.assertEqual(self.hold(tbl(emu(), shell(fg=62), row(62, "npx", ppid=SH, pgrp=62,
                                                                argv=["npx", "@anthropic-ai/claude-code"]))), "agent")
        # Under an editor, with no terminal: still an agent.
        self.assertEqual(self.hold(tbl(row(70, "code", tty=0, tpgid=-1), row(71, "codex", ppid=70, tty=0, tpgid=-1))), "agent")
        # Omarchy's own launcher in the Quake console.
        self.assertEqual(self.hold(tbl(emu(), shell(fg=63), row(63, "omarchy-agent", ppid=SH, pgrp=63))), "agent")

    def test_follow_modes(self):
        tail = row(80, "tail", ppid=SH, pgrp=80, argv=["tail", "-f", "/var/log/x"])
        self.assertEqual(self.hold(tbl(emu(), shell(fg=80), tail)), "job")
        quiet = row(81, "less", ppid=SH, pgrp=81, argv=["less", "notes.txt"])
        self.assertEqual(self.hold(tbl(emu(), shell(fg=81), quiet)), "")
        follow = row(82, "less", ppid=SH, pgrp=82, argv=["less", "+F", "--follow", "log"])
        self.assertEqual(self.hold(tbl(emu(), shell(fg=82), follow)), "job")

    def test_listening_socket_holds(self):
        procs = tbl(emu(), shell(), row(90, "hugo", ppid=SH, pgrp=90))
        self.assertEqual(self.hold(procs, listeners={90}), "serving")

    def test_zombies_and_window_owner_are_ignored(self):
        procs = tbl(emu(), shell(fg=95), row(95, "cargo", ppid=SH, pgrp=95, state="Z"))
        self.assertEqual(self.hold(procs), "")

    def test_multiplexers(self):
        server = row(100, "tmux", ppid=1, tty=0, tpgid=-1)
        client = row(101, "tmux", ppid=SH, pgrp=101)
        self.assertEqual(terminals.mux_servers(tbl(server, client)), {"tmux"})
        self.assertEqual(terminals.mux_clients(tbl(server, client)), {"tmux"})

    def test_real_proc_rows(self):
        r = terminals.read_proc(os.getpid())
        self.assertEqual(r["pid"], os.getpid())
        self.assertTrue(r["comm"])
        self.assertIn("python", " ".join(r["argv"]))
        self.assertIsNone(terminals.read_proc(2 ** 22 + 7))
        # A comm with spaces and parentheses parses (the kernel doesn't escape it).
        root = self.tmp_proc("weird (name) x", "S 1 5 5 0 -1 0 0 0 0 0 7 3")
        r = terminals.read_proc(5, root)
        self.assertEqual((r["comm"], r["ppid"], r["cpu"]), ("weird (name) x", 1, 10))

    def tmp_proc(self, comm, rest):
        import tempfile
        root = tempfile.mkdtemp()
        os.makedirs(os.path.join(root, "5"))
        with open(os.path.join(root, "5", "stat"), "w") as fh:
            fh.write("5 (%s) %s\n" % (comm, rest))
        return root


class ActivityTests(unittest.TestCase):
    def test_quiet_window(self):
        a = terminals.Activity()
        self.assertTrue(a.feed(0.0, 0, 0, 2.0))           # first reading counts as busy
        self.assertFalse(a.feed(5.0, 10000, 0, 2.0))      # 0.2% of a core: quiet
        self.assertEqual(a.quiet_for(5.0), 5.0)
        self.assertTrue(a.feed(10.0, 10000 + 500000, 0, 2.0))  # 10%: busy
        self.assertEqual(a.quiet_for(10.0), 0.0)
        self.assertTrue(a.feed(15.0, 510000, 64, 2.0))     # output
        self.assertFalse(a.feed(20.0, 510000, 64, 2.0))
        self.assertEqual(a.quiet_for(80.0), 65.0)


class DaemonTerminals(unittest.TestCase):
    def setUp(self):
        self.cg = stubs.StubCgroups()
        self.h = stubs.StubHypr()
        self.term = stubs.unit("kitty")
        self.cg.add(self.term, [EMU, SH])
        self.h.clients = [self.h.client(EMU, "kitty", 2)]
        self.d, self.clock = stubs.daemon(napd, self.cg, self.h)
        self.tables = tbl(emu(), shell())
        p = mock.patch.object(terminals, "table", lambda pids, proc="/proc": {x: dict(self.tables[x]) for x in pids if x in self.tables})
        p.start()
        self.addCleanup(p.stop)
        self.d.refresh_windows()

    def step(self, dt):
        self.clock.advance(dt)
        self.d.refresh_windows()
        self.d.evaluate()

    def app(self):
        return self.d.apps[self.term]

    def test_idle_terminal_naps_after_its_wait_and_quiet_time(self):
        for _ in range(70):
            self.step(5)
        self.assertTrue(self.app().napping, self.app().reason)

    def test_cpu_keeps_it_awake(self):
        for _ in range(70):
            self.cg.units[self.term]["cpu"] += 500000   # 10% of a core every 5 s
            self.step(5)
        self.assertFalse(self.app().napping)
        self.assertEqual(self.app().reason, "busy")

    def test_an_agent_in_the_hidden_quake_console_keeps_working(self):
        self.h.clients = [self.h.client(EMU, "org.omarchy.agent", special="qconsole")]
        self.cg.units[self.term]["pids"].append(60)
        self.tables[60] = row(60, "claude", ppid=SH, pgrp=60)
        self.tables[SH] = shell(fg=60)
        for _ in range(100):
            self.step(5)
        self.assertFalse(self.app().napping)
        self.assertEqual(self.app().reason, "agent")
        snap = self.d.snapshot()["apps"][0]
        self.assertEqual(snap["holder"], "claude")
        self.assertEqual(snap["workspaceLabels"], ["Console"])
        self.assertTrue(snap["terminal"])

    def test_smart_terminals_off_keeps_them_awake(self):
        self.d.cfg["smartTerminals"] = False
        for _ in range(70):
            self.step(5)
        self.assertFalse(self.app().napping)
        self.assertEqual(self.app().reason, "terminal")

    def test_shared_multiplexer_server_holds(self):
        other = stubs.unit("ghostty")
        self.cg.add(other, [200, 201])
        self.h.clients.append(self.h.client(200, "com.mitchellh.ghostty", 1))
        self.cg.units[self.term]["pids"].append(100)
        self.tables[100] = row(100, "tmux", ppid=1, tty=0, tpgid=-1)
        self.tables[200] = row(200, "ghostty", tty=0, tpgid=-1)
        self.tables[201] = row(201, "tmux", ppid=200, pgrp=201)
        self.d.gather_signals = napd.Napd.gather_signals.__get__(self.d)
        with mock.patch.object(napd, "tcp_tables", lambda: ({}, set())):
            for _ in range(70):
                self.step(5)
        self.assertFalse(self.app().napping)
        self.assertEqual(self.app().reason, "shared")


class Migration(unittest.TestCase):
    def test_untouched_old_default_moves_to_the_smart_rule(self):
        cfg, changed = napd.migrate_config({"neverNap": list(napd.LEGACY_NEVER_NAP), "napAfterMinutes": 7})
        self.assertTrue(changed)
        self.assertEqual(cfg["neverNap"], ["steam", "com.obsproject.Studio", "obs", "org.kde.kdenlive",
                                           "blender", "virt-manager", "VirtualBox*"])
        self.assertEqual(cfg["napAfterMinutes"], 7)
        self.assertEqual(cfg["configVersion"], napd.CONFIG_VERSION)

    def test_additions_are_kept(self):
        cfg, _ = napd.migrate_config({"neverNap": list(napd.LEGACY_NEVER_NAP) + ["v2rayN", "Kitty-Extra"]})
        self.assertIn("v2rayN", cfg["neverNap"])
        self.assertIn("Kitty-Extra", cfg["neverNap"])
        self.assertNotIn("Alacritty", cfg["neverNap"])

    def test_a_list_the_user_cut_down_is_theirs(self):
        mine = [x for x in napd.LEGACY_NEVER_NAP if x != "steam"]
        cfg, changed = napd.migrate_config({"neverNap": list(mine)})
        self.assertTrue(changed)                   # only the version moves
        self.assertEqual(cfg["neverNap"], mine)

    def test_runs_once(self):
        cfg, _ = napd.migrate_config({"neverNap": list(napd.LEGACY_NEVER_NAP)})
        cfg["neverNap"] = cfg["neverNap"] + ["Alacritty"]   # the user puts one back
        again, changed = napd.migrate_config(cfg)
        self.assertFalse(changed)
        self.assertIn("Alacritty", again["neverNap"])

    def test_garbage(self):
        for raw in (None, [], "x", {"neverNap": "Alacritty"}, {"neverNap": [1, None]}, {"configVersion": "zz"}):
            out, _ = napd.migrate_config(raw)
            napd.sanitize_config(out)   # never raises

    def test_load_config_migrates_on_disk_with_a_backup(self):
        os.makedirs(napd.CONFIG_DIR, exist_ok=True)
        for f in (napd.CONFIG_PATH, napd.CONFIG_PATH + ".pre-1.5"):
            if os.path.exists(f):
                os.unlink(f)
        with open(napd.CONFIG_PATH, "w") as fh:
            json.dump({"neverNap": list(napd.LEGACY_NEVER_NAP), "napAfterMinutes": 9}, fh)
        cfg = napd.load_config()
        self.assertNotIn("kitty", cfg["neverNap"])
        self.assertEqual(cfg["napAfterMinutes"], 9)
        with open(napd.CONFIG_PATH) as fh:
            self.assertEqual(json.load(fh)["configVersion"], napd.CONFIG_VERSION)
        with open(napd.CONFIG_PATH + ".pre-1.5") as fh:
            self.assertIn("kitty", json.load(fh)["neverNap"])
        os.unlink(napd.CONFIG_PATH)

    def test_new_defaults_cover_omarchys_terminal_classes(self):
        # default/hypr/apps/terminals.lua tags these as terminals.
        for klass in ("Alacritty", "kitty", "com.mitchellh.ghostty", "foot", "org.codeberg.dnkl.foot",
                      "wezterm", "org.omarchy.btop", "org.omarchy.terminal", "TUI.float"):
            self.assertTrue(napd.class_matches(klass, napd.DEFAULT_CONFIG["terminals"]), klass)
            self.assertFalse(napd.class_matches(klass, napd.DEFAULT_CONFIG["neverNap"]), klass)


if __name__ == "__main__":
    unittest.main()
