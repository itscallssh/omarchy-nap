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
import errno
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
import away  # noqa: E402
import energy  # noqa: E402
import terminals  # noqa: E402

VERSION = "1.5.3"

HOME = os.path.expanduser("~")
CONFIG_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(HOME, ".config"), "omarchy", "nap")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
STATE_HOME = os.environ.get("XDG_STATE_HOME") or os.path.join(HOME, ".local", "state")
STATS_PATH = os.path.join(STATE_HOME, "omarchy-nap", "stats.json")
HABITS_PATH = os.path.join(STATE_HOME, "omarchy-nap", "habits.json")
POWER_ROOT = os.environ.get("NAP_POWER_ROOT", "/sys/class/power_supply")
POWERCAP_ROOT = os.environ.get("NAP_POWERCAP_ROOT", "/sys/class/powercap")
MEMINFO_PATH = os.environ.get("NAP_MEMINFO", "/proc/meminfo")
PSI_MEMORY_PATH = os.environ.get("NAP_PSI_MEMORY", "/proc/pressure/memory")
RUNTIME_DIR = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid(), "omarchy-nap")
STATE_PATH = os.path.join(RUNTIME_DIR, "state.json")
FROZEN_RECORD = os.path.join(RUNTIME_DIR, "frozen")
CONTROL_PATH = os.path.join(RUNTIME_DIR, "control.sock")
CGROUP_ROOT = os.environ.get("NAP_CGROUP_ROOT", "/sys/fs/cgroup")

# The keep-awake list every version before 1.5 shipped. Terminals and
# editors were on it; 1.5 moves them to the smart terminal rule instead.
LEGACY_NEVER_NAP = [
    "Alacritty", "kitty", "com.mitchellh.ghostty", "foot", "footclient",
    "org.wezfurlong.wezterm", "xterm", "konsole", "org.gnome.Ptyxis",
    "code", "code-oss", "Code", "cursor", "Cursor", "dev.zed.Zed", "zed",
    "jetbrains-*", "nvim", "neovide",
    "steam", "com.obsproject.Studio", "obs",
    "org.kde.kdenlive", "blender", "virt-manager", "VirtualBox*",
]
LEGACY_TERMINALS = LEGACY_NEVER_NAP[:19]
CONFIG_VERSION = 2

DEFAULT_CONFIG = {
    "configVersion": CONFIG_VERSION,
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
    "neverNap": [
        "steam", "com.obsproject.Studio", "obs",
        "org.kde.kdenlive", "blender", "virt-manager", "VirtualBox*",
    ],
    # Away mode: while the screen is locked, covered by the screensaver or
    # dark, every app naps after awayAfterSeconds; after awayIdleSeconds
    # without input, apps that are off screen do. See bin/away.py.
    "away": True,
    "awayAfterSeconds": 60,
    "awayIdleSeconds": 120,
    # Terminals and editors nap only when nothing in them is working: no
    # agent, build, foreground job, server, CPU or output. See bin/terminals.py.
    "smartTerminals": True,
    "terminals": [
        "Alacritty", "kitty", "com.mitchellh.ghostty", "foot", "footclient",
        "org.codeberg.dnkl.foot", "org.wezfurlong.wezterm", "wezterm", "xterm", "konsole",
        "org.kde.konsole", "org.gnome.Ptyxis", "org.gnome.Console", "gnome-terminal-server",
        "com.raggesilver.BlackBox", "Tilix", "com.gexperts.Tilix", "st", "st-256color",
        "org.omarchy.*", "TUI.*",
        "code", "code-oss", "Code", "codium", "VSCodium", "cursor", "Cursor", "dev.zed.Zed",
        "zed", "jetbrains-*", "nvim", "neovide", "emacs", "Emacs",
    ],
    "terminalCpuPercent": 2,
    "terminalQuietSeconds": 60,
    # Messengers doze instead of sleeping: frozen, but thawed for a short
    # breath every second, longer while they have work, so messages,
    # notifications and call rings arrive on time.
    "messengerTier": True,
    "messengers": [
        "org.telegram.desktop", "TelegramDesktop", "telegram-desktop", "discord", "vesktop",
        "WebCord", "Slack", "signal", "Signal", "signal-desktop", "Element", "element-desktop",
        "whatsapp*", "com.rtosta.zapzap", "ZapZap", "teams-for-linux", "Caprine", "ferdium",
        "Beeper", "Session", "org.gnome.Fractal", "im.nheko.Nheko", "nheko", "im.dino.Dino",
        "org.gajim.Gajim", "Zulip", "Mattermost", "Rocket.Chat", "Wire", "Threema", "Revolt",
        "*web.whatsapp.com_*", "*app.slack.com_*", "*discord.com_*", "*web.telegram.org_*",
        "*teams.microsoft.com_*", "*teams.live.com_*", "*chat.google.com_*",
        "*messages.google.com_*", "*messenger.com_*", "*app.element.io_*",
        "*web.signal.org_*", "*app.zulip.com_*", "*chat.zulip.org_*",
    ],
    "messengerBreatheEvery": 1.0,
    "messengerBreatheMs": 200,
    # Hand memory of long naps back to the system: "pressure" only when it
    # runs short, "always", or "off". See Napd.reclaim().
    "reclaim": "pressure",
    "reclaimAfterMinutes": 30,
}

# Never frozen, whatever the user's lists say: the old screensaver window
# (Omarchy 3's "alacritty --class Screensaver") and 1Password, which
# omarchy-system-lock locks with "1password --lock" the moment the screen
# locks: a frozen 1Password would miss it.
PROTECTED_CLASSES = ["screensaver", "1password", "org.omarchy.screensaver"]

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
    return tcp_tables()[0]


def tcp_tables():
    """(serving, listening): serving_pids()'s map, and every pid with a
    listening TCP socket, from one ss run."""
    try:
        out = subprocess.run(["ss", "-HtanpO"], capture_output=True, timeout=3.0, check=False)
    except (OSError, subprocess.SubprocessError):
        return {}, set()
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
    listening = set()
    for pids in listeners.values():
        listening |= pids
    return serving, listening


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
    # Omarchy 4's screensaver (/usr/lib/omarchy-screensaver/omarchy-screensaver,
    # cut to 15 characters) and Omarchy 3's text effects; 1Password must
    # answer omarchy-system-lock's "1password --lock".
    "omarchy-screens", "tte", "1password",
}

UNIT_RE = re.compile(r"^app-.+\.(scope|service)$")
# Any unit of the user's app.slice. Helper units only: a browser that moved its
# own main process into app-org.chromium.Chromium-PID.scope leaves its zygote and
# renderers in the unit it started from (omarchy-browser-prewarm.service).
ANY_UNIT_RE = re.compile(r"^[A-Za-z0-9:_.\\@-]+\.(scope|service)$")
OWN_UNITS = ("omarchy-nap.service",)
# The process that hands a new window to a running Chromium (omarchy-cmd-browser-handoff).
HANDOFF_COMMS = ("socat",)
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


def json_safe(value, depth=0):
    """A copy that json can always write back: no NaN or infinity, bounded
    nesting. Keys Nap doesn't know are kept for the user, but only like this."""
    if depth > 8:
        return None
    if isinstance(value, float):
        return value if value == value and value not in (float("inf"), float("-inf")) else None
    if isinstance(value, dict):
        return {str(k)[:200]: json_safe(v, depth + 1) for k, v in list(value.items())[:200]}
    if isinstance(value, list):
        return [json_safe(v, depth + 1) for v in value[:500]]
    if isinstance(value, str):
        return value[:4000]
    return value


def sanitize_config(raw):
    cfg = deep_merge(DEFAULT_CONFIG, json_safe(raw) if isinstance(raw, dict) else {})
    cfg["enabled"] = bool(cfg.get("enabled", True))
    cfg["smart"] = bool(cfg.get("smart", True))
    cfg["napAfterMinutes"] = clamp(cfg.get("napAfterMinutes"), 1, 240, 5)
    cfg["breatheMs"] = int(clamp(cfg.get("breatheMs"), 100, 2000, 250))
    cfg["downloadKBps"] = clamp(cfg.get("downloadKBps"), 10, 100000, 150)
    keep = cfg.get("keepAwake") if isinstance(cfg.get("keepAwake"), dict) else {}
    cfg["keepAwake"] = {k: bool(keep.get(k, v)) for k, v in DEFAULT_CONFIG["keepAwake"].items()}
    for key in ("neverNap", "terminals", "messengers"):
        lst = cfg.get(key)
        if not isinstance(lst, list):
            lst = list(DEFAULT_CONFIG[key])
        cfg[key] = [str(x)[:200] for x in lst if isinstance(x, (str, int)) and not isinstance(x, bool)][:500]
    for key in ("away", "smartTerminals", "messengerTier"):
        cfg[key] = bool(cfg.get(key, DEFAULT_CONFIG[key]))
    cfg["awayAfterSeconds"] = int(clamp(cfg.get("awayAfterSeconds"), 10, 3600, 60))
    cfg["awayIdleSeconds"] = int(clamp(cfg.get("awayIdleSeconds"), 30, 3600, 120))
    cfg["terminalCpuPercent"] = clamp(cfg.get("terminalCpuPercent"), 0.5, 100, 2)
    cfg["terminalQuietSeconds"] = int(clamp(cfg.get("terminalQuietSeconds"), 10, 3600, 60))
    cfg["messengerBreatheEvery"] = clamp(cfg.get("messengerBreatheEvery"), 0.5, 3.0, 1.0)
    cfg["messengerBreatheMs"] = int(clamp(cfg.get("messengerBreatheMs"), 50, 1000, 200))
    if cfg.get("reclaim") not in ("off", "pressure", "always"):
        cfg["reclaim"] = "pressure"
    cfg["reclaimAfterMinutes"] = int(clamp(cfg.get("reclaimAfterMinutes"), 5, 1440, 30))
    try:
        cfg["configVersion"] = int(cfg.get("configVersion") or CONFIG_VERSION)
    except (TypeError, ValueError):
        cfg["configVersion"] = CONFIG_VERSION
    return cfg


