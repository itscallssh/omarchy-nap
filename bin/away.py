"""Away mode: is anyone looking at the screen?

Two kinds of signal, both readable without root and without editing any of
the user's config:

* The screen is covered or dark, read from Hyprland's own socket on every
  refresh (no extra processes):
    locked       Hyprland reports an ext-session-lock as LOCK in a monitor's
                 solitaryBlockedBy. Omarchy 4's shell lock and hyprlock
                 (Omarchy 3) are both session locks; omarchy-hyprland-session-locked
                 reads the same field. On a Hyprland that predates the field,
                 a running hyprlock counts.
    screensaver  Omarchy 4: a layer surface in namespace org.omarchy.screensaver
                 (what omarchy-debug-idle checks). Omarchy 3: a mapped window
                 of class "Screensaver" (alacritty --class Screensaver).
    displayOff   every enabled monitor reports dpmsStatus false (Omarchy 3's
                 hypridle turns them off at 330 s; Omarchy 4 through
                 omarchy-brightness-display off).
* The user is idle: ext-idle-notify-v1, the same Wayland protocol hypridle
  and the Omarchy shell's IdleMonitor use, spoken directly over the Wayland
  socket. get_idle_notification respects idle inhibitors, so a video that
  keeps the screen awake also keeps Nap from calling the user away.

Only the standard library is used.
"""

import os
import socket
import struct
import threading
import time

SCREENSAVER_NAMESPACES = ("org.omarchy.screensaver",)
SCREENSAVER_CLASSES = ("screensaver",)   # Omarchy 3: alacritty --class Screensaver

COVERED = ("locked", "screensaver", "displayOff")


def _layers_namespaces(layers):
    """Every layer-surface namespace in `hyprctl layers -j` output, which nests
    monitors -> levels -> lists of surfaces; walk it whatever its shape."""
    out = set()
    stack = [layers]
    seen = 0
    while stack and seen < 10000:
        seen += 1
        item = stack.pop()
        if isinstance(item, dict):
            ns = item.get("namespace")
            if isinstance(ns, str):
                out.add(ns)
            stack.extend(v for v in item.values() if isinstance(v, (dict, list)))
        elif isinstance(item, list):
            stack.extend(v for v in item if isinstance(v, (dict, list)))
    return out


def screen_state(monitors, layers=None, clients=None, hyprlock=False):
    """{"locked", "screensaver", "displayOff"} booleans plus "lockKnown":
    whether Hyprland told us about the lock (solitaryBlockedBy) at all."""
    mons = [m for m in (monitors or []) if isinstance(m, dict) and not m.get("disabled")]
    locked = False
    lock_known = False
    for m in mons:
        blockers = m.get("solitaryBlockedBy")
        if isinstance(blockers, list):
            lock_known = True
            if "LOCK" in blockers:
                locked = True
    if not lock_known and hyprlock:
        locked = True
    dpms = [m.get("dpmsStatus") for m in mons if isinstance(m.get("dpmsStatus"), bool)]
    display_off = bool(dpms) and len(dpms) == len(mons) and not any(dpms)
    saver = bool(_layers_namespaces(layers) & set(SCREENSAVER_NAMESPACES))
    if not saver:
        for c in clients or []:
            if isinstance(c, dict) and c.get("mapped", True) and \
                    str(c.get("class") or "").lower() in SCREENSAVER_CLASSES:
                saver = True
                break
    return {"locked": locked, "screensaver": saver, "displayOff": display_off, "lockKnown": lock_known}


def hyprlock_running(uid=None, proc="/proc"):
    """A hyprlock of this user (Omarchy 3's locker), by /proc comm."""
    uid = os.getuid() if uid is None else uid
    try:
        names = os.listdir(proc)
    except OSError:
        return False
    for name in names:
        if not name.isdigit():
            continue
        base = os.path.join(proc, name)
        try:
            if os.stat(base).st_uid != uid:
                continue
            with open(os.path.join(base, "comm")) as fh:
                if fh.read().strip() == "hyprlock":
                    return True
        except OSError:
            continue
    return False


