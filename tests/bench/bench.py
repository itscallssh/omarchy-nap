#!/usr/bin/env python3
"""Nap's benchmark: real apps in real cgroups, Nap off against Nap on.

Every number comes from the kernel: cpu.stat usage_usec of each synthetic
app's own cgroup, /proc/<napd>/stat for napd's own CPU, and monotonic
timestamps for latencies. Needs what tests/run.sh's NAP_TEST_CGROUP=1 needs:
sudo to lay out app units under the user's app.slice (do it in a VM or
container, not on your desktop session).

  python3 tests/bench/bench.py [--seconds 20] [--json out.json]

Workloads, each in its own app unit, like apps uwsm launches:
  busy     spins a core (a runaway tab, a hot loop)
  timer    wakes every 10 ms and works ~0.3 ms (Electron-style timers)
  idle     sleeps a second at a time (a well-behaved idle app)
  network  a UDP echo server answering 20 pings a second (a chat client)

Phases: off (Nap not running), nap (every app napping), doze (every app on
the messenger tier). Then: wake latency, from Hyprland's workspace event to
the app running again (and the bare kernel thaw), and napd's own CPU.
"""

import argparse
import json
import os
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TESTS = os.path.dirname(HERE)
BIN = os.path.join(TESTS, "..", "bin")
sys.path.insert(0, TESTS)

UID = os.getuid()
SLICE = "/user.slice/user-%d.slice/user@%d.service/app.slice" % (UID, UID)
ROOT = "/sys/fs/cgroup"

PROGRAMS = {
    "busy": "while True: pass",
    "timer": ("import time\nwhile True:\n    time.sleep(0.01)\n    t = time.perf_counter()\n"
              "    while time.perf_counter() - t < 0.0003: pass\n"),
    "idle": "import time\nwhile True: time.sleep(1)",
    "network": ("import socket\ns = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)\n"
                "s.bind(('127.0.0.1', 0))\nprint(s.getsockname()[1], flush=True)\n"
                "while True:\n    d, a = s.recvfrom(64)\n    s.sendto(d, a)\n"),
    # Writes a timestamp to stdout every millisecond: the wake-latency probe.
    "beat": ("import os, sys, time\nwhile True:\n    os.write(1, b'%.6f\\n' % time.monotonic())\n"
             "    time.sleep(0.001)\n"),
}
KINDS = ["busy", "timer", "idle", "network"]


def sh(cmd):
    return subprocess.run(["sudo", "-n", "sh", "-c", cmd], check=True, stderr=subprocess.DEVNULL)


def unit_of(kind):
    return SLICE + "/app-Hyprland-bench%s-ab12cd.scope" % kind


def cpu_usec(unit):
    with open(ROOT + unit + "/cpu.stat") as fh:
        for line in fh:
            if line.startswith("usage_usec "):
                return int(line.split()[1])
    return 0


def frozen(unit):
    with open(ROOT + unit + "/cgroup.events") as fh:
        return "frozen 1" in fh.read()


def set_freeze(unit, on):
    with open(ROOT + unit + "/cgroup.freeze", "w") as fh:
        fh.write("1" if on else "0")