def migrate_config(raw):
    """Moves a config from before 1.5 to the smart terminal rule, once.
    Its terminals and editors came from the old default keep-awake list,
    so they leave it only when that whole list is still there (the user
    may have added to it, and those additions stay). A list the user cut
    down is theirs and is left exactly as it is. Returns (config, changed)."""
    if not isinstance(raw, dict):
        return raw, False
    try:
        version = int(raw.get("configVersion") or 1)
    except (TypeError, ValueError):
        version = 1
    if version >= CONFIG_VERSION:
        return raw, False
    out = dict(raw)
    never = raw.get("neverNap")
    if isinstance(never, list) and all(isinstance(x, str) for x in never):
        if set(LEGACY_NEVER_NAP) <= set(never):
            drop = set(LEGACY_TERMINALS)
            out["neverNap"] = [x for x in never if x not in drop]
    out["configVersion"] = CONFIG_VERSION
    return out, True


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
    if isinstance(raw, dict):
        migrated, changed = migrate_config(raw)
        if changed:
            try:
                backup = CONFIG_PATH + ".pre-1.5"
                if not os.path.exists(backup):
                    with open(backup, "w", encoding="utf-8") as fh:
                        json.dump(raw, fh, indent=2)
                        fh.write("\n")
                save_config(sanitize_config(migrated))
                log("config moved to 1.5: terminals and editors now nap only when idle")
            except OSError as exc:
                log("cannot save the migrated config:", exc)
            raw = migrated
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
            with open(os.path.join(PROC_ROOT, "%d" % int(pid), "cgroup"), "r") as fh:
                for line in fh:
                    if line.startswith("0::"):
                        return line[3:].strip()
        except (OSError, ValueError):
            pass
        return None

    @staticmethod
    def unit_path(cg, helpers=False):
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
        if j < len(parts) and (UNIT_RE.match(parts[j]) or
                               (helpers and ANY_UNIT_RE.match(parts[j]) and parts[j] not in OWN_UNITS)):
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

    # Outcomes of a recovery attempt. Only THAWED, GONE and IDLE are proof
    # that nothing of ours is left frozen; anything else keeps its record.
    THAWED, GONE, IDLE, PENDING, UNVERIFIED = "thawed", "gone", "idle", "pending", "unverified"
    _GONE_ERRNOS = (errno.ENOENT, errno.ENOTDIR)

    def _open_dir(self, cg):
        """(fd, None), or (None, outcome): GONE only when the path provably
        holds no cgroup (ENOENT/ENOTDIR; cgroup v2 can't rename one, so our
        instance can't be elsewhere). Any other failure is PENDING."""
        try:
            return os.open(os.path.join(self.root, cg.lstrip("/")),
                           os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC), None
        except OSError as exc:
            if exc.errno in self._GONE_ERRNOS:
                return None, self.GONE
            log("cannot open %s: %s" % (cg, exc))
            return None, self.PENDING

    def open_bound(self, cg, ident):
        """(fd, None) when the open directory handle is the instance `ident`
        names, else (None, outcome): GONE when the path is empty or holds
        another inode, PENDING when that can't be checked. Every later read or
        write of its control files goes through this handle (openat), so a
        unit recreated at the same path never receives a freeze or thaw meant
        for the old one."""
        if ident is None:
            return None, self.PENDING
        fd, outcome = self._open_dir(cg)
        if fd is None:
            return None, outcome
        try:
            ino = os.fstat(fd).st_ino
        except OSError as exc:
            os.close(fd)
            log("cannot stat %s: %s" % (cg, exc))
            return None, self.PENDING
        if ino != ident:
            os.close(fd)
            return None, self.GONE
        return fd, None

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

    def _thaw_fd(self, dfd, cg):
        """Thaws through an open handle and reads the result back: THAWED,
        GONE (the cgroup was removed under the handle) or PENDING."""
        try:
            self._write_at(dfd, "cgroup.freeze", "0")
        except OSError as exc:
            if exc.errno in self._GONE_ERRNOS:
                return self.GONE
            log("cannot thaw %s: %s" % (cg, exc))
        try:
            value = self._read_at(dfd, "cgroup.freeze")
        except OSError as exc:
            if exc.errno in self._GONE_ERRNOS:
                return self.GONE
            log("cannot read back %s: %s" % (cg, exc))
            return self.PENDING
        return self.THAWED if value == "0" else self.PENDING

    def thaw_bound(self, cg, ident):
        """Thaws the instance `ident` names. THAWED or GONE are proof that
        nothing of ours is frozen there; PENDING means keep the record."""
        dfd, outcome = self.open_bound(cg, ident)
        if dfd is None:
            return outcome
        try:
            return self._thaw_fd(dfd, cg)
        finally:
            os.close(dfd)

    def thaw_checked(self, cg, ident):
        return self.thaw_bound(cg, ident) in (self.THAWED, self.GONE)

    def set_frozen(self, cg, frozen, ident):
        """Freezes or thaws exactly the instance `ident` names. False, and
        nothing written, when that instance can't be confirmed."""
        dfd, _outcome = self.open_bound(cg, ident)
        if dfd is None:
            log("not %s %s: not confirmed as the same instance" % ("freezing" if frozen else "thawing", cg))
            return False
        try:
            self._write_at(dfd, "cgroup.freeze", "1" if frozen else "0")
            return True
        except OSError as exc:
            log("cannot %s %s: %s" % ("freeze" if frozen else "thaw", cg, exc))
            return False
        finally:
            os.close(dfd)

    UNSUPPORTED = "unsupported"

    def reclaim_bound(self, cg, ident, nbytes):
        """Asks the kernel to reclaim up to `nbytes` from exactly the instance
        `ident` names (memory.reclaim, Linux 5.19+), through the bound handle.
        Returns the bytes memory.current fell by, 0 when nothing could be
        confirmed, or UNSUPPORTED when the cgroup has no memory.reclaim."""
        dfd, _outcome = self.open_bound(cg, ident)
        if dfd is None:
            return 0
        try:
            def current():
                try:
                    return int(self._read_at(dfd, "memory.current"))
                except (OSError, ValueError):
                    return None
            before = current()
            if before is None:
                return self.UNSUPPORTED
            try:
                self._write_at(dfd, "memory.reclaim", "%d" % max(4096, int(nbytes)))
            except OSError as exc:
                if exc.errno in (errno.ENOENT, errno.EACCES, errno.EPERM, errno.EINVAL):
                    return self.UNSUPPORTED
                # EAGAIN: the kernel reclaimed less than asked. That is fine;
                # what it did reclaim shows in memory.current.
                if exc.errno != errno.EAGAIN:
                    log("cannot reclaim from %s: %s" % (cg, exc))
                    return 0
            after = current()
            if after is None:
                return 0
            return max(0, before - after)
        finally:
            os.close(dfd)

    def memory_stat(self, cg):
        """{key: bytes} from memory.stat (anon, file, ...), {} when absent."""
        out = {}
        try:
            with open(self.fs(cg, "memory.stat")) as fh:
                for line in fh:
                    k, _, v = line.partition(" ")
                    if v.strip().isdigit():
                        out[k] = int(v)
        except OSError:
            pass
        return out

    def thaw_legacy(self, cg, since=None, force=False):
        """Recovery for a record line from before 1.4.1, which names only a
        path. Nothing in such a line (nor the record's mtime, which covers
        every line at once) can show which instance it meant, so a frozen
        cgroup there is never thawed on its own. Outcomes:
          GONE        nothing is at the path any more;
          IDLE        the cgroup there isn't frozen, so nothing waits on us;
          UNVERIFIED  it is frozen: kept, surfaced, and thawed only by the
                      user's explicit `nap recover --legacy` (force);
          THAWED      force was given and the thaw was read back;
          PENDING     a check or write failed; kept and retried.
        `since` is kept in the record for the user's information only. The
        check and the write share one handle."""
        fd, outcome = self._open_dir(cg)
        if fd is None:
            return outcome
        try:
            try:
                frozen = self._read_at(fd, "cgroup.freeze")
            except OSError as exc:
                if exc.errno in self._GONE_ERRNOS:
                    return self.GONE
                log("cannot check legacy %s: %s" % (cg, exc))
                return self.PENDING
            if frozen == "0":
                return self.IDLE
            if frozen != "1":
                return self.PENDING
            if not force:
                return self.UNVERIFIED
            result = self._thaw_fd(fd, cg)
            if result == self.THAWED:
                log("thawed", cg, "from a legacy record, as asked")
            return result
        finally:
            os.close(fd)


