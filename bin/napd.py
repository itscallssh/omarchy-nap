#!/usr/bin/env python3
"""napd: App Nap for Omarchy.

Puts the apps you aren't looking at to sleep with the cgroup v2 freezer and
wakes them the moment one of their windows is on screen again.

Rules, in order:
  * Only apps systemd runs in their own unit under the user's app.slice
    (uwsm-app gives every Omarchy launch one) are ever touched.
  * An app naps only when every one of its windows has been off screen for
    napAfterMinutes, and nothing in keepAwake holds it: audio, the camera or
    microphone, a screen share, a download, the clipboard, or the neverNap list.
  * A napping app breathes: it is thawed for breatheMs every few seconds, often
    enough to answer Hyprland's ping (so no "not responding" dialog), keep its
    network connections alive and pick up messages.
  * Everything napd froze is thawed when it stops, crashes or is disabled
    (the unit's ExecStopPost thaws from the record file as a last resort).

Only the Python standard library is used.
"""

import fnmatch
import json
import os
import re
import select
import signal
import socket
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import smart  # noqa: E402

VERSION = "1.4.2"

HOME = os.path.expanduser("~")
CONFIG_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(HOME, ".config"), "omarchy", "nap")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
STATE_HOME = os.environ.get("XDG_STATE_HOME") or os.path.join(HOME, ".local", "state")
STATS_PATH = os.path.join(STATE_HOME, "omarchy-nap", "stats.json")
HABITS_PATH = os.path.join(STATE_HOME, "omarchy-nap", "habits.json")
POWER_ROOT = os.environ.get("NAP_POWER_ROOT", "/sys/class/power_supply")
RUNTIME_DIR = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid(), "omarchy-nap")
STATE_PATH = os.path.join(RUNTIME_DIR, "state.json")
FROZEN_RECORD = os.path.join(RUNTIME_DIR, "frozen")
CONTROL_PATH = os.path.join(RUNTIME_DIR, "control.sock")
CGROUP_ROOT = os.environ.get("NAP_CGROUP_ROOT", "/sys/fs/cgroup")

DEFAULT_CONFIG = {
    "enabled": True,
    "napAfterMinutes": 5,
    # Learn each app's habits, and nap sooner on battery, for heavy apps and
    # while a full-screen window has focus. See bin/smart.py.
    "smart": True,
    "breatheMs": 250,
    "keepAwake": {
        "audio": True,
        "camera": True,
        "microphone": True,
        "screenShare": True,
        "downloads": True,
        "clipboard": True,
        # VPNs, proxies and local servers other apps are talking to.
        "serving": True,
    },
    "downloadKBps": 150,
    # Window classes that never nap (shell-style wildcards, case-insensitive).
    # Terminals and editors run builds, servers and agents in the same unit,
    # so they stay awake unless the user removes them.
    "neverNap": [
        "Alacritty", "kitty", "com.mitchellh.ghostty", "foot", "footclient",
        "org.wezfurlong.wezterm", "xterm", "konsole", "org.gnome.Ptyxis",
        "code", "code-oss", "Code", "cursor", "Cursor", "dev.zed.Zed", "zed",
        "jetbrains-*", "nvim", "neovide",
        "steam", "com.obsproject.Studio", "obs",
        "org.kde.kdenlive", "blender", "virt-manager", "VirtualBox*",
    ],
}

# Cores of VPN and proxy apps (v2rayN, Nekoray, Hiddify, Clash Verge, ...).
# Other apps' traffic flows through them, so an app holding one never naps,
# even while no connection is open: the next one would hang until it breathed.
# Names are /proc comm, which the kernel cuts at 15 characters.
SERVING_COMMS = {
    "xray", "v2ray", "sing-box", "mihomo", "clash", "clash-meta", "verge-mihomo",
    "hysteria", "hysteria2", "tuic-client", "naive", "trojan", "trojan-go", "ss-local",
    "sslocal", "nekobox_core", "nekoray_core", "hiddify-core", "HiddifyCli",
    "outline-go-tun2", "tun2socks", "openvpn", "wireguard-go", "tor", "obfs4proxy",
    "lyrebird", "snowflake-clien", "psiphon-tunnel-", "warp-svc", "dnscrypt-proxy",
}

# How long an app stays awake after another app last talked to it.
SERVING_HOLD_S = 600.0

LOOPBACK = ("127.", "[::1]", "::1", "[::ffff:127.")


def split_addr(addr):
    """("127.0.0.1", 10808) from "127.0.0.1:10808" or "[::1]:10808"."""
    host, _, port = addr.rpartition(":")
    try:
        return host, int(port)
    except ValueError:
        return host, -1


def serving_pids():
    """Who is connected to whom over loopback TCP, such as a browser using a
    local proxy: {listener pid: {client pids}}. The caller drops clients from
    the listener's own app, so an app talking to itself doesn't count."""
    try:
        out = subprocess.run(["ss", "-HtanpO"], capture_output=True, timeout=3.0, check=False)
    except (OSError, subprocess.SubprocessError):
        return {}
    listeners = {}
    conns = []
    for line in out.stdout.decode("utf-8", "replace").splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        state, local, peer = parts[0], parts[3], parts[4]
        pids = {int(p) for p in SS_PID_RE.findall(line)}
        if state == "LISTEN":
            _, port = split_addr(local)
            if port > 0 and pids:
                listeners.setdefault(port, set()).update(pids)
        elif state == "ESTAB":
            conns.append((local, peer, pids))
    serving = {}
    for local, peer, pids in conns:
        host, port = split_addr(peer)
        if not host.startswith(LOOPBACK) or port not in listeners or not pids:
            continue
        owners = listeners[port]
        # The client's half of a connection to one of our listening ports.
        if pids & owners:
            continue
        for owner in owners:
            serving.setdefault(owner, set()).update(pids)
    return serving


def holds_tun(pid):
    """True when the process has the kernel's TUN device open (a VPN)."""
    try:
        for fd in os.listdir("/proc/%d/fd" % pid):
            try:
                if os.readlink("/proc/%d/fd/%s" % (pid, fd)) == "/dev/net/tun":
                    return True
            except OSError:
                continue
    except OSError:
        pass
    return False


# Processes that hold the desktop together. A unit holding any of them is
# never frozen, whatever else it holds.
PROTECTED_COMMS = {
    "hyprland", "Hyprland", ".Hyprland-wrapp", "quickshell", "qs", "omarchy-shell",
    "pipewire", "pipewire-pulse", "wireplumber", "xdg-desktop-por", "xdg-document-p",
    "xdg-permission-", "mako", "swayosd-server", "hypridle", "hyprlock", "hyprsunset",
    "walker", "elephant", "polkit-gnome-au", "hyprpolkitagent", "gnome-keyring-d",
    "ssh-agent", "gpg-agent", "uwsm", "uwsm-app", "wl-paste", "wl-copy", "fcitx5",
    "systemd", "dbus-daemon", "dbus-broker", "Xwayland",
}

UNIT_RE = re.compile(r"^app-.+\.(scope|service)$")
TICK = 0.5
EVAL_EVERY = 5.0


def log(*parts):
    print("napd:", *parts, file=sys.stderr, flush=True)


