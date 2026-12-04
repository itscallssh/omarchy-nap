"""In-memory stand-ins for the kernel's cgroup files and Hyprland's socket,
so the daemon's decisions can be driven step by step with a fake clock."""

import os

APP_SLICE = "/user.slice/user-1000.slice/user@1000.service/app.slice"


def unit(name):
    return APP_SLICE + "/app-Hyprland-%s-ab12cd.scope" % name


class StubCgroups:
    """Units with pids, a freeze bit, an inode, cpu and memory counters.
    Every write is logged as (op, cg, ident) so tests can check what was
    touched, and with which instance."""

    UNSUPPORTED = "unsupported"
    THAWED, GONE, IDLE, PENDING, UNVERIFIED = "thawed", "gone", "idle", "pending", "unverified"

    def __init__(self):
        self.units = {}
        self.pid_unit = {}
        self.log = []
        self.next_ino = 100
        self.reclaim_ok = True

    def add(self, cg, pids, cpu=0, mem=500 << 20):
        self.next_ino += 1
        self.units[cg] = {"pids": list(pids), "frozen": False, "ino": self.next_ino, "cpu": cpu, "mem": mem}
        for p in pids:
            self.pid_unit[p] = cg
        return self.next_ino

    def recreate(self, cg):
        old = self.units[cg]
        return self.add(cg, old["pids"], 0, old["mem"])

    def cgroup_of(self, pid):
        return self.pid_unit.get(int(pid))

    @staticmethod
    def unit_path(cg):
        import napd
        return napd.Cgroups.unit_path(cg)

    def exists(self, cg):
        return cg in self.units

    def pids(self, cg):
        return list(self.units.get(cg, {}).get("pids", []))

    def ident(self, cg):
        u = self.units.get(cg)
        return u["ino"] if u else None

    def cpu_usec(self, cg):
        u = self.units.get(cg)
        return u["cpu"] if u else None

    def memory(self, cg):
        u = self.units.get(cg)
        return u["mem"] if u else None

    def memory_stat(self, cg):
        return {}

    def frozen(self, cg):
        return self.units.get(cg, {}).get("frozen", False)

    def freeze_requested(self, cg):
        return self.frozen(cg)

    def _bound(self, cg, ident):
        u = self.units.get(cg)
        return u if u is not None and u["ino"] == ident else None

    def set_frozen(self, cg, frozen, ident):
        u = self._bound(cg, ident)
        self.log.append(("freeze" if frozen else "thaw", cg, ident, u is not None))
        if u is None:
            return False
        u["frozen"] = frozen
        return True

    def thaw_bound(self, cg, ident):
        u = self.units.get(cg)
        if u is None:
            return self.GONE
        if u["ino"] != ident:
            return self.GONE
        u["frozen"] = False
        self.log.append(("thaw", cg, ident, True))
        return self.THAWED

    def thaw_checked(self, cg, ident):
        return self.thaw_bound(cg, ident) in (self.THAWED, self.GONE)

    def thaw_legacy(self, cg, since=None, force=False):
        return self.GONE

    def reclaim_bound(self, cg, ident, nbytes):
        u = self._bound(cg, ident)
        self.log.append(("reclaim", cg, ident, nbytes))
        if not self.reclaim_ok:
            return self.UNSUPPORTED
        if u is None:
            return 0
        freed = min(nbytes, u["mem"])
        u["mem"] -= freed
        return freed


class StubHypr:
    """Answers j/clients, j/monitors, j/activewindow, j/layers, getoption."""

    def __init__(self):
        self.clients = []
        self.monitors = [{"id": 0, "name": "eDP-1", "activeWorkspace": {"id": 1, "name": "1"},
                          "specialWorkspace": {"id": 0, "name": ""}, "dpmsStatus": True,
                          "solitaryBlockedBy": ["WINDOWS"], "disabled": False}]
        self.layers = {}
        self.active = {}
        self.fail = False

    def available(self):
        return True

    def json(self, what):
        if self.fail:
            return None
        if what == "clients":
            return self.clients
        if what == "monitors":
            return self.monitors
        if what == "activewindow":
            return self.active
        if what == "layers":
            return self.layers
        if what.startswith("getoption "):
            return {"int": 3}
        return None

    def option_int(self, name, fallback):
        return 3 if name == "misc:anr_missed_pings" else 1

    def client(self, pid, klass, ws=1, address=None, special=None):
        if special:
            ws_obj = {"type": "special", "name": "special:" + special, "address": "special:" + special}
        else:
            ws_obj = {"id": ws, "name": str(ws)}
        return {"address": address or "0x%x" % (0x1000 + pid), "pid": pid, "class": klass, "title": klass,
                "workspace": ws_obj, "mapped": True, "pinned": False}

    def lock(self, on=True):
        for m in self.monitors:
            blockers = [b for b in m.get("solitaryBlockedBy", []) if b != "LOCK"]
            if on:
                blockers.append("LOCK")
            m["solitaryBlockedBy"] = blockers

    def dpms(self, on):
        for m in self.monitors:
            m["dpmsStatus"] = on

    def screensaver(self, on):
        self.layers = {"eDP-1": {"levels": {"3": [{"namespace": "org.omarchy.screensaver", "pid": 77}]}}} if on else {}


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, dt):
        self.t += dt


def daemon(napd, cg=None, hypr=None, clock=None, cfg=None):
    """A real Napd over the stubs, with fake time and no threads."""
    clock = clock or Clock()
    d = napd.Napd(cgroups=cg or StubCgroups(), hypr=hypr or StubHypr(), clock=clock,
                  wall=lambda: 1.7e9 + clock())
    d.habits.apps = {}
    d.habits.save = lambda: None
    base = napd.sanitize_config(cfg or {})
    d.cfg = base
    d.reload_config_if_changed = lambda: None
    d.update_config = lambda mutate: (mutate(d.cfg), d.cfg.update(napd.sanitize_config(d.cfg)))
    d.gather_signals = lambda candidates: {}
    return d, clock


def proc_row(pid, comm, ppid=1, pgrp=None, tty=34816, tpgid=None, argv=None, state="S", wchar=0):
    pgrp = pid if pgrp is None else pgrp
    return {"pid": pid, "comm": comm, "state": state, "ppid": ppid, "pgrp": pgrp, "session": 1,
            "tty": tty, "tpgid": pgrp if tpgid is None else tpgid, "cpu": 0,
            "argv": argv if argv is not None else [comm], "wchar": wchar}


def env_dirs(prefix):
    import tempfile
    tmp = tempfile.mkdtemp(prefix=prefix)
    for k in ("XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "XDG_STATE_HOME"):
        os.environ.setdefault(k, os.path.join(tmp, k.lower()))
    return tmp