PROC_ROOT = os.environ.get("NAP_PROC", "/proc")


def children_map():
    """{ppid: [pid, ...]} for every process, read once per pass."""
    kids = {}
    try:
        names = os.listdir(PROC_ROOT)
    except OSError:
        return kids
    for name in names:
        if not name.isdigit():
            continue
        try:
            with open(os.path.join(PROC_ROOT, name, "stat")) as fh:
                stat = fh.read()
            ppid = int(stat[stat.rindex(")") + 2:].split()[1])
        except (OSError, ValueError, IndexError):
            continue
        kids.setdefault(ppid, []).append(int(name))
    return kids


def descendants(roots, kids, limit=4096):
    out, todo = set(), list(roots)
    while todo and len(out) < limit:
        pid = todo.pop()
        if pid in out:
            continue
        out.add(pid)
        todo.extend(kids.get(pid, ()))
    return out


def exe_of(pid):
    try:
        return os.readlink(os.path.join(PROC_ROOT, str(pid), "exe"))
    except OSError:
        return ""


def exe_dir(pid):
    return os.path.dirname(exe_of(pid))


# Directories every program shares: a program there is matched by its own path.
SHARED_BIN_DIRS = ("/usr/bin", "/bin", "/usr/sbin", "/sbin", "/usr/local/bin")


def same_program(exes, pid):
    """Whether pid runs one of the programs in `exes`, or ships with one: a
    browser's crash handler sits beside the browser in its own directory."""
    exe = exe_of(pid)
    if not exe:
        return False
    if exe in exes:
        return True
    d = os.path.dirname(exe)
    return d not in SHARED_BIN_DIRS and any(os.path.dirname(e) == d for e in exes)


def singleton_owner(cmdline):
    """The pid of the browser a handoff talks to: Chromium's SingletonLock,
    beside the socket, links to "<host>-<pid>"."""
    m = re.search(r"UNIX-CONNECT:(\S*SingletonSocket)", cmdline)
    if not m:
        return None
    try:
        target = os.readlink(os.path.join(os.path.dirname(m.group(1)), "SingletonLock"))
        return int(target.rsplit("-", 1)[1])
    except (OSError, ValueError, IndexError):
        return None


def singleton_app(exes):
    """Chromium and Electron apps answer a second launch over a socket, so a
    frozen one makes the launch wait. They ship chrome_crashpad_handler."""
    return any(os.path.dirname(e) not in SHARED_BIN_DIRS and
               os.path.exists(os.path.join(os.path.dirname(e), "chrome_crashpad_handler")) for e in exes)


def cmdline_of(pid):
    try:
        with open(os.path.join(PROC_ROOT, str(pid), "cmdline"), "rb") as fh:
            return fh.read(4096).replace(b"\0", b" ").decode("utf-8", "replace")
    except OSError:
        return ""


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


# Hyprland replies and event lines past these sizes are treated as broken,
# so one huge reply or a flood can't stall the daemon that does the thawing.
MAX_REPLY_BYTES = 8 * 1024 * 1024
MAX_EVENT_LINE = 64 * 1024
EVENT_REFRESH_GAP = 0.1  # seconds between snapshots an event burst can cause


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
            size = 0
            while True:
                data = s.recv(65536)
                if not data:
                    break
                size += len(data)
                if size > MAX_REPLY_BYTES:
                    raise ValueError("reply to %r is larger than %d bytes" % (command, MAX_REPLY_BYTES))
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
                skipping = False  # inside an over-long line, until its newline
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
                        if skipping:
                            skipping = False
                            continue
                        if len(line) > MAX_EVENT_LINE:
                            continue
                        on_line(line.decode("utf-8", "replace"))
                    if len(buf) > MAX_EVENT_LINE:
                        # A line this long is not a real event: drop it and
                        # whatever follows until its newline.
                        buf = b""
                        skipping = True
            except OSError:
                pass
            finally:
                s.close()
            stop.wait(1.0)


def visible_workspaces(monitors):
    visible = set()
    for mon in monitors if isinstance(monitors, list) else []:
        if not isinstance(mon, dict) or mon.get("disabled"):
            continue
        for key in ("activeWorkspace", "specialWorkspace"):
            ws = mon.get(key)
            if not isinstance(ws, dict):
                continue
            # Normal workspaces have an id; special ones (quake console,
            # scratchpad) only have a name/address such as
            # "special:qconsole". Compare whatever each one exposes.
            ws_id = ws.get("id")
            if isinstance(ws_id, int) and not isinstance(ws_id, bool) and ws_id:
                visible.add(ws_id)
            for field in ("name", "address"):
                value = ws.get(field)
                if isinstance(value, (str, int)) and not isinstance(value, bool) and value:
                    visible.add(str(value))
    return visible


def window_visible(client, visible):
    if not isinstance(client, dict):
        return False
    if client.get("pinned") is True:
        return True
    ws = client.get("workspace")
    if not isinstance(ws, dict):
        return False
    ws_id = ws.get("id")
    if isinstance(ws_id, int) and not isinstance(ws_id, bool) and ws_id in visible:
        return True
    for field in ("name", "address"):
        value = ws.get(field)
        if isinstance(value, (str, int)) and not isinstance(value, bool) and value and str(value) in visible:
            return True
    return False


SPECIAL_LABELS = {"qconsole": "Console", "scratchpad": "Scratchpad", "magic": "Magic"}


def special_name(ws):
    """"qconsole" for a window on special:qconsole, else "". Hyprland 0.57
    gives special workspaces no id, only name and address; older ones a
    negative id and the name."""
    if not isinstance(ws, dict):
        return ""
    for field in ("name", "address"):
        value = ws.get(field)
        if isinstance(value, str) and value.startswith("special:"):
            return value[len("special:"):] or "special"
    if ws.get("type") == "special":
        return "special"
    try:
        if int(ws.get("id", 0)) < 0 and str(ws.get("name", "")) in ("", "special"):
            return "special"
    except (TypeError, ValueError):
        pass
    return ""


def workspace_label(name):
    """What a person calls a workspace: "3", "Console", "Scratchpad"."""
    name = str(name or "")
    if name.startswith("special:"):
        key = name[len("special:"):]
        return SPECIAL_LABELS.get(key, key[:1].upper() + key[1:] if key else "Special")
    return name


def workspace_matches(selector, names):
    """@3, @qconsole, @special:qconsole, @console and @Scratchpad all work."""
    sel = str(selector or "").strip().lower()
    if not sel:
        return False
    for raw in names:
        n = str(raw).lower()
        if sel == n:
            return True
        if n.startswith("special:"):
            key = n[len("special:"):]
            if sel in (key, "special:" + key, workspace_label(raw).lower()):
                return True
    return False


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


def web_app_name(cls):
    """Chromium web apps get classes like chrome-x.com__-Default or
    brave-app.slack.com__client-Profile_1: show the site, x.com or
    app.slack.com. The full class still works as a selector."""
    m = re.match(r"^(?:chrome|chromium|brave|msedge|vivaldi)-([^_]+?)__.*$", cls or "")
    if not m:
        return cls
    host = re.sub(r"^www\.", "", m.group(1))
    return host or cls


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


class RecordError(Exception):
    """The recovery record exists but couldn't be read; nothing may be
    written over it until it can."""