def deep_merge(base, extra):
    out = dict(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def clamp(value, low, high, fallback):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return fallback
    if value != value:  # NaN
        return fallback
    return max(low, min(high, value))


def sanitize_config(raw):
    cfg = deep_merge(DEFAULT_CONFIG, raw if isinstance(raw, dict) else {})
    cfg["enabled"] = bool(cfg.get("enabled", True))
    cfg["smart"] = bool(cfg.get("smart", True))
    cfg["napAfterMinutes"] = clamp(cfg.get("napAfterMinutes"), 1, 240, 5)
    cfg["breatheMs"] = int(clamp(cfg.get("breatheMs"), 100, 2000, 250))
    cfg["downloadKBps"] = clamp(cfg.get("downloadKBps"), 10, 100000, 150)
    keep = cfg.get("keepAwake") if isinstance(cfg.get("keepAwake"), dict) else {}
    cfg["keepAwake"] = {k: bool(keep.get(k, v)) for k, v in DEFAULT_CONFIG["keepAwake"].items()}
    never = cfg.get("neverNap")
    if not isinstance(never, list):
        never = list(DEFAULT_CONFIG["neverNap"])
    cfg["neverNap"] = [str(x)[:200] for x in never if isinstance(x, (str, int))][:500]
    return cfg


def read_json(path, fallback):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return fallback


def write_json_atomic(path, data, mode=0o600):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.%d.tmp" % (path, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, separators=(",", ":"), sort_keys=True)
    os.replace(tmp, path)


def load_config():
    raw = read_json(CONFIG_PATH, None)
    if raw is None:
        cfg = sanitize_config({})
        if not os.path.exists(CONFIG_PATH):
            try:
                os.makedirs(CONFIG_DIR, exist_ok=True)
                with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
                    json.dump(cfg, fh, indent=2)
                    fh.write("\n")
            except OSError as exc:
                log("cannot write default config:", exc)
        return cfg
    return sanitize_config(raw)


def save_config(cfg):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, CONFIG_PATH)


def class_matches(klass, patterns):
    k = (klass or "").lower()
    if not k:
        return False
    for pattern in patterns:
        if fnmatch.fnmatchcase(k, str(pattern).lower()):
            return True
    return False


# --------------------------------------------------------------------------
# cgroups


