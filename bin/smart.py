"""Smart waits for napd.

Nap's fixed wait ("nap after 5 minutes") is the starting point. Smart mode
moves it per app, from what it sees:

- Habits. Each time you come back to an app, Nap notes how long it was off
  screen. An app you keep returning to within a few minutes waits longer, so
  it isn't put to sleep and woken over and over. An app you leave for long
  stretches naps sooner.
- Restless naps. When an app is woken less than a minute after it fell asleep,
  that nap cost more than it saved, and the app waits longer next time.
- Heavy apps. An app that burns a lot of CPU in the background naps sooner.
- Battery. On battery every wait is shorter, and shorter again when the
  battery is low.
- Focus. While a full-screen window has focus, the rest nap sooner.

Everything here is plain Python with no I/O except read_power(), so the
tests can drive it with numbers.
"""

import json
import math
import os
import time

HISTORY = 24            # return gaps kept per app
QUICK_WAKE = 60.0       # seconds: a nap shorter than this was restless
MIN_WAIT = 60.0
MAX_FACTOR = 4.0        # never wait more than 4x the base
HEAVY_RATE = 0.25       # a quarter of a core in the background


def _percentile(values, q):
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * q
    lo = math.floor(k)
    hi = math.ceil(k)
    if lo == hi:
        return s[int(k)]
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


class Habits:
    """What Nap has learned about each app, keyed by window class (lower
    case), persisted between sessions."""

    def __init__(self, path=None):
        self.path = path
        self.apps = {}
        if path:
            self.load()

    def load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            data = {}
        apps = data.get("apps") if isinstance(data, dict) else None
        self.apps = {}
        if isinstance(apps, dict):
            for key, entry in list(apps.items())[:500]:
                if not isinstance(entry, dict):
                    continue
                gaps = [float(g) for g in entry.get("gaps", []) if isinstance(g, (int, float)) and 0 < g < 7 * 86400]
                self.apps[str(key)[:120]] = {
                    "gaps": gaps[-HISTORY:],
                    "restless": max(0.0, min(10.0, float(entry.get("restless", 0) or 0))),
                    "naps": max(0, int(entry.get("naps", 0) or 0)),
                }

    def save(self):
        if not self.path:
            return
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"version": 1, "apps": self.apps}, fh)
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)

    def _entry(self, key):
        key = (key or "").lower()[:120]
        if not key:
            return None
        return self.apps.setdefault(key, {"gaps": [], "restless": 0.0, "naps": 0})

    def came_back(self, key, gap):
        """The app was off screen for `gap` seconds and is back."""
        e = self._entry(key)
        if e is None or gap < 5:
            return
        e["gaps"] = (e["gaps"] + [round(gap, 1)])[-HISTORY:]

    def napped(self, key):
        e = self._entry(key)
        if e is not None:
            e["naps"] += 1
            # Calm naps slowly earn back a restless mark.
            e["restless"] = max(0.0, e["restless"] - 0.2)

    def woke_after(self, key, slept):
        """A nap ended after `slept` seconds because the user came back."""
        e = self._entry(key)
        if e is not None and slept < QUICK_WAKE:
            e["restless"] = min(10.0, e["restless"] + 1.0)

    def forget(self, key):
        self.apps.pop((key or "").lower(), None)

    def get(self, key):
        return self.apps.get((key or "").lower())


def read_power(root="/sys/class/power_supply"):
    """(on_battery, percent or None). A desktop with no battery is on AC."""
    try:
        names = os.listdir(root)
    except OSError:
        return False, None
    on_ac = None
    batteries = []
    for name in names:
        base = os.path.join(root, name)
        try:
            with open(os.path.join(base, "type")) as fh:
                kind = fh.read().strip()
        except OSError:
            continue
        if kind == "Mains":
            try:
                with open(os.path.join(base, "online")) as fh:
                    on_ac = (on_ac or False) or fh.read().strip() == "1"
            except OSError:
                pass
        elif kind == "Battery":
            try:
                with open(os.path.join(base, "scope")) as fh:
                    if fh.read().strip() == "Device":
                        continue  # a mouse or a headset, not this computer
            except OSError:
                pass
            status = ""
            capacity = None
            try:
                with open(os.path.join(base, "status")) as fh:
                    status = fh.read().strip()
            except OSError:
                pass
            try:
                with open(os.path.join(base, "capacity")) as fh:
                    capacity = int(fh.read().strip())
            except (OSError, ValueError):
                pass
            batteries.append((status, capacity))
    if not batteries:
        return False, None
    caps = [c for _, c in batteries if c is not None]
    percent = round(sum(caps) / len(caps)) if caps else None
    if on_ac is not None:
        return (not on_ac), percent
    return any(s == "Discharging" for s, _ in batteries), percent


def smart_wait(base, habit=None, bg_rate=None, on_battery=False, battery=None, focus=False):
    """Seconds to wait before napping one app, and the factors that moved it.

    Factors are short ids the panel translates: "habit.longer", "habit.sooner",
    "restless", "heavy", "battery", "lowBattery", "focus".
    """
    base = max(MIN_WAIT, float(base))
    wait = base
    factors = []
    if habit:
        gaps = habit.get("gaps") or []
        if len(gaps) >= 3:
            p50 = _percentile(gaps, 0.5)
            p75 = _percentile(gaps, 0.75)
            if p50 is not None and p50 < base * 1.5 and p75 is not None and p75 > base * 0.3:
                # You usually come back soon after the wait: cover most returns.
                wait = max(wait, min(base * MAX_FACTOR, p75 * 1.15))
                if wait > base * 1.05:
                    factors.append("habit.longer")
            elif p50 is not None and p50 > base * 4 and _percentile(gaps, 0.25) > base * 2:
                wait = max(MIN_WAIT, base * 0.5)
                factors.append("habit.sooner")
        restless = habit.get("restless") or 0
        if restless >= 1:
            wait = min(base * MAX_FACTOR, wait * (1 + 0.35 * min(restless, 6)))
            factors.append("restless")
    shorten = 1.0
    if bg_rate is not None and bg_rate >= HEAVY_RATE and "habit.longer" not in factors and "restless" not in factors:
        shorten *= 0.6
        factors.append("heavy")
    if on_battery:
        if battery is not None and battery <= 20:
            shorten *= 0.35
            factors.append("lowBattery")
        else:
            shorten *= 0.6
            factors.append("battery")
    if focus:
        shorten *= 0.5
        factors.append("focus")
    wait = max(MIN_WAIT, min(base * MAX_FACTOR, wait * shorten))
    return wait, factors


def habit_summary(key, habit, base):
    """One app's learned habit for the panel's Insights tab."""
    gaps = habit.get("gaps") or []
    wait, factors = smart_wait(base, habit)
    return {
        "klass": key,
        "returns": len(gaps),
        "typicalGap": int(round(_percentile(gaps, 0.5) or 0)),
        "learnedWait": int(round(wait)),
        "restless": round(habit.get("restless") or 0, 1),
        "naps": int(habit.get("naps") or 0),
        "factors": [f for f in factors if f in ("habit.longer", "habit.sooner", "restless")],
    }


def now():
    return time.time()