class Record:
    """The recovery record, in three parts that are all written back:
      bound   {path: inode}  "path<TAB>inode", written by 1.4.1 and later;
      legacy  {path: since}  a bare path from 1.4.0 or earlier, kept as
                             "path<TAB>legacy@<time>" (since = when the old
                             record was last written, None if unknown);
      other   [line]         anything else, kept verbatim and surfaced: it is
                             never acted on, and never silently dropped.
    """

    def __init__(self, bound=None, legacy=None, other=None):
        self.bound = dict(bound or {})
        self.legacy = dict(legacy or {})
        self.other = list(other or [])

    @classmethod
    def load(cls, path=None):
        path = path or FROZEN_RECORD
        rec = cls()
        try:
            mtime = os.stat(path).st_mtime
            with open(path) as fh:
                lines = fh.read().splitlines()
        except FileNotFoundError:
            return rec
        except (OSError, UnicodeDecodeError) as exc:
            raise RecordError(str(exc))
        for raw in lines:
            line = raw.strip()
            if not line:
                continue
            cg, tab, rest = line.partition("\t")
            if cg and Cgroups.unit_path(cg, helpers=True) == cg:
                if rest.isdigit():
                    rec.bound[cg] = int(rest)
                    continue
                if not tab:
                    rec.legacy[cg] = mtime
                    continue
                if rest.startswith(LEGACY_TAG):
                    try:
                        rec.legacy[cg] = float(rest[len(LEGACY_TAG):])
                    except ValueError:
                        rec.legacy[cg] = None
                    continue
            rec.other.append(line)
        return rec

    def empty(self):
        return not (self.bound or self.legacy or self.other)

    def save(self, path=None):
        """Atomic and synced; removes the file when empty. False on failure."""
        path = path or FROZEN_RECORD
        try:
            if self.empty():
                try:
                    os.unlink(path)
                except FileNotFoundError:
                    pass
                return True
            os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w") as fh:
                for cg in sorted(self.bound):
                    fh.write("%s\t%d\n" % (cg, self.bound[cg]))
                for cg in sorted(self.legacy):
                    if cg in self.bound:
                        continue
                    since = self.legacy[cg]
                    fh.write("%s\t%s%s\n" % (cg, LEGACY_TAG, "?" if since is None else "%.6f" % since))
                for line in self.other:
                    fh.write(line + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
            return True
        except OSError as exc:
            log("cannot write the recovery record:", exc)
            return False

    def problems(self):
        """What to show the user: every line not yet proven settled."""
        out = []
        for cg in sorted(self.bound):
            out.append({"path": cg, "kind": "pending"})
        for cg in sorted(self.legacy):
            if cg not in self.bound:
                out.append({"path": cg, "kind": "legacy"})
        for line in self.other:
            out.append({"path": line[:200], "kind": "unreadable"})
        return out


def read_record(path=None, legacy=None):
    """{path: inode} of the bound entries (legacy ones go into `legacy`)."""
    rec = Record.load(path)
    if legacy is not None:
        legacy.update(rec.legacy)
    return rec.bound


def write_record(entries, path=None, legacy=None):
    """Replaces the bound entries and keeps every other line in the file
    (legacy and unreadable ones) unless `legacy` gives the new legacy set.
    False when the record can't be read or written, so nothing is lost."""
    try:
        rec = Record.load(path)
    except RecordError as exc:
        log("not rewriting the recovery record, it can't be read:", exc)
        return False
    rec.bound = dict(entries)
    if legacy is not None:
        rec.legacy = dict(legacy)
    return rec.save(path)


def recover_record(cg, force_legacy=False, drop_unreadable=False):
    """Works through the whole record. A line leaves it only on proof
    (THAWED, GONE or IDLE); everything else stays. Returns (bound entries
    still pending, report) where report lists what still needs attention,
    with an "error" when the record couldn't be read or written."""
    try:
        rec = Record.load()
    except RecordError as exc:
        log("cannot read the recovery record, leaving it as it is:", exc)
        return {}, {"error": "record unreadable: %s" % exc, "items": [], "loaded": False}
    done = (Cgroups.THAWED, Cgroups.GONE, Cgroups.IDLE)
    unverified = set()
    for path, ident in list(rec.bound.items()):
        if cg.thaw_bound(path, ident) in done:
            del rec.bound[path]
    for path, since in list(rec.legacy.items()):
        if path in rec.bound:
            continue
        result = cg.thaw_legacy(path, since, force=force_legacy)
        if result in done:
            del rec.legacy[path]
        elif result == Cgroups.UNVERIFIED:
            unverified.add(path)
    if drop_unreadable and rec.other:
        # Only on the user's explicit request: these lines name nothing Nap
        # could ever have frozen, so there is nothing to thaw for them.
        log("dropping %d unreadable record line(s) as asked" % len(rec.other))
        rec.other = []
    report = {"items": rec.problems(), "loaded": True}
    for item in report["items"]:
        if item["path"] in unverified:
            item["kind"] = "unverified"
    if not rec.save():
        report["error"] = "record could not be rewritten"
    for item in report["items"]:
        log("recovery: %s %s" % (item["kind"], item["path"]))
    return dict(rec.bound), report


TERMINAL_REASONS = ("agent", "job", "build", "busy", "shared", "serving")

# Settings `nap set` and the panel may change, with their type. Numbers are
# clamped by sanitize_config.
SETTABLE = {
    "away": bool, "awayAfterSeconds": float, "awayIdleSeconds": float,
    "smartTerminals": bool, "terminalCpuPercent": float, "terminalQuietSeconds": float,
    "messengerTier": bool, "reclaim": str, "reclaimAfterMinutes": float,
}


def thaw_record(cg):
    """Back-compatible wrapper: the bound entries still pending."""
    return recover_record(cg)[0]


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
        self.extra = {}          # helper cgroups holding this app's own processes: {cg: ident}
        self.shared = ""         # a helper unit that also holds other programs: never napped
        self.unconfirmed = 0     # ticks the kernel hasn't confirmed the freeze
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
        self.hidden_by_away = False  # it went off screen because the screen was covered
        self.away_nap = False    # this nap started because the user was away
        self.tier = ""           # "doze" for a messenger
        self.doze_open = False   # mid-breath
        self.doze_next = 0.0     # next breath (monotonic)
        self.doze_close = 0.0    # end of the breath under way
        self.doze_start = 0.0
        self.doze_cpu0 = None
        self.doze_bucket = 2.0   # seconds of stretch left (see Napd.doze_tick)
        self.doze_bucket_t = 0.0
        self.activity = None     # terminals.Activity for a smart terminal
        self.holder = ""         # what keeps a terminal awake, for the panel
        self.holder_comm = ""
        self.nap_mem = None      # memory.current when the nap began
        self.reclaimed = 0       # bytes handed back during this nap
        self.reclaim_at = 0.0

    @property
    def key(self):
        return (self.classes[0] if self.classes else self.name).lower()

    @property
    def name(self):
        if self.classes:
            return web_app_name(self.classes[0])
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
        # Set by events that change what is on screen; one thread turns any
        # burst of them into one snapshot at a time, off the event thread.
        self.event_refresh = threading.Event()
        # False until a snapshot of the desktop succeeds, and again whenever
        # one fails: then nothing is frozen and what napped is woken, since
        # the old map of what is on screen can't be trusted.
        self.view_ok = False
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
        self.known_pids = None   # pids seen by watch_launches, to look only at new ones
        # Every cgroup we asked to freeze and have not seen thawed, by ident.
        # It is written to the recovery record before each freeze.
        self.frozen_by_us = {}
        # What the recovery record still holds that isn't proven settled.
        self.recovery = {"items": []}
        self.record_synced = False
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
        self.away = away.AwayState()
        self.idle_watcher = None
        self.hyprlock_checked = -1e9
        self.hyprlock = False
        self.audio_event_at = -1e9
        self.doze_eval_at = -1e9
        self.last_reclaim_pass = -1e9
        self.reclaim_supported = None
        self.meter = energy.Meter(powercap=POWERCAP_ROOT, supply=POWER_ROOT,
                                  state=self.stats.get("meter"))
        self.last_meter = -1e9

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
        for key in ("awaySavedToday", "awaySavedTotal", "ramFreedToday", "ramFreedTotal",
                    "energyToday", "energyTotal", "batteryJToday", "batteryJTotal"):
            value = stats.get(key)
            stats[key] = float(value) if isinstance(value, (int, float)) and value >= 0 else 0.0
        stats["awayNapsToday"] = int(stats.get("awayNapsToday") or 0) if isinstance(stats.get("awayNapsToday"), int) else 0
        return stats

    def _roll_stats(self):
        today = time.strftime("%Y-%m-%d")
        if self.stats["day"] != today:
            self.stats["day"] = today
            self.stats["todaySaved"] = 0.0
            self.stats["todayNaps"] = 0
            for key in ("awaySavedToday", "ramFreedToday", "energyToday", "batteryJToday"):
                self.stats[key] = 0.0
            self.stats["awayNapsToday"] = 0
        hour = int(self.wall() // 3600)
        shift = hour - int(self.stats.get("hourStamp", hour))
        if shift > 0:
            hours = self.stats["hours"]
            shift = min(shift, 24)
            self.stats["hours"] = hours[shift:] + [0.0] * shift
            self.stats["hourStamp"] = hour

    def _add_saved(self, seconds, app=None):
        if seconds <= 0:
            return
        self._roll_stats()
        self.stats["todaySaved"] += seconds
        self.stats["totalSaved"] += seconds
        self.stats["hours"][-1] += seconds
        if app is not None and app.away_nap:
            self.stats["awaySavedToday"] += seconds
            self.stats["awaySavedTotal"] += seconds
        # What the saved CPU time is worth in energy, at this machine's
        # measured (or, until measured, a typical) cost of a busy core.
        joules = seconds * self.meter.watts_per_core()
        self.stats["energyToday"] += joules
        self.stats["energyTotal"] += joules
        if self.power[0]:
            self.stats["batteryJToday"] += joules
            self.stats["batteryJTotal"] += joules

    def save_habits(self):
        try:
            self.habits.save()
        except OSError as exc:
            log("could not save habits:", exc)

    def save_stats(self):
        self.stats["meter"] = self.meter.to_state()
        try:
            write_json_atomic(STATS_PATH, self.stats)
        except OSError as exc:
            log("cannot save stats:", exc)

    def reconcile_record(self):
        """Until the record has been read once, memory is not the whole
        truth: an unreadable record at startup may hold entries we never
        saw. The first successful read merges every bound entry into
        frozen_by_us (they are then thawed and retried like any other), and
        only after that may the record be rewritten. False while it can't
        be read, so nothing writes over it."""
        if getattr(self, "record_synced", False):
            return True
        try:
            rec = Record.load()
        except RecordError as exc:
            log("recovery record still unreadable, not rewriting it:", exc)
            return False
        for path, ident in rec.bound.items():
            if path not in self.frozen_by_us:
                self.frozen_by_us[path] = ident
                log("recovery: picked up", path, "from the record")
        self.record_synced = True
        return True

    def record_frozen(self):
        if not self.reconcile_record():
            return False
        return write_record(dict(self.frozen_by_us))

    # ---------------- freezing

    def find_helpers(self, app, roots, kids, primaries):
        """The other cgroups that run this app's own processes. Chromium moves
        its main process into a scope of its own but leaves its zygote and
        renderers where it started, so freezing only the window's unit would
        leave the tabs running. A helper unit counts only when everything in
        it is this app's: its process tree, or the same program (a crash
        handler that was reparented). Anything else marks the app shared, and
        a shared app is never napped rather than napped halfway."""
        tree = descendants(roots, kids)
        home = {exe_of(p) for p in roots} - {""}
        found, shared = {}, ""
        for pid in tree:
            cg = Cgroups.unit_path(self.cg.cgroup_of(pid), helpers=True)
            if not cg or cg == app.cg or cg in found:
                continue
            if cg in primaries:
                shared = cg.rsplit("/", 1)[-1]
                continue
            ok = True
            for other in self.cg.pids(cg):
                if other in tree or other == self.my_pid:
                    ok = ok and other != self.my_pid
                    continue
                if not home or not same_program(home, other):
                    ok = False
                    break
            ident = self.cg.ident(cg)
            if ok and ident is not None:
                found[cg] = ident
            else:
                shared = cg.rsplit("/", 1)[-1]
        if app.napping and (set(found) != set(app.extra) or shared):
            # Its processes moved: wake it and let it nap again as it is now.
            self.thaw(app, "helpers changed")
        app.extra = found
        app.shared = shared[:120]

    LAUNCH_HOLD = 20.0

    def watch_launches(self):
        """A napping browser can't take a new window: the launcher's handoff
        (socat to its SingletonSocket) or a second copy of the browser waits
        on it. Any new process of that kind wakes the app at once, so the
        handoff answers well inside its 2 s timeout."""
        with self.lock:
            napping = [a for a in self.apps.values() if a.napping]
        try:
            pids = {int(n) for n in os.listdir(PROC_ROOT) if n.isdigit()}
        except OSError:
            return
        fresh = pids - self.known_pids if self.known_pids is not None else set()
        self.known_pids = pids
        if not napping or not fresh:
            return
        handoff, targets = False, set()
        for p in fresh:
            if comm_of(p) not in HANDOFF_COMMS:
                continue
            line = cmdline_of(p)
            if "SingletonSocket" not in line:
                continue
            handoff = True
            owner = singleton_owner(line)
            if owner:
                targets.add(owner)
        now = self.clock()
        with self.lock:
            for app in napping:
                if not app.napping:
                    continue
                group = set(self.group_pids(app))
                home = {exe_of(p) for p in app.window_pids} - {""}
                if not home or not singleton_app(home):
                    continue
                twin = any(p not in group and exe_of(p) in home for p in fresh)
                if handoff and targets:
                    handoff_here = bool(targets & app.window_pids)
                else:
                    handoff_here = handoff
                if handoff_here or twin:
                    self.thaw(app, "launch")
                    app.woken_until = now + self.LAUNCH_HOLD
                    self.force_eval = True
                    self.dirty.set()

    def verify_naps(self):
        """The kernel's word, not ours: a nap counts only once every cgroup
        of the app reports frozen."""
        with self.lock:
            for app in self.apps.values():
                if not app.napping or app.doze_open:
                    app.unconfirmed = 0
                    continue
                if self.group_frozen(app):
                    app.unconfirmed = 0
                else:
                    app.unconfirmed += 1
                    if app.unconfirmed == 3:
                        log("freeze not confirmed for", app.name, app.unit)

    def group(self, app):
        return [(app.cg, app.ident)] + sorted(app.extra.items())

    def group_pids(self, app):
        out = []
        for cg, _ in self.group(app):
            out.extend(self.cg.pids(cg))
        return out

    def group_cpu(self, app):
        total, any_ = 0, False
        for cg, _ in self.group(app):
            v = self.cg.cpu_usec(cg)
            if v is not None:
                total += v
                any_ = True
        return total if any_ else None

    def set_group(self, app, frozen):
        ok = True
        for cg, ident in self.group(app):
            ok = self.cg.set_frozen(cg, frozen, ident) and ok
        return ok

    def group_frozen(self, app):
        return all(self.cg.frozen(cg) for cg, _ in self.group(app))

    def unit_is_safe(self, app):
        if any(class_matches(c, PROTECTED_CLASSES) for c in app.classes):
            return False, "protected"
        if app.shared:
            return False, "split"
        pids = self.group_pids(app)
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
        if not self.view_ok:
            # What is on screen isn't known right now; never freeze on a guess.
            app.reason = "unsure"
            return False
        ok, why = self.unit_is_safe(app)
        if not ok:
            app.reason = why
            return False
        group = self.group(app)
        for cg, ident in group:
            if ident is None or self.cg.ident(cg) != ident:
                app.reason = "error"
                return False
        # Write-ahead: the recovery record names every cgroup before any is
        # frozen, so a crash at any point leaves a way to thaw them all.
        before = dict(self.frozen_by_us)
        for cg, ident in group:
            self.frozen_by_us[cg] = ident
        if not self.record_frozen():
            self.frozen_by_us = before
            app.reason = "error"
            return False
        done = []
        for cg, ident in group:
            if not self.cg.set_frozen(cg, True, ident):
                # All or nothing: half a frozen app is the bug this prevents.
                # release() keeps the record line of any thaw it can't confirm.
                for g_cg, g_ident in group:
                    self.release(g_cg, g_ident)
                app.reason = "error"
                return False
            done.append((cg, ident))
        app.unconfirmed = 0
        app.napping = True
        app.napped_since = self.clock()
        app.nap_cpu_used = 0.0
        app.tier = "doze" if self.is_messenger(app) else ""
        app.doze_open = False
        app.doze_next = app.napped_since + self.doze_interval() if app.tier else 0.0
        app.nap_mem = {cg: self.cg.memory(cg) for cg, _ in self.group(app)}
        app.reclaimed = 0
        app.reclaim_at = 0.0
        self.stats["todayNaps"] = int(self.stats.get("todayNaps", 0)) + 1
        if app.away_nap:
            self.stats.setdefault("awayNapsToday", 0)
            self.stats["awayNapsToday"] = int(self.stats.get("awayNapsToday", 0)) + 1
        else:
            # Naps the user's absence caused say nothing about their habits.
            self.habits.napped(app.key)
        log("napping", app.name, app.unit, "(dozing)" if app.tier else "", "(away)" if app.away_nap else "")
        return True

    def thaw(self, app, why=""):
        if not app.napping:
            return
        for cg, ident in self.group(app):
            self.release(cg, ident)
        app.napping = False
        app.napped_since = None
        app.doze_open = False
        app.away_nap = False
        app.tier = ""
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
            napping = {cg for a in self.apps.values() if a.napping for cg, _ in self.group(a)}
            for cg, ident in list(self.frozen_by_us.items()):
                if cg not in napping:
                    self.release(cg, ident)
            stuck = [cg for cg in self.frozen_by_us if cg not in napping]
            rec = getattr(self, "recovery", {})
            if stuck or rec.get("items") or rec.get("error"):
                self.recheck_record()

    def recheck_record(self):
        """Retries what the record still holds beyond our own freezes:
        legacy lines and anything unreadable. Proof removes a line, nothing
        else does; what is left is surfaced in the state file."""
        if not self.reconcile_record():
            self.recovery = {"error": "record unreadable", "items": []}
            return
        try:
            rec = Record.load()
        except RecordError as exc:
            self.recovery = {"error": "record unreadable: %s" % exc, "items": []}
            return
        changed = False
        unverified = set()
        for path, since in list(rec.legacy.items()):
            if path in rec.bound:
                continue
            result = self.cg.thaw_legacy(path, since)
            if result in (Cgroups.THAWED, Cgroups.GONE, Cgroups.IDLE):
                del rec.legacy[path]
                changed = True
            elif result == Cgroups.UNVERIFIED:
                unverified.add(path)
        rec.bound = dict(self.frozen_by_us)
        napping = {cg for a in self.apps.values() if a.napping for cg, _ in self.group(a)}
        report = {"items": [i for i in rec.problems()
                            if not (i["kind"] == "pending" and i["path"] in napping)]}
        if changed and not rec.save():
            report["error"] = "record could not be rewritten"
        self.set_recovery(report, unverified)

    def set_recovery(self, report, unverified=()):
        for item in report.get("items", []):
            if item["path"] in unverified:
                item["kind"] = "unverified"
        self.recovery = report

    def thaw_all(self, why="stop"):
        with self.lock:
            for app in list(self.apps.values()):
                if app.napping:
                    self.thaw(app, why)
            self.retry_thaws()

    # ---------------- reading the desktop

    def refresh_windows(self):
        with self.refresh_lock:
            ok = False
            try:
                ok = bool(self._refresh_windows())
            finally:
                if ok:
                    self.view_ok = True
                else:
                    self.view_lost()
            return ok

    def view_lost(self):
        """A snapshot failed: the map of what is on screen is stale. Wake
        everything Nap froze and freeze nothing until a snapshot works."""
        first = self.view_ok
        self.view_ok = False
        self.force_eval = True
        with self.lock:
            for app in list(self.apps.values()):
                if app.napping:
                    self.thaw(app, "unsure")
                app.reason = "unsure"
        if first:
            log("couldn't read the desktop from Hyprland; woke what napped until it answers again")

    def _refresh_windows(self):
        clients = self.hypr.json("clients")
        monitors = self.hypr.json("monitors")
        active = self.hypr.json("activewindow")
        if isinstance(active, dict):
            fs = active.get("fullscreen")
            self.focus = bool(fs) and fs not in (0, "0", False)
        else:
            self.focus = False
        if not isinstance(clients, list) or not isinstance(monitors, list):
            return False
        now = self.clock()
        self.read_screen(monitors, clients, now)
        covered = self.cfg["away"] and self.away.covered
        vis_ids = visible_workspaces([m for m in monitors if isinstance(m, dict)])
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
            ws = client.get("workspace")
            ws = ws if isinstance(ws, dict) else {}
            special = special_name(ws)
            if special:
                name = ("special:" + special)[:40]
            else:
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
                                      "special": special[:40],
                                      "title": str(client.get("title") or "")[:200], "visible": on})

        kids = children_map() if seen else {}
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
                self.find_helpers(app, entry["pids"], kids, seen)
                app.wins = entry["wins"]
                app.seen = now
                was_visible = app.visible
                # A covered screen (locked, screensaver, display off) shows
                # nothing: every window counts as off screen.
                app.visible = entry["visible"] and not covered
                if app.visible:
                    # Coming back from a covered screen isn't the user
                    # returning to this app, so it teaches smart mode nothing.
                    learn = not app.hidden_by_away
                    if not was_visible and app.hidden_since is not None and learn:
                        self.habits.came_back(app.key, now - app.hidden_since)
                    if app.napping:
                        if app.napped_since is not None and learn and not app.away_nap:
                            self.habits.woke_after(app.key, now - app.napped_since)
                        self.thaw(app, "on screen")
                    app.hidden_since = None
                    app.hidden_by_away = False
                elif was_visible or app.hidden_since is None:
                    app.hidden_since = now
                    app.hidden_by_away = bool(covered and entry["visible"])
            for unit in list(self.apps):
                if unit not in seen:
                    app = self.apps[unit]
                    # No windows left: the app closed them or exited. Never
                    # leave a windowless unit frozen.
                    if app.napping:
                        self.thaw(app, "no windows")
                    del self.apps[unit]
        return True

    def read_screen(self, monitors, clients, now):
        """Feeds the away state from what Hyprland reports: lock, screensaver
        and DPMS. Layers are read only when away mode is on."""
        if not self.cfg["away"]:
            if self.away.update(now, screen={}, idle=False):
                self.force_eval = True
            return
        layers = self.hypr.json("layers")
        lock_known = any(isinstance(m, dict) and isinstance(m.get("solitaryBlockedBy"), list) for m in monitors)
        if not lock_known and now - self.hyprlock_checked >= 2.0:
            # A Hyprland without solitaryBlockedBy: Omarchy 3's hyprlock.
            self.hyprlock_checked = now
            self.hyprlock = away.hyprlock_running()
        screen = away.screen_state(monitors, layers, clients, hyprlock=self.hyprlock and not lock_known)
        idle = self.idle_watcher.idle if self.idle_watcher is not None else False
        if self.away.update(now, screen=screen, idle=idle):
            log("away:", self.away.why or "back")
            self.force_eval = True

    def covered_poll(self):
        w = self.idle_watcher
        if w is not None and w.status == "ok":
            return TICK if w.idle else 0.1
        return 0.25

    def on_idle(self, idle):
        """From the Wayland idle watcher's thread."""
        self.dirty.set()
        self.force_eval = True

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

    def matches(self, app, patterns):
        return class_matches(app.name, patterns) or any(class_matches(c, patterns) for c in app.classes)

    def is_terminal(self, app):
        return self.matches(app, self.cfg["terminals"])

    def never_by(self, app):
        """The window class that put an app on keep-awake when it isn't the
        app's own: a viewer opened from a file manager shares its unit, so
        the whole unit stays awake for it. Empty when the app itself matches."""
        never = self.cfg["neverNap"]
        if class_matches(app.name, never):
            return ""
        for c in app.classes:
            if c.lower() != app.name.lower() and class_matches(c, never):
                return c[:40]
        return ""

    def is_messenger(self, app):
        return bool(self.cfg["messengerTier"]) and self.matches(app, self.cfg["messengers"])

    def terminal_reason(self, app, pids, signals, now):
        """Why a terminal or editor must stay awake, or "" when it is truly
        idle and has been for terminalQuietSeconds. See bin/terminals.py."""
        procs = terminals.table(pids)
        reason, pid = terminals.holders(procs, app.window_pids, signals.get("listen", ()))
        if not reason:
            servers = terminals.mux_servers(procs)
            if servers and servers & signals.get("muxClients", {}).get(app.cg, set()):
                reason = "shared"
        if app.activity is None:
            app.activity = terminals.Activity()
        wchar = sum(r.get("wchar", 0) for p, r in procs.items() if p not in app.window_pids)
        app.activity.feed(now, self.group_cpu(app), wchar, self.cfg["terminalCpuPercent"])
        if not reason and app.activity.quiet_for(now) < self.cfg["terminalQuietSeconds"] and not app.napping:
            reason = "busy"
        app.holder = reason
        if reason and pid is not None:
            app.holder_comm = procs.get(pid, {}).get("comm", "")[:40]
        return reason

    def keep_awake_reason(self, app, signals):
        keep = self.cfg["keepAwake"]
        if self.matches(app, self.cfg["neverNap"]):
            return "never"
        pids = set(self.group_pids(app))
        if self.is_terminal(app):
            if not self.cfg["smartTerminals"]:
                return "terminal"
            why = self.terminal_reason(app, pids, signals, self.clock())
            if why:
                return why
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
        if keep.get("serving", True) or any(self.is_terminal(a) for a in candidates):
            signals["serving"], signals["listen"] = tcp_tables()
        if self.cfg["smartTerminals"]:
            # A multiplexer server one terminal holds and another's client
            # attaches to: freezing the first would hang the second.
            clients_by_unit = {}
            for a in self.apps.values():
                if self.is_terminal(a):
                    clients_by_unit[a.cg] = terminals.mux_clients(terminals.table(self.cg.pids(a.cg)))
            shared = {}
            for cg in clients_by_unit:
                others = set()
                for other, names in clients_by_unit.items():
                    if other != cg:
                        others |= names
                shared[cg] = others
            signals["muxClients"] = shared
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
            if not self.view_ok:
                for app in list(self.apps.values()):
                    if app.napping:
                        self.thaw(app, "unsure")
                    app.reason = "unsure"
                return
            hidden = [a for a in self.apps.values() if not a.visible]
            signals = self.gather_signals(hidden)
            base = self.cfg["napAfterMinutes"] * 60.0
            if now - self.last_power_read >= 30:
                self.last_power_read = now
                self.power = smart.read_power(POWER_ROOT)
            away_on = self.cfg["away"] and self.away.away
            away_wait = float(self.cfg["awayAfterSeconds"])
            away_since = self.away.since if self.away.since is not None else now
            for app in hidden:
                if self.cfg["smart"]:
                    app.wait_s, app.factors = smart.smart_wait(
                        base, self.habits.get(app.key), app.bg_rate,
                        self.power[0], self.power[1], self.focus)
                else:
                    app.wait_s, app.factors = base, []
                if away_on and away_wait < app.wait_s:
                    # Away: the short wait, counted from when the user left
                    # (or from when the app went off screen, if later).
                    start = max(app.hidden_since if app.hidden_since is not None else now, away_since)
                    app.wait_s = min(app.wait_s, max(0.0, start - (app.hidden_since or start)) + away_wait)
                    app.factors = ["away"] + [f for f in app.factors if f != "away"][:5]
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
                    forced = app.forced_until > now
                    app.forced_until = 0.0
                    base_due = app.hidden_since is not None and now - app.hidden_since >= (
                        smart.smart_wait(base, self.habits.get(app.key), app.bg_rate, self.power[0],
                                         self.power[1], self.focus)[0] if self.cfg["smart"] else base)
                    app.away_nap = bool(away_on and not forced and not base_due)
                    if not self.freeze(app):
                        app.away_nap = False
            for app in self.apps.values():
                if app.visible:
                    app.reason = "visible"

    def account_cpu(self):
        """Tracks each hidden app's background CPU rate while it's awake and
        credits the difference while it naps."""
        now = self.clock()
        with self.lock:
            for app in self.apps.values():
                usage = self.group_cpu(app)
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
                            self._add_saved(saved, app)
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
            napping = [a for a in self.apps.values() if a.napping and a.tier != "doze"]
        scale = 2.0 if now < self.breathe_backoff_until else 1.0
        self.next_breath = now + self.breathe_interval()
        if not napping:
            return
        for app in napping:
            self.set_group(app, False)
        self.stop.wait(self.cfg["breatheMs"] * scale / 1000.0)
        with self.lock:
            for app in napping:
                # Its record entry stays in place for the whole breath.
                if app.napping and self.apps.get(app.cg) is app:
                    self.set_group(app, True)

    # ---------------- dozing (the messenger tier)
    #
    # A dozing app is frozen like any napping one, but breathes every
    # messengerBreatheEvery seconds (1 s) for messengerBreatheMs (200 ms):
    # a message that lands while it is frozen waits in the kernel's socket
    # buffer and is handled within a second. A breath in which the app kept
    # busy (it used over half of it) is stretched in 250 ms steps, up to 2 s,
    # so decrypting and showing a notification or starting a ring finishes
    # at once, and an evaluation is asked for so a call's audio stream is
    # seen and holds it awake. The stretch comes from a bucket of 2 s that
    # refills at 0.1 s a second: a burst gets all of it, an app that is busy
    # all the time gets little more than its plain breaths. Nothing here
    # blocks the main loop.

    DOZE_STEP = 0.25
    DOZE_MAX_EXTRA = 2.0
    DOZE_REFILL = 0.1

    def doze_interval(self):
        every = float(self.cfg.get("messengerBreatheEvery", 1.0))
        return max(0.5, min(every, self.breathe_interval()))

    def doze_tick(self):
        """Opens and closes dozing apps' breaths that are due. Returns
        seconds until the next one is due (None when nothing dozes)."""
        now = self.clock()
        soonest = None
        breath = self.cfg.get("messengerBreatheMs", 200) / 1000.0
        if now < self.breathe_backoff_until:
            breath *= 2.0
        with self.lock:
            for app in list(self.apps.values()):
                if not app.napping or app.tier != "doze":
                    continue
                if not app.doze_open and now >= app.doze_next:
                    if app.doze_bucket_t:
                        app.doze_bucket = min(self.DOZE_MAX_EXTRA,
                                              app.doze_bucket + (now - app.doze_bucket_t) * self.DOZE_REFILL)
                    app.doze_bucket_t = now
                    app.doze_cpu0 = self.group_cpu(app)
                    if self.set_group(app, False):
                        app.doze_open = True
                        app.doze_start = now
                        app.doze_close = now + breath
                    else:
                        app.doze_next = now + self.doze_interval()
                elif app.doze_open and now >= app.doze_close:
                    used = None
                    usage = self.group_cpu(app)
                    if usage is not None and app.doze_cpu0 is not None:
                        used = (usage - app.doze_cpu0) / 1e6
                    span = max(1e-3, now - app.doze_start)
                    extra = now - app.doze_start - breath
                    if used is not None and used > 0.5 * span and extra < self.DOZE_MAX_EXTRA \
                            and app.doze_bucket >= self.DOZE_STEP:
                        # Still working: let it finish.
                        app.doze_bucket -= self.DOZE_STEP
                        app.doze_close = now + self.DOZE_STEP
                        if now - self.doze_eval_at >= 2.0:
                            self.doze_eval_at = now
                            self.force_eval = True
                            self.dirty.set()
                    else:
                        if used is not None and used > 0.02 and now - self.doze_eval_at >= 2.0:
                            self.doze_eval_at = now
                            self.force_eval = True
                            self.dirty.set()
                        # Its record entry stayed in place for the breath.
                        self.set_group(app, True)
                        app.doze_open = False
                        app.doze_next = now + self.doze_interval()
                due = app.doze_close if app.doze_open else app.doze_next
                left = max(0.0, due - now)
                soonest = left if soonest is None else min(soonest, left)
        return soonest

    # ---------------- memory
    #
    # Apps asleep for reclaimAfterMinutes hand memory back through
    # memory.reclaim (Linux 5.19+), gently: at most a tenth of what they hold
    # or 256 MiB per step, one step per app every ten minutes, and never
    # below half of what they held when the nap began (or 64 MiB), so their
    # working set is still there when they wake. In "pressure" mode (the
    # default) only while memory runs short: under 15% available, or PSI
    # memory "some" over 10% in the last ten seconds. Napping apps are then
    # the first to give way, before the apps in use.

    RECLAIM_EVERY = 600.0
    RECLAIM_STEP_MAX = 256 << 20
    RECLAIM_FLOOR = 64 << 20

    @staticmethod
    def memory_pressure(meminfo=None, psi=None):
        meminfo = meminfo or MEMINFO_PATH
        psi = psi or PSI_MEMORY_PATH
        total = avail = None
        try:
            with open(meminfo) as fh:
                for line in fh:
                    if line.startswith("MemTotal:"):
                        total = int(line.split()[1])
                    elif line.startswith("MemAvailable:"):
                        avail = int(line.split()[1])
        except (OSError, ValueError, IndexError):
            pass
        if total and avail is not None and avail < total * 0.15:
            return True
        try:
            with open(psi) as fh:
                for line in fh:
                    if line.startswith("some "):
                        for part in line.split()[1:]:
                            if part.startswith("avg10=") and float(part[6:]) > 10.0:
                                return True
        except (OSError, ValueError):
            pass
        return False

    def reclaim(self, now=None):
        """One reclaim pass over long-napping apps. Returns bytes freed."""
        now = self.clock() if now is None else now
        mode = self.cfg.get("reclaim", "pressure")
        if mode == "off" or self.reclaim_supported is False:
            return 0
        after = self.cfg.get("reclaimAfterMinutes", 30) * 60.0
        with self.lock:
            due = [a for a in self.apps.values()
                   if a.napping and a.napped_since is not None and now - a.napped_since >= after
                   and now - a.reclaim_at >= self.RECLAIM_EVERY]
        if not due or (mode == "pressure" and not self.memory_pressure()):
            return 0
        freed_total = 0
        for app in due:
            with self.lock:
                if not app.napping or self.apps.get(app.cg) is not app:
                    continue
                app.reclaim_at = now
                # Every unit of the app: a browser's tabs live in its helper unit.
                freed = 0
                start = app.nap_mem if isinstance(app.nap_mem, dict) else {app.cg: app.nap_mem}
                for cg, ident in self.group(app):
                    current = self.cg.memory(cg)
                    if current is None:
                        continue
                    floor = max(self.RECLAIM_FLOOR, int((start.get(cg) or current) * 0.5))
                    room = current - floor
                    if room <= 0:
                        continue
                    step = min(self.RECLAIM_STEP_MAX, max(1 << 20, current // 10), room)
                    got = self.cg.reclaim_bound(cg, ident, step)
                    if got == Cgroups.UNSUPPORTED:
                        freed = got
                        break
                    freed += got or 0
            if freed == Cgroups.UNSUPPORTED:
                if self.reclaim_supported is None:
                    log("memory.reclaim isn't available here; not handing memory back")
                self.reclaim_supported = False
                return freed_total
            self.reclaim_supported = True
            if freed:
                app.reclaimed += freed
                freed_total += freed
                self._roll_stats()
                self.stats["ramFreedToday"] += freed
                self.stats["ramFreedTotal"] += freed
                log("handed back %d MiB from %s" % (freed >> 20, app.name))
        return freed_total

    def sample_energy(self, now):
        if now - self.last_meter >= 30.0:
            self.last_meter = now
            try:
                self.meter.sample(now)
            except Exception as exc:  # noqa: BLE001 - a bad sysfs file never stops napd
                log("energy reading failed:", exc)

    def watch_audio(self):
        """A new playback or recording stream (a call starting, a ring) gets
        an evaluation right away, so its app is held awake within a second
        rather than at the next five-second evaluation."""
        while not self.stop.is_set():
            try:
                proc = subprocess.Popen(["pactl", "subscribe"], stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL)
            except OSError:
                return
            try:
                while not self.stop.is_set():
                    ready, _, _ = select.select([proc.stdout], [], [], 1.0)
                    if not ready:
                        if proc.poll() is not None:
                            break
                        continue
                    line = proc.stdout.readline().decode("utf-8", "replace")
                    if not line:
                        break
                    if "'new'" in line and ("sink-input" in line or "source-output" in line):
                        now = self.clock()
                        if now - self.audio_event_at >= 1.0:
                            self.audio_event_at = now
                            self.force_eval = True
                            self.dirty.set()
            finally:
                if proc.poll() is None:
                    proc.terminate()
            self.stop.wait(5.0)

    def start_idle_watcher(self):
        if self.idle_watcher is not None:
            return
        self.idle_watcher = away.IdleWatcher(self.cfg["awayIdleSeconds"], self.on_idle)
        threading.Thread(target=self.idle_watcher.run, daemon=True).start()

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
                # Wake whatever just came on screen without waiting for the
                # main loop (which may be mid-breath). The refresher thread
                # does it, so a burst of events is one snapshot, not many.
                self.event_refresh.set()
            self.dirty.set()

    def refresh_on_events(self):
        while not self.stop.is_set():
            if not self.event_refresh.wait(1.0):
                continue
            self.event_refresh.clear()
            try:
                self.refresh_windows()
            except Exception as exc:  # never let this thread die
                log("refresh failed:", exc)
            self.stop.wait(EVENT_REFRESH_GAP)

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
            same.sort(key=lambda a: (min([self._ws_order(w) for w in a.wins] or [1 << 30]), a.unit))
            for i, app in enumerate(same):
                out[app.unit] = (i + 1, len(same))
        return out

    @staticmethod
    def _ws_order(win):
        """Normal workspaces by number; special ones (no id on Hyprland 0.57,
        a negative one before) and unknown ones after every numbered one."""
        if win.get("special"):
            return 1 << 29
        ws_id = win.get("wsId", 0)
        return ws_id if isinstance(ws_id, int) and ws_id > 0 else 1 << 29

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
            if ws is not None and not workspace_matches(ws, app.workspaces):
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
                reply = {"ok": True, "address": wins[0]["address"], "app": self.label(app)}
                if wins[0].get("special") and not wins[0]["visible"]:
                    # On a hidden special workspace (the Quake console, the
                    # scratchpad): the CLI shows it if focusing alone doesn't.
                    reply["special"] = wins[0]["special"]
                return reply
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
                elif key in SETTABLE:
                    if SETTABLE[key] is bool:
                        val = value if isinstance(value, bool) else str(value).lower() in ("1", "true", "on", "yes")
                    else:
                        val = value
                    if key == "reclaim" and val not in ("off", "pressure", "always"):
                        return {"ok": False, "error": "reclaim is off, pressure or always"}
                    if SETTABLE[key] is float and (isinstance(val, bool) or not isinstance(val, (int, float))):
                        try:
                            val = float(val)
                        except (TypeError, ValueError):
                            return {"ok": False, "error": "%s needs a number" % key}
                    self.update_config(lambda cfg: cfg.__setitem__(key, val))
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
                "neverBy": self.never_by(app),
                "confirmed": not (app.napping and app.unconfirmed >= 2),
                "helpers": [cg.rsplit("/", 1)[-1][:120] for cg in sorted(app.extra)][:6],
                "shared": app.shared,
                "waitSeconds": int(round(app_wait)),
                "factors": list(app.factors)[:6] if status in ("waiting", "napping") else [],
                "tier": app.tier if app.napping else ("doze" if self.is_messenger(app) else ""),
                "terminal": self.is_terminal(app),
                "holder": (app.holder_comm or "")[:40] if status == "held" and app.reason in TERMINAL_REASONS else "",
                "awayNap": bool(app.napping and app.away_nap),
                "reclaimed": int(app.reclaimed) if app.napping else 0,
                "workspaceLabels": [workspace_label(w)[:40] for w in app.workspaces[:12]],
            })
        order = {"napping": 0, "waiting": 1, "held": 2, "visible": 3}
        apps.sort(key=lambda a: (order.get(a["status"], 9), a["napAt"], a["name"].lower(), a["instance"]))
        self._roll_stats()
        return {
            "version": VERSION,
            "running": True,
            "recovery": self.recovery,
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
            "away": {
                "enabled": self.cfg["away"],
                "active": bool(self.cfg["away"] and self.away.away),
                "why": self.away.why if self.cfg["away"] else "",
                "since": int(round(offset + self.away.since)) if self.cfg["away"] and self.away.since is not None else 0,
                "afterSeconds": self.cfg["awayAfterSeconds"],
                "idleSeconds": self.cfg["awayIdleSeconds"],
                "idleSignal": self.idle_watcher.status if self.idle_watcher is not None else "off",
                "savedToday": int(self.stats.get("awaySavedToday", 0)),
                "savedTotal": int(self.stats.get("awaySavedTotal", 0)),
                "napsToday": int(self.stats.get("awayNapsToday", 0)),
            },
            "smartTerminals": self.cfg["smartTerminals"],
            "messengerTier": self.cfg["messengerTier"],
            "dozing": sum(1 for a in self.apps.values() if a.napping and a.tier == "doze"),
            "memory": {
                "reclaim": self.cfg["reclaim"],
                "supported": self.reclaim_supported,
                "freedToday": int(self.stats.get("ramFreedToday", 0)),
                "freedTotal": int(self.stats.get("ramFreedTotal", 0)),
                "freedNow": int(sum(a.reclaimed for a in self.apps.values() if a.napping)),
                "napping": int(sum((self.cg.memory(cg) or 0) for a in self.apps.values() if a.napping for cg, _ in self.group(a))),
            },
            "energy": self.energy_snapshot(),
            "apps": apps[:64],
        }

    def energy_snapshot(self):
        draw = self.meter.battery_draw()
        bat_j = float(self.stats.get("batteryJToday", 0.0))
        return {
            "source": self.meter.source(),            # rapl, battery or typical
            "wattsPerCore": round(self.meter.watts_per_core(), 2),
            "todayWh": round(float(self.stats.get("energyToday", 0.0)) / 3600.0, 3),
            "totalWh": round(float(self.stats.get("energyTotal", 0.0)) / 3600.0, 3),
            "batteryDrawW": round(draw, 2) if draw else 0,
            # Energy saved while on battery, at the measured battery draw.
            "batteryMinutesToday": round(energy.battery_minutes(bat_j, draw), 1),
            "estimate": True,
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
        left, report = recover_record(self.cg)
        self.frozen_by_us.update(left)
        # Only a record that was actually read lets memory speak for it.
        self.record_synced = report.get("loaded", False)
        self.set_recovery(report)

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
            threading.Thread(target=self.watch_audio, daemon=True),
            threading.Thread(target=self.refresh_on_events, daemon=True),
        ]
        self.start_idle_watcher()
        for t in threads:
            t.start()
        self.refresh_windows()
        last_refresh = self.clock()
        last_good = self.clock()
        last_stats_save = self.clock()
        try:
            while not self.stop.is_set():
                now = self.clock()
                # While the screen is covered, look often, so what is on
                # screen wakes the moment it unlocks: ten times a second once
                # someone is at the keyboard (typing the password), every half
                # second while nobody is.
                refresh_every = self.covered_poll() if (self.cfg["away"] and self.away.covered) else 5.0
                if self.dirty.is_set() or now - last_refresh >= refresh_every:
                    self.dirty.clear()
                    if self.refresh_windows():
                        last_good = now
                    elif now - last_good > 30:
                        log("lost Hyprland; exiting so the service starts again with the new session")
                        return 1
                    last_refresh = now if self.view_ok else now - refresh_every + 0.5
                if self.force_eval or now - self.last_eval >= EVAL_EVERY:
                    self.force_eval = False
                    self.last_eval = now
                    self.account_cpu()
                    self.evaluate()
                    self.verify_naps()
                if now - self.last_option_read >= 60:
                    self.last_option_read = now
                    self.read_options()
                self.retry_thaws()
                self.watch_launches()
                self.breathe()
                next_doze = self.doze_tick()
                if self.idle_watcher is not None:
                    self.idle_watcher.set_timeout(self.cfg["awayIdleSeconds"])
                self.sample_energy(now)
                if now - self.last_reclaim_pass >= 60:
                    self.last_reclaim_pass = now
                    self.reclaim(now)
                self.write_state()
                if now - last_stats_save >= 60:
                    last_stats_save = now
                    self.save_stats()
                    self.save_habits()
                wait = TICK if next_doze is None else max(0.01, min(TICK, next_doze))
                wait = min(wait, refresh_every)
                self.dirty.wait(wait)
        finally:
            self.stop.set()
            if self.idle_watcher is not None:
                self.idle_watcher.close()
            self.thaw_all("stop")
            self.save_stats()
            self.save_habits()
            self.write_stopped_state()
            # The record is removed only when every thaw was confirmed; what
            # is left is thawed by ExecStopPost or the next start.
            self.record_frozen()
        return 0