class AwayState:
    """Turns the signals into one answer. Pure: the daemon feeds it."""

    def __init__(self):
        self.idle = False
        self.idle_since = None
        self.screen = {"locked": False, "screensaver": False, "displayOff": False}
        self.since = None       # when away began (monotonic)
        self.why = ""

    def update(self, now, screen=None, idle=None):
        """Returns True when the answer changed."""
        if screen is not None:
            self.screen = {k: bool(screen.get(k)) for k in COVERED}
        if idle is not None and idle != self.idle:
            self.idle = idle
            self.idle_since = now if idle else None
        why = ""
        for key in COVERED:
            if self.screen.get(key):
                why = key
                break
        if not why and self.idle:
            why = "idle"
        changed = why != self.why
        if why and not self.why:
            self.since = now
        if not why:
            self.since = None
        self.why = why
        return changed

    @property
    def away(self):
        return bool(self.why)

    @property
    def covered(self):
        """Nothing on the screen can be seen: every window counts as hidden."""
        return self.why in COVERED


# --------------------------------------------------------------------------
# ext-idle-notify-v1 over the raw Wayland wire protocol
#
# Opcodes from wayland.xml and staging/ext-idle-notify/ext-idle-notify-v1.xml:
#   wl_display      requests sync=0 get_registry=1, events error=0 delete_id=1
#   wl_registry     request  bind=0,               events global=0 global_remove=1
#   wl_callback     event    done=0
#   ext_idle_notifier_v1        requests destroy=0 get_idle_notification=1
#   ext_idle_notification_v1    request destroy=0, events idled=0 resumed=1
# A message is: object id (u32), then (size << 16 | opcode) (u32), then
# arguments, all native-endian; a string is its length with the NUL, the
# bytes, the NUL, padded to 4.

DISPLAY_ID = 1


def _string(s):
    data = s.encode() + b"\0"
    return struct.pack("=I", len(data)) + data + b"\0" * (-len(data) % 4)


def message(obj, opcode, payload=b""):
    return struct.pack("=II", obj, ((8 + len(payload)) << 16) | opcode) + payload


def parse_messages(buf):
    """[(object, opcode, payload)] and what is left over."""
    out = []
    while len(buf) >= 8:
        obj, word = struct.unpack_from("=II", buf, 0)
        size = word >> 16
        if size < 8:
            raise ValueError("bad wayland message size %d" % size)
        if len(buf) < size:
            break
        out.append((obj, word & 0xFFFF, buf[8:size]))
        buf = buf[size:]
    return out, buf


def read_string(payload, offset):
    (length,) = struct.unpack_from("=I", payload, offset)
    start = offset + 4
    raw = payload[start:start + length]
    if length == 0 or len(raw) != length:
        raise ValueError("bad wayland string")
    return raw[:-1].decode("utf-8", "replace"), start + length + (-length % 4)


def wayland_socket_path(env=None):
    env = os.environ if env is None else env
    runtime = env.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid()
    name = env.get("WAYLAND_DISPLAY") or ""
    if name:
        path = name if name.startswith("/") else os.path.join(runtime, name)
        if os.path.exists(path):
            return path
    # A service started before the session exported WAYLAND_DISPLAY: the
    # newest wayland-N socket, as omarchy-shell recovers it.
    try:
        cands = [os.path.join(runtime, n) for n in os.listdir(runtime)
                 if n.startswith("wayland-") and not n.endswith(".lock")]
        cands = [c for c in cands if os.path.exists(c)]
        if cands:
            return max(cands, key=lambda c: os.stat(c).st_mtime)
    except OSError:
        pass
    return None