class Cgroups:
    """Reads and freezes the user's app units through cgroup v2 files."""

    def __init__(self, root=CGROUP_ROOT):
        self.root = root

    def cgroup_of(self, pid):
        try:
            with open("/proc/%d/cgroup" % int(pid), "r") as fh:
                for line in fh:
                    if line.startswith("0::"):
                        return line[3:].strip()
        except (OSError, ValueError):
            pass
        return None

    @staticmethod
    def unit_path(cg):
        """The app unit's cgroup for a process cgroup, or None when it isn't
        in an app unit of the user's own manager. uwsm nests its units in
        app-graphical.slice, so slices under app.slice are walked through."""
        if not cg or "/app.slice/" not in cg or "/user@" not in cg:
            return None
        parts = cg.split("/")
        if ".." in parts or "." in parts:
            return None
        try:
            i = parts.index("app.slice")
        except ValueError:
            return None
        if not any(p.startswith("user@") and p.endswith(".service") for p in parts[:i]):
            return None
        j = i + 1
        while j < len(parts) and parts[j].startswith("app") and parts[j].endswith(".slice"):
            j += 1
        if j < len(parts) and UNIT_RE.match(parts[j]):
            return "/".join(parts[: j + 1])
        return None

    def fs(self, cg, name):
        return os.path.join(self.root, cg.lstrip("/"), name)

    def exists(self, cg):
        return os.path.isdir(os.path.join(self.root, cg.lstrip("/")))

    def pids(self, cg):
        out = []
        base = os.path.join(self.root, cg.lstrip("/"))
        for dirpath, _dirs, files in os.walk(base):
            if "cgroup.procs" in files:
                try:
                    with open(os.path.join(dirpath, "cgroup.procs")) as fh:
                        out.extend(int(x) for x in fh.read().split() if x.isdigit())
                except OSError:
                    pass
        return out

    def cpu_usec(self, cg):
        try:
            with open(self.fs(cg, "cpu.stat")) as fh:
                for line in fh:
                    if line.startswith("usage_usec "):
                        return int(line.split()[1])
        except (OSError, ValueError, IndexError):
            pass
        return None

    def memory(self, cg):
        try:
            with open(self.fs(cg, "memory.current")) as fh:
                return int(fh.read().strip())
        except (OSError, ValueError):
            return None

    def frozen(self, cg):
        try:
            with open(self.fs(cg, "cgroup.events")) as fh:
                for line in fh:
                    if line.startswith("frozen "):
                        return line.split()[1] == "1"
        except (OSError, IndexError):
            pass
        return False

    def freeze_requested(self, cg):
        try:
            with open(self.fs(cg, "cgroup.freeze")) as fh:
                return fh.read().strip() == "1"
        except OSError:
            return False

    def ident(self, cg):
        """The cgroup directory's inode. cgroupfs gives every new cgroup a new
        one, so a unit recreated at the same path has a different ident."""
        try:
            return os.stat(os.path.join(self.root, cg.lstrip("/"))).st_ino
        except OSError:
            return None

    def open_bound(self, cg, ident):
        """Opens the cgroup directory and checks the open handle is the
        instance `ident` names. Every later read or write of its control
        files goes through this handle (openat), so a unit recreated at the
        same path can never receive a freeze or thaw meant for the old one.
        Returns the fd, or None when the cgroup is gone or was replaced."""
        try:
            fd = os.open(os.path.join(self.root, cg.lstrip("/")),
                         os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        except OSError:
            return None
        try:
            if ident is not None and os.fstat(fd).st_ino == ident:
                return fd
        except OSError:
            pass
        os.close(fd)
        return None

    @staticmethod
    def _write_at(dfd, name, value):
        fd = os.open(name, os.O_WRONLY | os.O_CLOEXEC, dir_fd=dfd)
        try:
            os.write(fd, value.encode())
        finally:
            os.close(fd)

    @staticmethod
    def _read_at(dfd, name):
        fd = os.open(name, os.O_RDONLY | os.O_CLOEXEC, dir_fd=dfd)
        try:
            return os.read(fd, 64).decode().strip()
        finally:
            os.close(fd)

    def thaw_checked(self, cg, ident):
        """Thaws the cgroup only if it is still the one we froze, and reports
        whether nothing of ours is left frozen there. A cgroup that is gone,
        or was replaced by another at the same path, needs nothing."""
        dfd = self.open_bound(cg, ident)
        if dfd is None:
            return self.ident(cg) != ident
        try:
            try:
                self._write_at(dfd, "cgroup.freeze", "0")
            except OSError as exc:
                log("cannot thaw %s: %s" % (cg, exc))
            try:
                return self._read_at(dfd, "cgroup.freeze") == "0"
            except OSError:
                # Unreadable: fine only if our instance itself is gone.
                return self.ident(cg) != ident
        finally:
            os.close(dfd)

    def set_frozen(self, cg, frozen, ident):
        """Freezes or thaws exactly the instance `ident` names. False, and
        nothing written, when the path now holds another cgroup."""
        dfd = self.open_bound(cg, ident)
        if dfd is None:
            log("not %s %s: it is gone or was recreated" % ("freezing" if frozen else "thawing", cg))
            return False
        try:
            self._write_at(dfd, "cgroup.freeze", "1" if frozen else "0")
            return True
        except OSError as exc:
            log("cannot %s %s: %s" % ("freeze" if frozen else "thaw", cg, exc))
            return False
        finally:
            os.close(dfd)

    def thaw_legacy(self, cg, since):
        """Recovery for a record line from before 1.4.1, which names only a
        path. The instance can't be proven, so it is thawed only when all of
        these hold: the cgroup exists, it was created no later than the
        record was last written (a unit recreated after that is a newer
        instance and is left alone), and it is frozen right now. The check
        and the write share one handle. Returns True when the line is done."""
        try:
            fd = os.open(os.path.join(self.root, cg.lstrip("/")),
                         os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        except OSError:
            return True
        try:
            st = os.fstat(fd)
            if since is None or st.st_ctime > since:
                log("legacy record for %s is older than the cgroup; left alone" % cg)
                return True
            if self._read_at(fd, "cgroup.freeze") != "1":
                return True
            self._write_at(fd, "cgroup.freeze", "0")
            ok = self._read_at(fd, "cgroup.freeze") == "0"
            if ok:
                log("thawed", cg, "from a legacy record")
            return ok
        except OSError as exc:
            log("cannot thaw legacy %s: %s" % (cg, exc))
            return False
        finally:
            os.close(fd)


def comm_of(pid):
    try:
        with open("/proc/%d/comm" % pid) as fh:
            return fh.read().strip()
    except OSError:
        return ""


def io_write_bytes(pid):
    try:
        with open("/proc/%d/io" % pid) as fh:
            for line in fh:
                if line.startswith("write_bytes:"):
                    return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return 0


def uses_camera(pids):
    for pid in pids:
        fd_dir = "/proc/%d/fd" % pid
        try:
            names = os.listdir(fd_dir)
        except OSError:
            continue
        for name in names:
            try:
                target = os.readlink(os.path.join(fd_dir, name))
            except OSError:
                continue
            if target.startswith("/dev/video"):
                return True
    return False


# --------------------------------------------------------------------------
# Hyprland


class Hyprland:
    def __init__(self):
        sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE", "")
        runtime = os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid()
        self.dir = os.path.join(runtime, "hypr", sig) if sig else ""
        if not self.available():
            # A unit started before the session exported its environment:
            # take the newest Hyprland instance of this user.
            base = os.path.join(runtime, "hypr")
            try:
                dirs = [os.path.join(base, d) for d in os.listdir(base)]
                dirs = [d for d in dirs if os.path.exists(os.path.join(d, ".socket.sock"))]
                if dirs:
                    self.dir = max(dirs, key=lambda d: os.stat(d).st_mtime)
            except OSError:
                pass

    def available(self):
        return bool(self.dir) and os.path.exists(os.path.join(self.dir, ".socket.sock"))

    def request(self, command, timeout=2.0):
        path = os.path.join(self.dir, ".socket.sock")
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            s.connect(path)
            s.sendall(command.encode())
            chunks = []
            while True:
                data = s.recv(65536)
                if not data:
                    break
                chunks.append(data)
            return b"".join(chunks).decode("utf-8", "replace")
        finally:
            s.close()

    def json(self, what):
        try:
            return json.loads(self.request("j/" + what))
        except (OSError, ValueError):
            return None

    def option_int(self, name, fallback):
        data = self.json("getoption " + name)
        if isinstance(data, dict):
            for key in ("int", "bool"):
                if key in data:
                    try:
                        return int(data[key])
                    except (TypeError, ValueError):
                        pass
        return fallback

    def events(self, on_line, stop):
        """Blocks reading socket2 and calls on_line per event until stop is set."""
        path = os.path.join(self.dir, ".socket2.sock")
        while not stop.is_set():
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                s.connect(path)
                buf = b""
                while not stop.is_set():
                    ready, _, _ = select.select([s], [], [], 1.0)
                    if not ready:
                        continue
                    data = s.recv(65536)
                    if not data:
                        break
                    buf += data
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        on_line(line.decode("utf-8", "replace"))
            except OSError:
                pass
            finally:
                s.close()
            stop.wait(1.0)


def visible_workspaces(monitors):
    ids = set()
    for mon in monitors or []:
        if mon.get("disabled"):
            continue
        aw = mon.get("activeWorkspace") or {}
        if "id" in aw:
            ids.add(aw["id"])
        sw = mon.get("specialWorkspace") or {}
        if sw.get("id"):
            ids.add(sw["id"])
    return ids


def window_visible(client, visible_ids):
    if client.get("pinned"):
        return True
    ws = client.get("workspace") or {}
    return ws.get("id") in visible_ids


# --------------------------------------------------------------------------
# Signals that keep an app awake


def run_json(cmd, timeout=3.0):
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=timeout, check=False)
        if out.returncode != 0:
            return None
        return json.loads(out.stdout.decode("utf-8", "replace") or "null")
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def pulse_pids(kind):
    """PIDs with a live audio stream: sink-inputs (playing) or source-outputs (recording)."""
    data = run_json(["pactl", "-f", "json", "list", kind])
    pids = set()
    if not isinstance(data, list):
        return pids
    for item in data:
        if not isinstance(item, dict) or item.get("corked"):
            continue
        props = item.get("properties") or {}
        pid = props.get("application.process.id")
        try:
            pids.add(int(pid))
        except (TypeError, ValueError):
            pass
    return pids


def screenshare_pids():
    """PIDs consuming a screen-cast video stream through PipeWire."""
    data = run_json(["pw-dump"], timeout=4.0)
    pids = set()
    if not isinstance(data, list):
        return pids
    clients = {}
    for obj in data:
        if isinstance(obj, dict) and obj.get("type") == "PipeWire:Interface:Client":
            props = (obj.get("info") or {}).get("props") or {}
            clients[obj.get("id")] = props.get("application.process.id") or props.get("pipewire.sec.pid")
    for obj in data:
        if not isinstance(obj, dict) or obj.get("type") != "PipeWire:Interface:Node":
            continue
        props = (obj.get("info") or {}).get("props") or {}
        if props.get("media.class") != "Stream/Input/Video":
            continue
        pid = props.get("application.process.id") or clients.get(props.get("client.id"))
        try:
            pids.add(int(pid))
        except (TypeError, ValueError):
            pass
    return pids


SS_PID_RE = re.compile(r"pid=(\d+)")
SS_RX_RE = re.compile(r"bytes_received:(\d+)")


def tcp_rx_by_pid():
    """Total bytes received over each process's TCP sockets right now."""
    try:
        out = subprocess.run(["ss", "-tinpH"], capture_output=True, timeout=3.0, check=False)
    except (OSError, subprocess.SubprocessError):
        return {}
    totals = {}
    pending = []
    for line in out.stdout.decode("utf-8", "replace").splitlines():
        if not line.startswith((" ", "\t")):
            pending = [int(p) for p in SS_PID_RE.findall(line)]
            continue
        match = SS_RX_RE.search(line)
        if match and pending:
            value = int(match.group(1))
            for pid in set(pending):
                totals[pid] = totals.get(pid, 0) + value
            pending = []
    return totals


# --------------------------------------------------------------------------
# The daemon


def short_title(title, names):
    """A window title without the app's own name on its end: "notes.pdf - Folio"
    reads "notes.pdf". Empty when the title is only the app's name."""
    t = " ".join(str(title or "").split())
    low = [str(n).lower() for n in names if n]
    for sep in (" — ", " – ", " - ", " | ", " · "):
        if sep in t:
            head, tail = t.rsplit(sep, 1)
            if tail.strip().lower() in low or any(n in tail.lower() for n in low if len(n) > 3):
                t = head
                break
    if t.lower() in low:
        return ""
    return t[:80]


LEGACY_TAG = "legacy@"


def read_record(path=None, legacy=None):
    """{cgroup path: ident} from the recovery record. Lines are
    "path<TAB>inode". Lines from before 1.4.1 name only a path; they can't be
    told apart from a new cgroup at the same path, so they never become bound
    entries. When `legacy` (a dict) is given it gets {path: since}, where
    since is the time the old record was last written: a bare line takes the
    file's mtime, and a kept one carries it as "path<TAB>legacy@<time>".
    Lines with a bad path are dropped."""
    entries = {}
    path = path or FROZEN_RECORD
    try:
        mtime = os.stat(path).st_mtime
        with open(path) as fh:
            for line in fh:
                cg, tab, rest = line.strip().partition("\t")
                if not cg or Cgroups.unit_path(cg) != cg:
                    continue
                if rest.isdigit():
                    entries[cg] = int(rest)
                elif legacy is None:
                    continue
                elif not tab:
                    legacy[cg] = mtime
                elif rest.startswith(LEGACY_TAG):
                    try:
                        legacy[cg] = float(rest[len(LEGACY_TAG):])
                    except ValueError:
                        pass
    except OSError:
        pass
    return entries


def write_record(entries, path=None, legacy=None):
    """Writes the recovery record atomically, or removes it when empty.
    Legacy lines still waiting in the file are kept unless `legacy` gives
    the new set. Returns False when it could not be written."""
    path = path or FROZEN_RECORD
    if legacy is None:
        legacy = {}
        read_record(path, legacy)
    try:
        if not entries and not legacy:
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass
            return True
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w") as fh:
            for cg in sorted(entries):
                fh.write("%s\t%d\n" % (cg, entries[cg]))
            for cg in sorted(legacy):
                if cg not in entries:
                    fh.write("%s\t%s%.6f\n" % (cg, LEGACY_TAG, legacy[cg]))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        return True
    except OSError as exc:
        log("cannot write the recovery record:", exc)
        return False


def thaw_record(cg):
    """Thaws every cgroup in the recovery record that is still the one we
    froze, and settles legacy path-only lines with thaw_legacy. Entries that
    would not thaw stay in the record for the next try."""
    legacy = {}
    entries = read_record(legacy=legacy)
    left = {}
    for path, ident in entries.items():
        if not cg.thaw_checked(path, ident):
            left[path] = ident
    stuck = {p: t for p, t in legacy.items()
             if p not in entries and not cg.thaw_legacy(p, t)}
    write_record(left, legacy=stuck)
    return left


class App:
    """One app unit and what napd knows about it."""

    def __init__(self, cg, ident=None):
        self.cg = cg
        self.ident = ident       # cgroup inode: which instance of the unit this is
        self.unit = cg.rsplit("/", 1)[-1]
        self.classes = []
        self.titles = []
        self.windows = 0
        self.workspaces = []
        self.window_pids = set()
        self.wins = []           # [{address, ws, wsId, title, visible}] per window
        self.visible = False
        self.hidden_since = None
        self.napping = False
        self.napped_since = None
        self.reason = ""
        self.cpu_last = None
        self.cpu_last_t = None
        self.bg_rate = None  # CPU seconds per second while hidden and awake
        self.saved_s = 0.0
        self.nap_cpu_used = 0.0
        self.rx_last = None
        self.wb_last = None
        self.io_t = None
        self.forced_until = 0.0  # "nap now" overrides the wait
        self.woken_until = 0.0   # "wake" keeps it up for a while
        self.serving_until = 0.0 # another app talked to it lately
        self.seen = 0.0
        self.wait_s = None       # this app's wait, from smart mode
        self.factors = []

    @property
    def key(self):
        return (self.classes[0] if self.classes else self.name).lower()

    @property
    def name(self):
        if self.classes:
            return self.classes[0]
        unit = self.unit
        unit = re.sub(r"^app-(Hyprland-|hyprland-)?", "", unit)
        unit = re.sub(r"(@[^.]*)?\.(scope|service)$", "", unit)
        unit = re.sub(r"-[0-9a-f]{6,}$", "", unit)
        return unit


class Napd:
    def __init__(self, cgroups=None, hypr=None, clock=time.monotonic, wall=time.time):
        self.cg = cgroups or Cgroups()
        self.hypr = hypr or Hyprland()
        self.clock = clock
        self.wall = wall
        self.cfg = load_config()
        self.cfg_mtime = self._mtime(CONFIG_PATH)
        self.apps = {}
        self.lock = threading.RLock()
        self.refresh_lock = threading.Lock()
        self.stop = threading.Event()
        self.dirty = threading.Event()
        self.paused_until = 0.0  # wall clock
        self.anr_threshold = 3
        self.anr_enabled = True
        self.breathe_backoff_until = 0.0
        self.breathe_scale = 1.0
        self.clipboard_owner = None  # unit cgroup that owns the selection
        self.last_eval = 0.0
        self.last_option_read = 0.0
        self.next_breath = 0.0
        self.awake_set = set()
        self.my_pid = os.getpid()
        # Every cgroup we asked to freeze and have not seen thawed, by ident.
        # It is written to the recovery record before each freeze.
        self.frozen_by_us = {}
        self.stats = self._load_stats()
        self.status_note = ""
        self.last_state_write = 0.0
        self.force_eval = False
        self.last_state_text = ""
        self.wall_offset = self.wall() - self.clock()
        self.habits = smart.Habits(HABITS_PATH)
        self.power = (False, None)
        self.last_power_read = -1e9
        self.focus = False  # a full-screen window has focus

    # ---------------- persistence

    @staticmethod
    def _mtime(path):
        try:
            return os.stat(path).st_mtime
        except OSError:
            return None

    def _load_stats(self):
        stats = read_json(STATS_PATH, {})
        if not isinstance(stats, dict):
            stats = {}
        stats.setdefault("day", time.strftime("%Y-%m-%d"))
        stats.setdefault("todaySaved", 0.0)
        stats.setdefault("todayNaps", 0)
        stats.setdefault("totalSaved", 0.0)
        hours = stats.get("hours")
        if not isinstance(hours, list) or len(hours) != 24:
            hours = [0.0] * 24
        stats["hours"] = [float(x) if isinstance(x, (int, float)) else 0.0 for x in hours]
        stats.setdefault("hourStamp", int(self.wall() // 3600))
        return stats

    def _roll_stats(self):
        today = time.strftime("%Y-%m-%d")
        if self.stats["day"] != today:
            self.stats["day"] = today
            self.stats["todaySaved"] = 0.0
            self.stats["todayNaps"] = 0
        hour = int(self.wall() // 3600)
        shift = hour - int(self.stats.get("hourStamp", hour))
        if shift > 0:
            hours = self.stats["hours"]
            shift = min(shift, 24)
            self.stats["hours"] = hours[shift:] + [0.0] * shift
            self.stats["hourStamp"] = hour

    def _add_saved(self, seconds):
        if seconds <= 0:
            return
        self._roll_stats()
        self.stats["todaySaved"] += seconds
        self.stats["totalSaved"] += seconds
        self.stats["hours"][-1] += seconds

    def save_habits(self):
        try:
            self.habits.save()
        except OSError as exc:
            log("could not save habits:", exc)

    def save_stats(self):
        try:
            write_json_atomic(STATS_PATH, self.stats)
        except OSError as exc:
            log("cannot save stats:", exc)

    def record_frozen(self):
        return write_record(dict(self.frozen_by_us))

    # ---------------- freezing

    def unit_is_safe(self, app):
        pids = self.cg.pids(app.cg)
        if not pids:
            return False, "empty"
        for pid in pids:
            if pid == self.my_pid:
                return False, "protected"
            if comm_of(pid) in PROTECTED_COMMS and pid not in app.window_pids:
                return False, "protected"
        return True, ""

    def freeze(self, app):
        if app.napping:
            return True
        ok, why = self.unit_is_safe(app)
        if not ok:
            app.reason = why
            return False
        ident = self.cg.ident(app.cg)
        if ident is None or ident != app.ident:
            app.reason = "error"
            return False
        # Write-ahead: the recovery record names the cgroup before it is
        # frozen, so a crash at any point leaves a way to thaw it.
        self.frozen_by_us[app.cg] = ident
        if not self.record_frozen():
            del self.frozen_by_us[app.cg]
            app.reason = "error"
            return False
        if not self.cg.set_frozen(app.cg, True, ident):
            if self.cg.thaw_checked(app.cg, ident):
                del self.frozen_by_us[app.cg]
                self.record_frozen()
            app.reason = "error"
            return False
        app.napping = True
        app.napped_since = self.clock()
        app.nap_cpu_used = 0.0
        self.stats["todayNaps"] = int(self.stats.get("todayNaps", 0)) + 1
        self.habits.napped(app.key)
        log("napping", app.name, app.unit)
        return True

    def thaw(self, app, why=""):
        if not app.napping:
            return
        self.release(app.cg, app.ident)
        app.napping = False
        app.napped_since = None
        app.hidden_since = None if app.visible else self.clock()
        log("woke", app.name, why)

    def release(self, cg, ident):
        """Thaws a cgroup we froze. Its record entry is dropped only once the
        thaw is confirmed; one that fails stays and is retried every tick."""
        if self.cg.thaw_checked(cg, ident):
            if self.frozen_by_us.get(cg) == ident:
                del self.frozen_by_us[cg]
                self.record_frozen()
            return True
        log("could not thaw", cg, "- will retry")
        self.frozen_by_us[cg] = ident
        self.record_frozen()
        return False

    def retry_thaws(self):
        """Retries thaws that failed, for cgroups no app is napping in."""
        with self.lock:
            napping = {a.cg for a in self.apps.values() if a.napping}
            for cg, ident in list(self.frozen_by_us.items()):
                if cg not in napping:
                    self.release(cg, ident)
            legacy = {}
            read_record(legacy=legacy)
            if legacy:
                stuck = {p: t for p, t in legacy.items() if not self.cg.thaw_legacy(p, t)}
                if stuck != legacy:
                    write_record(dict(self.frozen_by_us), legacy=stuck)

    def thaw_all(self, why="stop"):
        with self.lock:
            for app in list(self.apps.values()):
                if app.napping:
                    self.thaw(app, why)
            self.retry_thaws()

    # ---------------- reading the desktop

    def refresh_windows(self):
        with self.refresh_lock:
            return self._refresh_windows()

    def _refresh_windows(self):
        clients = self.hypr.json("clients")
        monitors = self.hypr.json("monitors")
        active = self.hypr.json("activewindow")
        if isinstance(active, dict):
            fs = active.get("fullscreen")
            self.focus = bool(fs) and fs not in (0, "0", False)
        else:
            self.focus = False
        if clients is None or monitors is None:
            return False
        vis_ids = visible_workspaces(monitors)
        now = self.clock()
        seen = {}
        for client in clients:
            if not isinstance(client, dict) or not client.get("mapped", True):
                continue
            try:
                pid = int(client.get("pid", -1))
            except (TypeError, ValueError):
                continue
            if pid <= 1:
                continue
            unit = Cgroups.unit_path(self.cg.cgroup_of(pid))
            if not unit:
                continue
            entry = seen.setdefault(unit, {"classes": [], "titles": [], "visible": False, "count": 0, "ws": [], "pids": set(), "wins": []})
            klass = str(client.get("class") or client.get("initialClass") or "")[:120]
            if klass and klass not in entry["classes"]:
                entry["classes"].append(klass)
            entry["titles"].append(str(client.get("title") or "")[:200])
            entry["count"] += 1
            entry["pids"].add(pid)
            ws = client.get("workspace") or {}
            name = str(ws.get("name", ws.get("id", "")))[:40]
            if name and name not in entry["ws"]:
                entry["ws"].append(name)
            on = window_visible(client, vis_ids)
            if on:
                entry["visible"] = True
            try:
                ws_id = int(ws.get("id", 0))
            except (TypeError, ValueError):
                ws_id = 0
            if len(entry["wins"]) < 16:
                entry["wins"].append({"address": str(client.get("address") or "")[:40], "ws": name, "wsId": ws_id,
                                      "title": str(client.get("title") or "")[:200], "visible": on})

        with self.lock:
            for unit, entry in seen.items():
                app = self.apps.get(unit)
                ident = self.cg.ident(unit)
                if app is not None and app.ident != ident:
                    # The unit was recreated at the same path. Nothing the old
                    # instance had (its nap, its timers) applies to the new
                    # one, and the new one must never be thawed or frozen on
                    # the old one's behalf.
                    if self.frozen_by_us.get(unit) == app.ident:
                        self.release(unit, app.ident)
                    app = None
                if app is None:
                    app = self.apps[unit] = App(unit, ident)
                app.classes = entry["classes"]
                app.titles = entry["titles"]
                app.windows = entry["count"]
                app.workspaces = entry["ws"]
                app.window_pids = entry["pids"]
                app.wins = entry["wins"]
                app.seen = now
                was_visible = app.visible
                app.visible = entry["visible"]
                if app.visible:
                    if not was_visible and app.hidden_since is not None:
                        self.habits.came_back(app.key, now - app.hidden_since)
                    if app.napping:
                        if app.napped_since is not None:
                            self.habits.woke_after(app.key, now - app.napped_since)
                        self.thaw(app, "on screen")
                    app.hidden_since = None
                elif was_visible or app.hidden_since is None:
                    app.hidden_since = now
            for unit in list(self.apps):
                if unit not in seen:
                    app = self.apps[unit]
                    # No windows left: the app closed them or exited. Never
                    # leave a windowless unit frozen.
                    if app.napping:
                        self.thaw(app, "no windows")
                    del self.apps[unit]
        return True

    def read_options(self):
        self.anr_enabled = self.hypr.option_int("misc:enable_anr_dialog", 1) != 0
        self.anr_threshold = max(1, self.hypr.option_int("misc:anr_missed_pings", 3))

    def breathe_interval(self):
        """Seconds between breaths. Hyprland pings every 1.5 s and shows its
        dialog once a client has missed anr_missed_pings pings, so the app has
        to answer within that window, with margin to spare."""
        if not self.anr_enabled:
            return 20.0
        return max(0.8, self.anr_threshold * 1.5 - 2.0)

    # ---------------- deciding

    def keep_awake_reason(self, app, signals):
        keep = self.cfg["keepAwake"]
        if class_matches(app.name, self.cfg["neverNap"]) or any(class_matches(c, self.cfg["neverNap"]) for c in app.classes):
            return "never"
        pids = set(self.cg.pids(app.cg))
        if keep["audio"] and pids & signals.get("audio", set()):
            return "audio"
        if keep["microphone"] and pids & signals.get("mic", set()):
            return "microphone"
        if keep["camera"] and uses_camera(pids):
            return "camera"
        if keep["screenShare"] and pids & signals.get("share", set()):
            return "screenShare"
        if keep["clipboard"] and self.clipboard_owner == app.cg:
            return "clipboard"
        if keep.get("serving", True):
            now = self.clock()
            served = signals.get("serving", {})
            clients = set()
            for p in pids:
                clients |= served.get(p, set())
            if (clients - pids
                    or any(comm_of(p) in SERVING_COMMS for p in pids)
                    or any(holds_tun(p) for p in pids)):
                app.serving_until = now + SERVING_HOLD_S
            if app.serving_until > now:
                return "serving"
        if keep["downloads"] and not app.napping:
            rx = sum(signals.get("rx", {}).get(p, 0) for p in pids)
            wb = sum(io_write_bytes(p) for p in pids)
            now = self.clock()
            busy = False
            if app.io_t is not None and now > app.io_t:
                dt = now - app.io_t
                limit = self.cfg["downloadKBps"] * 1024.0
                if app.rx_last is not None and (rx - app.rx_last) / dt > limit:
                    busy = True
                if app.wb_last is not None and (wb - app.wb_last) / dt > limit * 4:
                    busy = True
            app.rx_last, app.wb_last, app.io_t = rx, wb, now
            if busy:
                return "downloads"
        return ""

    def gather_signals(self, candidates):
        if not candidates:
            return {}
        keep = self.cfg["keepAwake"]
        signals = {}
        if keep["audio"]:
            signals["audio"] = pulse_pids("sink-inputs")
        if keep["microphone"]:
            signals["mic"] = pulse_pids("source-outputs")
        if keep["screenShare"]:
            signals["share"] = screenshare_pids()
        if keep["downloads"]:
            signals["rx"] = tcp_rx_by_pid()
        if keep.get("serving", True):
            signals["serving"] = serving_pids()
        return signals

    def evaluate(self):
        now = self.clock()
        wall = self.wall()
        self.reload_config_if_changed()
        with self.lock:
            active = self.cfg["enabled"] and wall >= self.paused_until
            if not active:
                for app in list(self.apps.values()):
                    if app.napping:
                        self.thaw(app, "paused" if self.cfg["enabled"] else "off")
                    app.reason = "paused" if self.cfg["enabled"] else "off"
                return
            hidden = [a for a in self.apps.values() if not a.visible]
            signals = self.gather_signals(hidden)
            base = self.cfg["napAfterMinutes"] * 60.0
            if now - self.last_power_read >= 30:
                self.last_power_read = now
                self.power = smart.read_power(POWER_ROOT)
            for app in hidden:
                if self.cfg["smart"]:
                    app.wait_s, app.factors = smart.smart_wait(
                        base, self.habits.get(app.key), app.bg_rate,
                        self.power[0], self.power[1], self.focus)
                else:
                    app.wait_s, app.factors = base, []
                wait = app.wait_s
                reason = self.keep_awake_reason(app, signals)
                if app.woken_until > now and not reason:
                    reason = "woken"
                app.reason = reason
                if reason:
                    if app.napping:
                        self.thaw(app, reason)
                    continue
                if app.napping:
                    continue
                due = app.hidden_since is not None and now - app.hidden_since >= wait
                if due or app.forced_until > now:
                    app.forced_until = 0.0
                    self.freeze(app)
            for app in self.apps.values():
                if app.visible:
                    app.reason = "visible"

    def account_cpu(self):
        """Tracks each hidden app's background CPU rate while it's awake and
        credits the difference while it naps."""
        now = self.clock()
        with self.lock:
            for app in self.apps.values():
                usage = self.cg.cpu_usec(app.cg)
                if usage is None:
                    continue
                if app.cpu_last is not None and app.cpu_last_t is not None and now > app.cpu_last_t:
                    dt = now - app.cpu_last_t
                    used = max(0, usage - app.cpu_last) / 1e6
                    if app.napping:
                        app.nap_cpu_used += used
                        if app.bg_rate:
                            saved = max(0.0, app.bg_rate * dt - used)
                            app.saved_s += saved
                            self._add_saved(saved)
                    elif not app.visible:
                        rate = used / dt
                        app.bg_rate = rate if app.bg_rate is None else app.bg_rate * 0.8 + rate * 0.2
                app.cpu_last, app.cpu_last_t = usage, now

    def breathe(self):
        """Thaws every napping app briefly so it answers Hyprland's ping."""
        now = self.clock()
        if now < self.next_breath:
            return
        with self.lock:
            napping = [a for a in self.apps.values() if a.napping]
        scale = 2.0 if now < self.breathe_backoff_until else 1.0
        self.next_breath = now + self.breathe_interval()
        if not napping:
            return
        for app in napping:
            self.cg.set_frozen(app.cg, False, app.ident)
        self.stop.wait(self.cfg["breatheMs"] * scale / 1000.0)
        with self.lock:
            for app in napping:
                # Its record entry stays in place for the whole breath.
                if app.napping and self.apps.get(app.cg) is app:
                    self.cg.set_frozen(app.cg, True, app.ident)

    # ---------------- events

    def on_event(self, line):
        name, _, data = line.partition(">>")
        if name in ("workspace", "workspacev2", "focusedmon", "focusedmonv2", "activespecial",
                    "activespecialv2", "movewindow", "movewindowv2", "openwindow", "closewindow",
                    "activewindow", "activewindowv2", "pin", "monitoradded", "monitoraddedv2",
                    "monitorremoved", "monitorremovedv2", "changefloatingmode", "moveworkspace",
                    "moveworkspacev2", "renameworkspace", "destroyworkspace", "destroyworkspacev2"):
            if name == "openwindow" and ",hyprland-dialog," in "," + data + ",":
                # Hyprland's "not responding" dialog: some app missed its
                # pings. Wake everything and breathe longer for a while.
                self.breathe_backoff_until = self.clock() + 600
                self.thaw_all("anr dialog")
                log("not-responding dialog seen; breathing longer for 10 minutes")
            if name in ("workspace", "workspacev2", "focusedmon", "focusedmonv2", "activespecial",
                        "activespecialv2", "movewindow", "movewindowv2", "pin", "moveworkspace",
                        "moveworkspacev2", "activewindowv2"):
                # Wake whatever just came on screen from here, without
                # waiting for the main loop (which may be mid-breath).
                try:
                    self.refresh_windows()
                except Exception as exc:  # never let the event thread die
                    log("refresh failed:", exc)
            self.dirty.set()

    def watch_clipboard(self):
        """Marks the unit that owns the clipboard: the app focused when it changed."""
        while not self.stop.is_set():
            try:
                proc = subprocess.Popen(
                    ["wl-paste", "--watch", "sh", "-c", "cat >/dev/null; echo changed"],
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            except OSError:
                return
            try:
                while not self.stop.is_set():
                    ready, _, _ = select.select([proc.stdout], [], [], 1.0)
                    if not ready:
                        if proc.poll() is not None:
                            break
                        continue
                    line = proc.stdout.readline()
                    if not line:
                        break
                    active = self.hypr.json("activewindow")
                    owner = None
                    if isinstance(active, dict) and active.get("pid"):
                        owner = Cgroups.unit_path(self.cg.cgroup_of(active.get("pid")))
                    self.clipboard_owner = owner
            finally:
                if proc.poll() is None:
                    proc.terminate()
            self.stop.wait(2.0)

    # ---------------- control

    def reload_config_if_changed(self):
        mtime = self._mtime(CONFIG_PATH)
        if mtime != self.cfg_mtime:
            self.cfg_mtime = mtime
            self.cfg = load_config()

    def update_config(self, mutate):
        cfg = load_config()
        mutate(cfg)
        cfg = sanitize_config(cfg)
        save_config(cfg)
        self.cfg = cfg
        self.cfg_mtime = self._mtime(CONFIG_PATH)

    def instances(self):
        """Number the apps that share a name, so two Folios read Folio 1 and
        Folio 2. Order is by workspace, then by unit, so numbers stay put."""
        groups = {}
        for app in self.apps.values():
            groups.setdefault(app.name.lower(), []).append(app)
        out = {}
        for same in groups.values():
            same.sort(key=lambda a: (min([w["wsId"] for w in a.wins] or [1 << 30]), a.unit))
            for i, app in enumerate(same):
                out[app.unit] = (i + 1, len(same))
        return out

    def find_all(self, key):
        """Apps a selector names: a unit id, NAME, NAME#N (its number),
        NAME@WS or @WS (by workspace). Names match the class too."""
        key = str(key or "").strip()
        if not key:
            return []
        for app in self.apps.values():
            if key in (app.unit, app.cg):
                return [app]
        name, num, ws = key, None, None
        m = re.match(r"^(.*?)(?:#(\d+))?(?:@(.+))?$", key)
        if m:
            name, num, ws = m.group(1), m.group(2), m.group(3)
        name = name.lower()
        numbers = self.instances()
        out = []
        for app in self.apps.values():
            if name and name != app.name.lower() and name not in [c.lower() for c in app.classes]:
                continue
            if num is not None and numbers.get(app.unit, (0, 0))[0] != int(num):
                continue
            if ws is not None and ws not in app.workspaces:
                continue
            out.append(app)
        out.sort(key=lambda a: numbers.get(a.unit, (0, 0)))
        return out

    def label(self, app, numbers=None):
        numbers = numbers if numbers is not None else self.instances()
        n, total = numbers.get(app.unit, (1, 1))
        return "%s#%d" % (app.name, n) if total > 1 else app.name

    def find(self, key):
        found = self.find_all(key)
        return found[0] if len(found) == 1 else None

    def handle(self, msg):
        reply = self._handle(msg)
        if reply.get("ok") and msg.get("cmd") not in ("ping", "status"):
            self.force_eval = True
            self.dirty.set()
        return reply

    def _handle(self, msg):
        cmd = msg.get("cmd")
        arg = msg.get("arg")
        now = self.clock()
        with self.lock:
            if cmd == "ping":
                return {"ok": True, "version": VERSION}
            if cmd == "status":
                return {"ok": True, "state": self.snapshot()}
            if cmd == "wake":
                if arg in (None, "", "all"):
                    for app in self.apps.values():
                        if app.napping:
                            self.thaw(app, "asked")
                        app.woken_until = now + self.cfg["napAfterMinutes"] * 60.0
                    return {"ok": True}
                found = self.find_all(arg)
                if not found:
                    return {"ok": False, "error": "no such app"}
                for app in found:
                    self.thaw(app, "asked")
                    app.woken_until = now + self.cfg["napAfterMinutes"] * 60.0
                    app.hidden_since = None if app.visible else now
                return {"ok": True, "apps": [self.label(a) for a in found]}
            if cmd == "nap":
                found = self.find_all(arg)
                if not found:
                    return {"ok": False, "error": "no such app"}
                hidden = [a for a in found if not a.visible]
                if not hidden:
                    return {"ok": False, "error": "on screen"}
                for app in hidden:
                    app.woken_until = 0.0
                    app.forced_until = now + 10
                self.dirty.set()
                return {"ok": True, "apps": [self.label(a) for a in hidden]}
            if cmd == "go":
                found = self.find_all(arg)
                if not found:
                    return {"ok": False, "error": "no such app"}
                if len(found) > 1:
                    return {"ok": False, "error": "which one? " + ", ".join(
                        "%s (workspace %s)" % (self.label(a), ", ".join(a.workspaces) or "?") for a in found)}
                app = found[0]
                wins = [w for w in app.wins if w["address"]]
                if not wins:
                    return {"ok": False, "error": "no window"}
                # Its hidden window first: that is the one being looked for.
                wins.sort(key=lambda w: w["visible"])
                return {"ok": True, "address": wins[0]["address"], "app": self.label(app)}
            if cmd in ("never", "allow"):
                klass = str(arg or "").strip()[:200]
                if not klass:
                    return {"ok": False, "error": "needs a window class"}

                def mutate(cfg):
                    lst = [x for x in cfg.get("neverNap", []) if str(x).lower() != klass.lower()]
                    if cmd == "never":
                        lst.append(klass)
                    cfg["neverNap"] = lst
                self.update_config(mutate)
                self.dirty.set()
                return {"ok": True}
            if cmd == "forget":
                key = str(arg or "").strip().lower()[:200]
                if key in ("", "all"):
                    self.habits.apps = {}
                else:
                    self.habits.forget(key)
                self.habits.save()
                self.force_eval = True
                self.dirty.set()
                return {"ok": True}
            if cmd == "pause":
                try:
                    minutes = float(arg)
                except (TypeError, ValueError):
                    minutes = 60.0
                minutes = max(1.0, min(24 * 60.0, minutes))
                self.paused_until = self.wall() + minutes * 60.0
                self.dirty.set()
                return {"ok": True}
            if cmd == "resume":
                self.paused_until = 0.0
                self.dirty.set()
                return {"ok": True}
            if cmd in ("enable", "disable"):
                self.update_config(lambda cfg: cfg.__setitem__("enabled", cmd == "enable"))
                self.paused_until = 0.0
                self.dirty.set()
                return {"ok": True}
            if cmd == "set":
                key = str((msg.get("key") or "")).strip()
                value = msg.get("value")
                if key == "napAfterMinutes":
                    self.update_config(lambda cfg: cfg.__setitem__("napAfterMinutes", value))
                elif key == "smart":
                    on = value if isinstance(value, bool) else str(value).lower() in ("1", "true", "on", "yes")
                    self.update_config(lambda cfg: cfg.__setitem__("smart", on))
                    self.force_eval = True
                elif key.startswith("keepAwake.") and key.split(".", 1)[1] in DEFAULT_CONFIG["keepAwake"]:
                    sub = key.split(".", 1)[1]
                    self.update_config(lambda cfg: cfg.setdefault("keepAwake", {}).__setitem__(sub, bool(value)))
                else:
                    return {"ok": False, "error": "unknown setting"}
                self.dirty.set()
                return {"ok": True}
        return {"ok": False, "error": "unknown command"}

    def serve_control(self):
        os.makedirs(RUNTIME_DIR, mode=0o700, exist_ok=True)
        try:
            os.unlink(CONTROL_PATH)
        except FileNotFoundError:
            pass
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old = os.umask(0o177)
        try:
            srv.bind(CONTROL_PATH)
        finally:
            os.umask(old)
        srv.listen(8)
        srv.settimeout(1.0)
        while not self.stop.is_set():
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(2.0)
                try:
                    data = b""
                    while not data.endswith(b"\n") and len(data) < 65536:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                    msg = json.loads(data.decode("utf-8", "replace") or "{}")
                    reply = self.handle(msg if isinstance(msg, dict) else {})
                except (OSError, ValueError) as exc:
                    reply = {"ok": False, "error": str(exc)[:200]}
                try:
                    conn.sendall((json.dumps(reply) + "\n").encode())
                except OSError:
                    pass
                if reply.get("ok"):
                    self.write_state(force=True)
        srv.close()
        try:
            os.unlink(CONTROL_PATH)
        except OSError:
            pass

    # ---------------- state for the panel

    def snapshot(self):
        """What the panel shows. Times are wall-clock epochs so the panel
        counts down on its own and the file only changes when something does."""
        wall = self.wall()
        # One fixed offset between the two clocks keeps every epoch below
        # identical from one snapshot to the next.
        offset = self.wall_offset
        wait = self.cfg["napAfterMinutes"] * 60.0
        never = self.cfg["neverNap"]
        apps = []
        numbers = self.instances()
        for app in self.apps.values():
            n, total = numbers.get(app.unit, (1, 1))
            if app.napping:
                status = "napping"
            elif app.visible:
                status = "visible"
            elif app.reason:
                status = "held"
            else:
                status = "waiting"
            nap_at = 0
            app_wait = app.wait_s if app.wait_s is not None else wait
            if status == "waiting" and app.hidden_since is not None:
                nap_at = int(round(offset + app.hidden_since + app_wait))
            napped_since = 0
            if app.napping and app.napped_since is not None:
                napped_since = int(round(offset + app.napped_since))
            apps.append({
                "id": app.unit,
                "name": app.name[:120],
                "klass": (app.classes[0] if app.classes else "")[:120],
                "windows": app.windows,
                "workspaces": app.workspaces[:12],
                "instance": n,
                "instances": total,
                "title": short_title(next((w["title"] for w in app.wins if not w["visible"]), app.titles[0] if app.titles else ""), app.classes + [app.name]),
                "status": status,
                "reason": app.reason if status == "held" else "",
                "napAt": nap_at,
                "nappedSince": napped_since,
                "savedSeconds": int(app.saved_s),
                "backgroundCpu": round((app.bg_rate or 0.0) * 100.0),
                "never": class_matches(app.name, never) or any(class_matches(c, never) for c in app.classes),
                "waitSeconds": int(round(app_wait)),
                "factors": list(app.factors)[:6] if status in ("waiting", "napping") else [],
            })
        order = {"napping": 0, "waiting": 1, "held": 2, "visible": 3}
        apps.sort(key=lambda a: (order.get(a["status"], 9), a["napAt"], a["name"].lower(), a["instance"]))
        self._roll_stats()
        return {
            "version": VERSION,
            "running": True,
            "enabled": self.cfg["enabled"],
            "pausedUntil": int(self.paused_until) if self.paused_until > wall else 0,
            "napAfterMinutes": self.cfg["napAfterMinutes"],
            "smart": self.cfg["smart"],
            "power": {"onBattery": bool(self.power[0]), "percent": self.power[1] if self.power[1] is not None else -1},
            "focus": bool(self.focus),
            "habits": self.habit_list(wait),
            "keepAwake": self.cfg["keepAwake"],
            "breatheEvery": round(self.breathe_interval(), 1),
            "breatheMs": self.cfg["breatheMs"],
            "napping": sum(1 for a in apps if a["status"] == "napping"),
            "todaySaved": int(self.stats["todaySaved"]),
            "todayNaps": int(self.stats.get("todayNaps", 0)),
            "totalSaved": int(self.stats["totalSaved"]),
            "hours": [int(round(x)) for x in self.stats["hours"]],
            "backgroundCpu": round(sum((a.bg_rate or 0.0) for a in self.apps.values() if not a.visible and not a.napping) * 100.0),
            "apps": apps[:64],
        }

    def habit_list(self, base):
        """The apps Nap knows best, for the Insights tab."""
        out = [smart.habit_summary(k, h, base) for k, h in self.habits.apps.items() if len(h.get("gaps") or []) >= 1]
        out.sort(key=lambda h: (-h["returns"], h["klass"]))
        names = {a.key: a.name for a in self.apps.values()}
        for h in out:
            h["name"] = names.get(h["klass"], h["klass"])[:120]
        return out[:8]

    def write_state(self, force=False):
        """Writes the panel's state when it changed (napAt and nappedSince
        are absolute, so a countdown alone changes nothing)."""
        now = self.clock()
        if not force and now - self.last_state_write < 1.0:
            return
        self.last_state_write = now
        with self.lock:
            snap = self.snapshot()
        text = json.dumps(snap, separators=(",", ":"), sort_keys=True)
        if not force and text == self.last_state_text:
            return
        self.last_state_text = text
        try:
            write_json_atomic(STATE_PATH, snap, mode=0o600)
        except OSError as exc:
            log("cannot write state:", exc)

    def write_stopped_state(self):
        try:
            write_json_atomic(STATE_PATH, {"version": VERSION, "running": False, "updatedAt": int(self.wall())})
        except OSError:
            pass

    # ---------------- main loop

    def recover(self):
        """Thaws anything an earlier napd froze but never got to thaw. What
        won't thaw yet is kept and retried with the rest."""
        self.frozen_by_us.update(thaw_record(self.cg))

    def run(self):
        os.makedirs(RUNTIME_DIR, mode=0o700, exist_ok=True)
        self.recover()
        if not self.hypr.available():
            log("Hyprland is not running; nothing to do")
            self.write_stopped_state()
            return 1
        self.read_options()
        threads = [
            threading.Thread(target=self.hypr.events, args=(self.on_event, self.stop), daemon=True),
            threading.Thread(target=self.serve_control, daemon=True),
            threading.Thread(target=self.watch_clipboard, daemon=True),
        ]
        for t in threads:
            t.start()
        self.refresh_windows()
        last_refresh = self.clock()
        last_good = self.clock()
        last_stats_save = self.clock()
        try:
            while not self.stop.is_set():
                now = self.clock()
                if self.dirty.is_set() or now - last_refresh >= 5.0:
                    self.dirty.clear()
                    if self.refresh_windows():
                        last_good = now
                    elif now - last_good > 30:
                        log("lost Hyprland; exiting so the service starts again with the new session")
                        return 1
                    last_refresh = now
                if self.force_eval or now - self.last_eval >= EVAL_EVERY:
                    self.force_eval = False
                    self.last_eval = now
                    self.account_cpu()
                    self.evaluate()
                if now - self.last_option_read >= 60:
                    self.last_option_read = now
                    self.read_options()
                self.retry_thaws()
                self.breathe()
                self.write_state()
                if now - last_stats_save >= 60:
                    last_stats_save = now
                    self.save_stats()
                    self.save_habits()
                self.dirty.wait(TICK)
        finally:
            self.stop.set()
            self.thaw_all("stop")
            self.save_stats()
            self.save_habits()
            self.write_stopped_state()
            # The record is removed only when every thaw was confirmed; what
            # is left is thawed by ExecStopPost or the next start.
            self.record_frozen()
        return 0


def thaw_recorded():
    """Last-resort thaw from the record file; the unit's ExecStopPost runs it."""
    left = thaw_record(Cgroups())
    if left:
        log("still frozen after recovery:", ", ".join(sorted(left)))
    try:
        write_json_atomic(STATE_PATH, {"version": VERSION, "running": False, "updatedAt": int(time.time())})
    except OSError:
        pass
    return 0


def main(argv):
    if len(argv) > 1 and argv[1] == "--thaw-recorded":
        return thaw_recorded()
    if len(argv) > 1 and argv[1] == "--version":
        print(VERSION)
        return 0
    daemon = Napd()

    def stop(_sig, _frame):
        daemon.stop.set()
        daemon.dirty.set()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGHUP, stop)
    return daemon.run()


if __name__ == "__main__":
    sys.exit(main(sys.argv))
