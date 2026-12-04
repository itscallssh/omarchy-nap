"""Energy: what the CPU time Nap saves is worth in watts and battery minutes.

Nap measures CPU time saved exactly (cgroup cpu.stat). Turning that into
energy needs to know how much power one busy core costs on this machine,
which is measured where the machine allows it:

  rapl     /sys/class/powercap/intel-rapl:N/energy_uj, the CPU package's own
           energy counter (Intel and AMD). Many kernels make it root-only
           (since the 2020 PLATYPUS fix), and then it is skipped.
  battery  /sys/class/power_supply/BAT*/power_now, or current_now x
           voltage_now, while discharging: the whole machine's draw.

Readings of power against system CPU use (/proc/stat) are fitted to a line,
watts = idle + k x busy cores; its slope k is the cost of a busy core. Until
there are enough readings, k is a typical laptop figure and is labelled so.
Battery minutes saved are the energy saved while on battery divided by the
measured battery draw. All of it is an estimate and is labelled as one: CPU
time is not energy one to one (frequency, idle states and wakeups matter).
"""

import os

TYPICAL_W_PER_CORE = 3.0
MIN_SAMPLES = 8
MIN_SPREAD = 0.3          # busy cores between the lightest and heaviest reading
K_RANGE = (0.3, 40.0)
MAX_SAMPLES = 240


def _read_int(path):
    try:
        with open(path) as fh:
            return int(fh.read().strip())
    except (OSError, ValueError):
        return None


def _read_str(path):
    try:
        with open(path) as fh:
            return fh.read().strip()
    except OSError:
        return ""


def rapl_zones(root="/sys/class/powercap"):
    """Top-level package zones (intel-rapl:0, intel-rapl:1...) whose counter
    this user can read."""
    out = []
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return out
    for name in names:
        if not name.startswith("intel-rapl:") or name.count(":") != 1:
            continue
        path = os.path.join(root, name)
        if _read_int(os.path.join(path, "energy_uj")) is not None:
            out.append(path)
    return out


def battery_watts(root="/sys/class/power_supply"):
    """(discharging, watts or None) over every battery."""
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return False, None
    total = 0.0
    found = False
    discharging = False
    for name in names:
        path = os.path.join(root, name)
        if _read_str(os.path.join(path, "type")) != "Battery":
            continue
        if _read_str(os.path.join(path, "status")) == "Discharging":
            discharging = True
        p = _read_int(os.path.join(path, "power_now"))
        if p is None:
            i = _read_int(os.path.join(path, "current_now"))
            v = _read_int(os.path.join(path, "voltage_now"))
            if i is not None and v is not None:
                p = i * v / 1e6
        if p is not None and p > 0:
            total += p / 1e6
            found = True
    return discharging, (total if found else None)


def has_battery(root="/sys/class/power_supply"):
    try:
        return any(_read_str(os.path.join(root, n, "type")) == "Battery" for n in os.listdir(root))
    except OSError:
        return False


def cpu_busy_jiffies(path="/proc/stat"):
    """(busy, total) jiffies over all CPUs."""
    try:
        with open(path) as fh:
            first = fh.readline().split()
    except OSError:
        return None
    if not first or first[0] != "cpu":
        return None
    try:
        vals = [int(x) for x in first[1:]]
    except ValueError:
        return None
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
    total = sum(vals[:8])
    return total - idle, total


def fit_slope(samples):
    """Least-squares slope of watts on busy cores, or None when the
    readings don't spread enough to say."""
    if len(samples) < MIN_SAMPLES:
        return None
    xs = [s[0] for s in samples]
    ys = [s[1] for s in samples]
    if max(xs) - min(xs) < MIN_SPREAD:
        return None
    n = float(len(xs))
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx <= 0:
        return None
    k = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    if not (K_RANGE[0] <= k <= K_RANGE[1]):
        return None
    return k


class Meter:
    """Samples power and CPU use and keeps the fit. Feed it with sample()
    every ~30 s; ask watts_per_core() and battery_draw()."""

    def __init__(self, powercap="/sys/class/powercap", supply="/sys/class/power_supply",
                 stat="/proc/stat", clk_tck=None, state=None):
        self.powercap = powercap
        self.supply = supply
        self.stat = stat
        self.clk_tck = clk_tck or os.sysconf("SC_CLK_TCK")
        self.zones = rapl_zones(powercap)
        self.last = None          # (t, busy jiffies, rapl uj per zone)
        state = state if isinstance(state, dict) else {}
        self.samples = [tuple(s) for s in state.get("samples", [])
                        if isinstance(s, list) and len(s) == 3 and all(isinstance(v, (int, float)) for v in s)][-MAX_SAMPLES:]
        draw = state.get("draw")
        self.draw = float(draw) if isinstance(draw, (int, float)) and 0 < draw < 500 else None

    def to_state(self):
        return {"samples": [list(s) for s in self.samples[-MAX_SAMPLES:]], "draw": self.draw}

    def sample(self, now):
        jiff = cpu_busy_jiffies(self.stat)
        uj = [_read_int(os.path.join(z, "energy_uj")) for z in self.zones]
        discharging, bat_w = battery_watts(self.supply)
        if discharging and bat_w:
            self.draw = bat_w if self.draw is None else self.draw * 0.9 + bat_w * 0.1
        prev, self.last = self.last, (now, jiff, uj)
        if prev is None or jiff is None or prev[1] is None or now <= prev[0]:
            return
        dt = now - prev[0]
        cores = (jiff[0] - prev[1][0]) / float(self.clk_tck) / dt
        watts = None
        src = None
        if uj and all(u is not None for u in uj) and all(u is not None for u in prev[2]) and len(uj) == len(prev[2]):
            delta = 0
            for z, (a, b) in zip(self.zones, zip(prev[2], uj)):
                d = b - a
                if d < 0:  # the counter wrapped
                    d += _read_int(os.path.join(z, "max_energy_range_uj")) or 0
                delta += max(0, d)
            watts, src = delta / 1e6 / dt, 0
        elif discharging and bat_w:
            watts, src = bat_w, 1
        if watts is not None and 0 <= cores <= 1024:
            self.samples.append((round(cores, 3), round(watts, 3), src))
            self.samples = self.samples[-MAX_SAMPLES:]

    def source(self):
        """"rapl", "battery" or "typical": where watts_per_core comes from."""
        for want, name in ((0, "rapl"), (1, "battery")):
            if fit_slope([s for s in self.samples if s[2] == want]) is not None:
                return name
        return "typical"

    def watts_per_core(self):
        for want in (0, 1):
            k = fit_slope([s for s in self.samples if s[2] == want])
            if k is not None:
                return k
        return TYPICAL_W_PER_CORE

    def battery_draw(self):
        return self.draw


def battery_minutes(joules, draw_w):
    if not draw_w or draw_w <= 0 or joules <= 0:
        return 0.0
    return joules / draw_w / 60.0