class Bench:
    def __init__(self, seconds):
        self.seconds = seconds
        self.procs = {}
        self.port = None
        self.results = {"seconds": seconds, "kernel": os.uname().release, "cpus": os.cpu_count(),
                        "machine": os.uname().machine}

    # ---------------- setup

    def setup(self):
        for kind in KINDS + ["beat"]:
            unit = unit_of(kind)
            sh("mkdir -p %s%s && chown -R %d:%d %s%s" % (ROOT, unit, UID, os.getgid(), ROOT, unit))
            set_freeze(unit, False)
            proc = subprocess.Popen([sys.executable, "-u", "-c", PROGRAMS[kind]],
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            sh("echo %d > %s%s/cgroup.procs" % (proc.pid, ROOT, unit))
            self.procs[kind] = proc
        self.port = int(self.procs["network"].stdout.readline())
        os.set_blocking(self.procs["beat"].stdout.fileno(), False)

    def teardown(self):
        for kind, proc in self.procs.items():
            try:
                set_freeze(unit_of(kind), False)
            except OSError:
                pass
            proc.kill()
            proc.wait()
        for kind in self.procs:
            try:
                sh("rmdir %s%s" % (ROOT, unit_of(kind)))
            except subprocess.CalledProcessError:
                pass

    # ---------------- measuring

    def pinger(self, stop, rtts):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(5)
        while not stop.is_set():
            t0 = time.monotonic()
            try:
                s.sendto(b"x", ("127.0.0.1", self.port))
                s.recvfrom(64)
                rtts.append(time.monotonic() - t0)
            except OSError:
                rtts.append(5.0)
            stop.wait(0.05)

    def drain_beat(self):
        try:
            while self.procs["beat"].stdout.read(65536):
                pass
        except (BlockingIOError, TypeError):
            pass

    def measure(self, label, napd_pid=None):
        rtts = []
        stop = threading.Event()
        t = threading.Thread(target=self.pinger, args=(stop, rtts), daemon=True)
        before = {k: cpu_usec(unit_of(k)) for k in KINDS}
        napd_before = proc_cpu(napd_pid) if napd_pid else None
        t0 = time.monotonic()
        t.start()
        while time.monotonic() - t0 < self.seconds:
            self.drain_beat()
            time.sleep(0.2)
        stop.set()
        t.join()
        dt = time.monotonic() - t0
        out = {"cores": {k: (cpu_usec(unit_of(k)) - before[k]) / 1e6 / dt for k in KINDS}}
        out["networkRtt"] = summary(rtts)
        if napd_pid:
            out["napdCores"] = (proc_cpu(napd_pid) - napd_before) / dt
        self.results[label] = out
        return out

    # ---------------- napd

    def start_napd(self, tier):
        from fakehypr import FakeHyprland
        run = tempfile.mkdtemp(prefix="nap-bench-")
        env = dict(os.environ, XDG_RUNTIME_DIR=os.path.join(run, "run"), XDG_CONFIG_HOME=os.path.join(run, "cfg"),
                   XDG_STATE_HOME=os.path.join(run, "state"), HYPRLAND_INSTANCE_SIGNATURE="bench")
        os.makedirs(env["XDG_RUNTIME_DIR"], mode=0o700)
        hypr = FakeHyprland(os.path.join(env["XDG_RUNTIME_DIR"], "hypr", "bench"))
        classes = {"busy": "BenchBusy", "timer": "BenchTimer", "idle": "BenchIdle", "network": "BenchNet",
                   "beat": "BenchBeat"}
        hypr.clients = [{"address": "0x%x" % (i + 1), "pid": self.procs[k].pid, "class": classes[k], "title": k,
                         "workspace": {"id": 2, "name": "2"}, "mapped": True, "pinned": False}
                        for i, k in enumerate(KINDS + ["beat"])]
        cfg_dir = os.path.join(env["XDG_CONFIG_HOME"], "omarchy", "nap")
        os.makedirs(cfg_dir)
        cfg = {"configVersion": 2, "napAfterMinutes": 1, "smart": False, "reclaim": "off",
               "keepAwake": {"downloads": False, "serving": False},
               "messengerTier": tier == "doze", "messengers": list(classes.values()) if tier == "doze" else []}
        with open(os.path.join(cfg_dir, "config.json"), "w") as fh:
            json.dump(cfg, fh)
        proc = subprocess.Popen([sys.executable, os.path.join(BIN, "napd.py")], env=env, stderr=subprocess.DEVNULL)
        ctl = os.path.join(env["XDG_RUNTIME_DIR"], "omarchy-nap", "control.sock")
        end = time.monotonic() + 10
        while not os.path.exists(ctl) and time.monotonic() < end:
            time.sleep(0.05)
        for k in KINDS + ["beat"]:
            for _ in range(100):
                if control(ctl, {"cmd": "nap", "arg": classes[k]}).get("ok"):
                    break
                time.sleep(0.05)
        end = time.monotonic() + 10
        while time.monotonic() < end and not all(frozen(unit_of(k)) or tier == "doze" for k in KINDS):
            time.sleep(0.05)
        time.sleep(1.0)
        return proc, hypr, ctl, run

    def stop_napd(self, proc, hypr, run):
        proc.terminate()
        proc.wait(10)
        hypr.close()
        shutil.rmtree(run, ignore_errors=True)
        for k in KINDS + ["beat"]:
            set_freeze(unit_of(k), False)

    # ---------------- latency

    def first_beat_after(self, t0, timeout=3.0):
        fd = self.procs["beat"].stdout.fileno()
        end = time.monotonic() + timeout
        buf = b""
        while time.monotonic() < end:
            try:
                chunk = os.read(fd, 65536)
            except BlockingIOError:
                chunk = b""
            buf += chunk
            for line in buf.split(b"\n")[:-1]:
                try:
                    stamp = float(line)
                except ValueError:
                    continue
                if stamp >= t0:
                    return stamp - t0
            buf = buf.rsplit(b"\n", 1)[-1]
            time.sleep(0.0002)
        return None

    def kernel_thaw_latency(self, n=40):
        unit = unit_of("beat")
        out = []
        for _ in range(n):
            set_freeze(unit, True)
            while not frozen(unit):
                time.sleep(0.001)
            time.sleep(0.02)
            self.drain_beat()
            t0 = time.monotonic()
            set_freeze(unit, False)
            lat = self.first_beat_after(t0)
            if lat is not None:
                out.append(lat)
        return summary(out)

    def event_wake_latency(self, hypr, n=15):
        """Hyprland says the app's workspace is on screen -> napd thaws -> it runs."""
        unit = unit_of("beat")
        out = []
        for i in range(n):
            hypr.set_workspace(1)
            time.sleep(0.1)
            ctl_nap(self.ctl, "BenchBeat")
            end = time.monotonic() + 5
            while time.monotonic() < end and not frozen(unit):
                time.sleep(0.01)
            # Let it settle mid-nap, between breaths.
            time.sleep(0.3 + (i % 5) * 0.37)
            end = time.monotonic() + 5
            while not frozen(unit) and time.monotonic() < end:
                time.sleep(0.002)
            if not frozen(unit):
                continue
            self.drain_beat()
            t0 = time.monotonic()
            hypr.set_workspace(2)
            lat = self.first_beat_after(t0)
            if lat is not None:
                out.append(lat)
            time.sleep(0.2)
        return summary(out)

    # ---------------- run

    def run(self):
        self.setup()
        try:
            time.sleep(1.0)
            print("phase off: Nap not running (%d s)" % self.seconds, file=sys.stderr)
            self.measure("off")
            print("phase nap: every app napping (%d s)" % self.seconds, file=sys.stderr)
            proc, hypr, self.ctl, run = self.start_napd("nap")
            self.measure("nap", proc.pid)
            print("wake latency: workspace event -> app running", file=sys.stderr)
            self.results["eventWake"] = self.event_wake_latency(hypr)
            self.stop_napd(proc, hypr, run)
            print("phase doze: every app on the messenger tier (%d s)" % self.seconds, file=sys.stderr)
            proc, hypr, self.ctl, run = self.start_napd("doze")
            self.measure("doze", proc.pid)
            self.stop_napd(proc, hypr, run)
            print("kernel thaw latency", file=sys.stderr)
            self.results["kernelThaw"] = self.kernel_thaw_latency()
        finally:
            self.teardown()
        return self.results


def ctl_nap(ctl, klass):
    for _ in range(40):
        if control(ctl, {"cmd": "nap", "arg": klass}).get("ok"):
            return
        time.sleep(0.05)


def control(path, msg):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(3)
    try:
        s.connect(path)
        s.sendall((json.dumps(msg) + "\n").encode())
        data = b""
        while not data.endswith(b"\n"):
            chunk = s.recv(4096)
            if not chunk:
                break
            data += chunk
        return json.loads(data.decode() or "{}")
    except (OSError, ValueError):
        return {}
    finally:
        s.close()


def proc_cpu(pid):
    with open("/proc/%d/stat" % pid) as fh:
        f = fh.read().rsplit(")", 1)[1].split()
    return (int(f[11]) + int(f[12])) / os.sysconf("SC_CLK_TCK")


def summary(values):
    if not values:
        return {"n": 0}
    v = sorted(values)
    return {"n": len(v), "p50": v[len(v) // 2], "p95": v[min(len(v) - 1, int(len(v) * 0.95))], "max": v[-1],
            "mean": statistics.fmean(v)}


def ms(x):
    return "%.0f" % (x * 1000) if x is not None else "-"


def report(r):
    lines = []
    lines.append("CPU use, in %% of one core, measured over %d s per phase from each app's cgroup cpu.stat:" % r["seconds"])
    lines.append("")
    lines.append("| app | Nap off | napping | saved | dozing (messenger tier) | saved |")
    lines.append("|---|---:|---:|---:|---:|---:|")
    for k in KINDS:
        off, nap, doze = r["off"]["cores"][k], r["nap"]["cores"][k], r["doze"]["cores"][k]
        def saved(x):
            return "%.0f%%" % (100 * (1 - x / off)) if off > 0.005 else "-"
        lines.append("| %s | %.2f | %.2f | %s | %.2f | %s |" % (k, off * 100, nap * 100, saved(nap), doze * 100, saved(doze)))
    lines.append("")
    lines.append("napd's own CPU while everything naps: %.2f%% of a core (napping), %.2f%% (dozing)." % (
        r["nap"]["napdCores"] * 100, r["doze"]["napdCores"] * 100))
    lines.append("")
    lines.append("Message round trip to the network app (ms): | p50 | p95 | max |")
    lines.append("|---|---:|---:|---:|")
    for phase in ("off", "nap", "doze"):
        s = r[phase]["networkRtt"]
        lines.append("| %s | %s | %s | %s |" % (phase, ms(s.get("p50")), ms(s.get("p95")), ms(s.get("max"))))
    lines.append("")
    for key, what in (("eventWake", "Hyprland workspace event -> app running again"),
                      ("kernelThaw", "bare kernel thaw (cgroup.freeze 0) -> app running")):
        s = r[key]
        lines.append("Wake latency, %s: p50 %s ms, p95 %s ms, max %s ms (n=%d)." % (
            what, ms(s.get("p50")), ms(s.get("p95")), ms(s.get("max")), s.get("n", 0)))
    lines.append("")
    lines.append("Kernel %s, %s, %d CPUs." % (r["kernel"], r["machine"], r["cpus"]))
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=int, default=20)
    ap.add_argument("--json")
    args = ap.parse_args()
    b = Bench(args.seconds)
    r = b.run()
    if args.json:
        with open(args.json, "w") as fh:
            json.dump(r, fh, indent=2)
    print(report(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
