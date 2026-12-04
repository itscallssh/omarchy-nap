"""Special workspaces (the Quake console, the scratchpad) on old and new
Hyprland: visibility, numbering, names, selectors and `nap go`."""
import importlib.machinery
import importlib.util
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import stubs  # noqa: E402

stubs.env_dirs("nap-special-")
sys.path.insert(0, os.path.join(HERE, "..", "bin"))
import napd  # noqa: E402


def load_cli():
    path = os.path.join(HERE, "..", "bin", "nap")
    loader = importlib.machinery.SourceFileLoader("nap_cli_special", path)
    spec = importlib.util.spec_from_loader("nap_cli_special", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class Formats(unittest.TestCase):
    def test_old_hyprland_negative_id_with_name(self):
        # Before 0.57: special:qconsole has id -98 and its name.
        mons = [{"activeWorkspace": {"id": 1, "name": "1"},
                 "specialWorkspace": {"id": -98, "name": "special:qconsole"}}]
        shown = napd.visible_workspaces(mons)
        win = {"workspace": {"id": -98, "name": "special:qconsole"}}
        self.assertTrue(napd.window_visible(win, shown))
        self.assertEqual(napd.special_name(win["workspace"]), "qconsole")

    def test_hidden_special_on_old_hyprland_is_id_0_and_empty_name(self):
        mons = [{"activeWorkspace": {"id": 1, "name": "1"}, "specialWorkspace": {"id": 0, "name": ""}}]
        shown = napd.visible_workspaces(mons)
        self.assertEqual(shown, {1, "1"})
        self.assertFalse(napd.window_visible({"workspace": {"id": -98, "name": "special:qconsole"}}, shown))
        self.assertFalse(napd.window_visible({"workspace": {"id": 0, "name": ""}}, shown))

    def test_new_hyprland_name_only(self):
        ws = {"type": "special", "name": "special:scratchpad", "address": "special:scratchpad"}
        self.assertEqual(napd.special_name(ws), "scratchpad")
        self.assertEqual(napd.special_name({"id": 4, "name": "4"}), "")
        self.assertEqual(napd.special_name({"type": "special"}), "special")
        self.assertEqual(napd.special_name("junk"), "")

    def test_labels(self):
        self.assertEqual(napd.workspace_label("special:qconsole"), "Console")
        self.assertEqual(napd.workspace_label("special:scratchpad"), "Scratchpad")
        self.assertEqual(napd.workspace_label("special:music"), "Music")
        self.assertEqual(napd.workspace_label("3"), "3")
        self.assertEqual(napd.workspace_label(None), "")

    def test_selector_matching(self):
        names = ["special:qconsole", "2"]
        for sel in ("qconsole", "special:qconsole", "console", "Console", "2"):
            self.assertTrue(napd.workspace_matches(sel, names), sel)
        for sel in ("scratchpad", "3", "", "special:"):
            self.assertFalse(napd.workspace_matches(sel, names), sel)


class Daemon(unittest.TestCase):
    def setUp(self):
        self.cg = stubs.StubCgroups()
        self.h = stubs.StubHypr()
        self.agent = stubs.unit("agent")
        self.term = stubs.unit("term")
        self.cg.add(self.agent, [801])
        self.cg.add(self.term, [802])
        self.h.clients = [self.h.client(801, "kitty", special="qconsole", address="0xa1"),
                          self.h.client(802, "kitty", ws=1, address="0xb2")]
        self.d, self.clock = stubs.daemon(napd, self.cg, self.h)
        self.d.refresh_windows()

    def test_special_sorts_last_and_numbers_stay_put(self):
        nums = self.d.instances()
        self.assertEqual(nums[self.term.rsplit("/", 1)[-1]], (1, 2))
        self.assertEqual(nums[self.agent.rsplit("/", 1)[-1]], (2, 2))
        # Old format: a negative id must not jump ahead of workspace 1 either.
        self.h.clients[0]["workspace"] = {"id": -98, "name": "special:qconsole"}
        self.d.refresh_windows()
        self.assertEqual(self.d.instances()[self.agent.rsplit("/", 1)[-1]], (2, 2))

    def test_selectors_and_names(self):
        self.assertEqual([self.d.label(a) for a in self.d.find_all("@qconsole")], ["kitty#2"])
        self.assertEqual([self.d.label(a) for a in self.d.find_all("kitty@console")], ["kitty#2"])
        self.assertEqual([self.d.label(a) for a in self.d.find_all("@1")], ["kitty#1"])
        row = [a for a in self.d.snapshot()["apps"] if a["id"].startswith("app-Hyprland-agent")][0]
        self.assertEqual(row["workspaces"], ["special:qconsole"])
        self.assertEqual(row["workspaceLabels"], ["Console"])

    def test_go_names_the_hidden_special_workspace(self):
        r = self.d._handle({"cmd": "go", "arg": "@qconsole"})
        self.assertTrue(r["ok"], r)
        self.assertEqual((r["address"], r["special"]), ("0xa1", "qconsole"))
        # Once it's open, focusing is enough.
        self.h.monitors[0]["specialWorkspace"] = {"type": "special", "name": "special:qconsole"}
        self.d.refresh_windows()
        r = self.d._handle({"cmd": "go", "arg": "@qconsole"})
        self.assertNotIn("special", r)
        r = self.d._handle({"cmd": "go", "arg": "@1"})
        self.assertNotIn("special", r)


class CliGo(unittest.TestCase):
    def setUp(self):
        self.cli = load_cli()
        self.calls = []

    def fake_run(self, shown_after_toggle=True, shown_at_first=False):
        state = {"shown": shown_at_first}

        def run(cmd, **kw):
            self.calls.append(cmd)
            out = mock.Mock(returncode=0, stdout="", stderr="")
            if cmd[:3] == ["hyprctl", "-j", "monitors"]:
                sw = {"name": "special:qconsole"} if state["shown"] else {"id": 0, "name": ""}
                out.stdout = __import__("json").dumps([{"specialWorkspace": sw}])
            elif "toggle_special" in " ".join(cmd) or "togglespecialworkspace" in cmd:
                state["shown"] = shown_after_toggle
            return out
        return run

    def go(self, reply, run):
        with mock.patch.object(self.cli, "send", return_value=reply), \
                mock.patch.object(self.cli.subprocess, "run", side_effect=run):
            return self.cli.go("@qconsole")

    def test_toggles_a_hidden_console_then_focuses_again(self):
        code = self.go({"ok": True, "address": "0xa1", "app": "kitty", "special": "qconsole"}, self.fake_run())
        self.assertEqual(code, 0)
        flat = [" ".join(c) for c in self.calls]
        focus = [i for i, c in enumerate(flat) if "hl.dsp.focus" in c]
        toggle = [i for i, c in enumerate(flat) if "toggle_special(\"qconsole\")" in c]
        self.assertEqual(len(toggle), 1)
        self.assertEqual(len(focus), 2)
        self.assertLess(focus[0], toggle[0])
        self.assertLess(toggle[0], focus[1])

    def test_no_toggle_when_focus_showed_it(self):
        self.go({"ok": True, "address": "0xa1", "app": "kitty", "special": "qconsole"},
                self.fake_run(shown_at_first=True))
        self.assertFalse(any("toggle" in " ".join(c) for c in self.calls))

    def test_a_bad_special_name_is_never_dispatched(self):
        self.go({"ok": True, "address": "0xa1", "app": "kitty", "special": 'x"); os.execute("rm'},
                self.fake_run())
        self.assertFalse(any("toggle" in " ".join(c) for c in self.calls))

    def test_special_shown_reads_monitors(self):
        self.assertTrue(self.cli.special_shown("qconsole", [{"specialWorkspace": {"name": "special:qconsole"}}]))
        self.assertFalse(self.cli.special_shown("qconsole", [{"specialWorkspace": {"id": 0, "name": ""}}]))
        self.assertFalse(self.cli.special_shown("qconsole", "junk"))


if __name__ == "__main__":
    unittest.main()


class NeverBy(unittest.TestCase):
    def test_shared_unit_names_the_class_that_keeps_it_awake(self):
        from types import SimpleNamespace as NS
        d = NS(cfg={"neverNap": ["omaview", "v2rayN"]})
        never_by = napd.Napd.never_by
        self.assertEqual(never_by(d, NS(name="folio", classes=["folio", "omaview"])), "omaview")
        self.assertEqual(never_by(d, NS(name="omaview", classes=["omaview"])), "")
        self.assertEqual(never_by(d, NS(name="folio", classes=["folio"])), "")