class IdleWatcher:
    """Tells `on_change(idle)` when the seat goes idle for `timeout_s`, and
    when input comes back. status: "starting", "ok", "unsupported" (the
    compositor doesn't offer ext-idle-notify-v1), "no-wayland", or "error"."""

    def __init__(self, timeout_s, on_change, path=None):
        self.timeout_s = timeout_s
        self.on_change = on_change
        self.path = path
        self.status = "starting"
        self.idle = False
        self.stop = threading.Event()
        self._sock = None
        self.retune = threading.Event()

    def set_timeout(self, timeout_s):
        if timeout_s != self.timeout_s:
            self.timeout_s = timeout_s
            self.retune.set()
            sock = self._sock
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def close(self):
        self.stop.set()
        sock = self._sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def _set_idle(self, idle):
        if idle != self.idle:
            self.idle = idle
            try:
                self.on_change(idle)
            except Exception:  # noqa: BLE001 - never kill the watcher
                pass

    def run(self):
        while not self.stop.is_set():
            self.retune.clear()
            try:
                self.session()
            except (OSError, ValueError, struct.error) as exc:
                if self.status != "unsupported":
                    self.status = "error"
                    self.error = str(exc)[:200]
            # Never leave the daemon thinking the user is idle on a lost link.
            self._set_idle(False)
            if self.status == "unsupported":
                return
            self.stop.wait(0.2 if self.retune.is_set() else 5.0)

    def session(self):
        path = self.path or wayland_socket_path()
        if not path:
            self.status = "no-wayland"
            return
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC)
        self._sock = sock
        try:
            sock.settimeout(5.0)
            sock.connect(path)
            next_id = [2]

            def new_id():
                n = next_id[0]
                next_id[0] += 1
                return n

            registry = new_id()
            sync_cb = new_id()
            sock.sendall(message(DISPLAY_ID, 1, struct.pack("=I", registry)) +
                         message(DISPLAY_ID, 0, struct.pack("=I", sync_cb)))
            globals_ = {}
            buf = b""
            done = False
            while not done:
                data = sock.recv(65536)
                if not data:
                    raise OSError("compositor closed the connection")
                msgs, buf = parse_messages(buf + data)
                for obj, op, payload in msgs:
                    if obj == registry and op == 0:
                        (name,) = struct.unpack_from("=I", payload, 0)
                        iface, off = read_string(payload, 4)
                        (version,) = struct.unpack_from("=I", payload, off)
                        globals_.setdefault(iface, (name, version))
                    elif obj == sync_cb and op == 0:
                        done = True
                    elif obj == DISPLAY_ID and op == 0:
                        raise OSError("wayland protocol error")
            if "ext_idle_notifier_v1" not in globals_ or "wl_seat" not in globals_:
                self.status = "unsupported"
                return
            seat = new_id()
            notifier = new_id()
            note = new_id()
            seat_name, _v = globals_["wl_seat"]
            not_name, _v = globals_["ext_idle_notifier_v1"]
            out = message(registry, 0, struct.pack("=I", seat_name) + _string("wl_seat") + struct.pack("=II", 1, seat))
            out += message(registry, 0, struct.pack("=I", not_name) + _string("ext_idle_notifier_v1") + struct.pack("=II", 1, notifier))
            timeout_ms = int(max(1.0, float(self.timeout_s)) * 1000)
            out += message(notifier, 1, struct.pack("=III", note, timeout_ms, seat))
            sock.sendall(out)
            self.status = "ok"
            sock.settimeout(None)
            while not self.stop.is_set() and not self.retune.is_set():
                data = sock.recv(65536)
                if not data:
                    raise OSError("compositor closed the connection")
                msgs, buf = parse_messages(buf + data)
                for obj, op, _payload in msgs:
                    if obj == note and op == 0:
                        self._set_idle(True)
                    elif obj == note and op == 1:
                        self._set_idle(False)
                    elif obj == DISPLAY_ID and op == 0:
                        raise OSError("wayland protocol error")
        finally:
            self._sock = None
            try:
                sock.close()
            except OSError:
                pass


def now():
    return time.monotonic()