def thaw_recorded(argv=(), cg=None):
    """Last-resort thaw from the record file; the unit's ExecStopPost runs it
    (exit 1 when a frozen app's thaw is unresolved, so the unit shows as
    failed; the record stays for `nap recover` and the next start). With --report, as `nap recover`
    runs it, the report is printed as JSON on stdout and the exit code says
    how it went: 0 settled, 2 something still needs attention, 4 the
    result is unknown (no report could be made or saved)."""
    flags = list(argv)
    try:
        _left, report = recover_record(cg or Cgroups(), force_legacy="--legacy" in flags,
                                       drop_unreadable="--drop-unreadable" in flags)
    except Exception as exc:  # noqa: BLE001 - any failure here is "unknown"
        log("recovery failed:", exc)
        report = {"error": "recovery failed: %s" % exc, "items": [], "unknown": True}
    try:
        write_json_atomic(STATE_PATH, {"version": VERSION, "running": False,
                                       "updatedAt": int(time.time()), "recovery": report})
    except OSError as exc:
        log("cannot save the recovery report:", exc)
        report["saveError"] = str(exc)
    if "--report" not in flags:
        # As ExecStopPost: fail the unit when a thaw is unresolved, so
        # `systemctl --user status` shows it instead of a clean stop. Lines
        # that name no app freeze nothing and don't count.
        unresolved = report.get("unknown") or report.get("error") or any(
            item.get("kind") != "unreadable" for item in report.get("items") or [])
        if unresolved:
            log("recovery left something unresolved; run: nap recover")
        return 1 if unresolved else 0
    print(json.dumps(report))
    if report.get("unknown") or not report.get("loaded"):
        return 4
    if report.get("items") or report.get("error"):
        return 2
    return 0


def main(argv):
    if len(argv) > 1 and argv[1] == "--thaw-recorded":
        return thaw_recorded(argv[2:])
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
