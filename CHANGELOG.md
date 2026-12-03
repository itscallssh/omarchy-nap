# Changelog

## 1.4.10

- The CLI strips control characters from app names, titles and reasons and bounds their length in `nap status` and `nap proof`.

## 1.4.9

- `nap proof` no longer reads "not frozen" when its last reading lands mid-breath.

## 1.4.8

- `nap proof` allows a napping app's breaths (under 1% of the window) and marks them.

## 1.4.7

- `nap proof` waits until a fresh nap is fully frozen before its first reading.

## 1.4.6

- `nap proof`: measures each app's real CPU use for a few seconds straight from the kernel, and whether it is frozen.
- The daemon reports its real version.

## 1.4.5

- Web apps show their site (x.com) instead of the raw class (chrome-x.com__-Default); the class still works as a selector.
- `nap setup` says the wait you really set, not a fixed 5 minutes.
- nap refuses to run under sudo, with a clear message.
- README: update with `--yes`.

## 1.4.4 (2026-12-03)

- The record is reconciled before it is rewritten. Suppose it can't be read at startup: the daemon then writes nothing over it and freezes nothing. On the first read that works, every saved entry is merged into what the daemon tracks, and the daemon thaws and retries those entries. Only after that may the record be rewritten.
- Path-only (1.4.0) lines that are still frozen are never thawed automatically. The record's mtime covers every line at once and can't show which instance a line meant. Such lines stay as "unverified" until you run `nap recover --legacy`. Lines whose cgroup is gone or isn't frozen are settled as before.
- `nap recover` reports exactly what it found. It reads the report from napd (`--thaw-recorded --report`) and says success only when that report shows the record was read and nothing is left. A missing, unreadable or incomplete report gives "unknown" (exit 4). Entries left over give exit 2. If the panel's copy of the report can't be saved, it says so.
- There are 67 tests, all passing with the real cgroup suite.

## 1.4.3 (2026-12-03)

Recovery keeps every record until it is proven settled.

- A record line is removed only on proof: the thaw was read back as done, the path provably holds no cgroup (ENOENT or ENOTDIR on the open), the inode at the path is a different one, or the cgroup isn't frozen. A failed open, a failed identity check, a failed read-back or a missing inode is never proof. The line stays and is retried.
- A record file that exists but can't be read is never written over. Recovery leaves it as it is and reports the error, and a freeze needs a record it can extend, so none happens until then.
- Legacy (1.4.0) lines no longer read a newer ctime as a sign of replacement. A frozen cgroup with a newer ctime is left frozen, kept and reported as "unverified". It thaws only with `nap recover --legacy`. A legacy line with an unknown age gets the same treatment.
- Lines that name no app cgroup are kept as they are and reported. Nap never acts on them, and only `nap recover --drop-unreadable` removes them.
- What's left is surfaced. The state file carries a `recovery` report, the panel shows a notice, and `nap status`, `nap doctor` and `nap recover` list each entry with what it needs. Each one is also logged to the journal.
- Tests: `tests/test_recovery.py` now covers open, stat and read-back failures, an unreadable record, unknown lines, unverified legacy lines and a thaw that fails at runtime. There are 64 tests, all passing with the real cgroup suite.

## 1.4.2 (2026-12-03)

Second round of recovery fixes from the marketplace review.

- Every freeze and thaw is bound to the cgroup whose identity was checked. napd opens the cgroup directory once, checks the open handle's inode, and writes `cgroup.freeze` through that same handle (`openat`). A unit recreated at the same path between the check and the write can't receive it: the write lands on the old instance, or fails if it is gone. Breathing uses the same path.
- A safe upgrade path for records from 1.4.0 and earlier, which name only a path. Such a cgroup is thawed only when it exists, is frozen, and was created no later than the record was last written; anything newer is left alone. A legacy line that won't thaw yet is kept with its original age, survives later rewrites of the record, and is retried by the running daemon, on stop and on start.
- New `nap recover` runs the same recovery by hand while the service is stopped. The README has an "Updating" section.
- `nap go` only passes a well-formed window address to Hyprland.
- The panel guards text bindings against missing values (font, numbers, habits), the likely source of a `Cannot assign [undefined] to QString` warning.
- Tests: a race test for recreation mid-write, and legacy-record tests in `tests/test_recovery.py`.

## 1.4.1 (2026-12-03)

Recovery fixes from the marketplace review.

- The recovery record is written (and synced) before a cgroup is frozen. If it can't be written, nothing is frozen.
- A thaw is checked by reading `cgroup.freeze` back. An entry leaves the record only once its thaw is confirmed; a failed thaw stays recorded and is retried every tick, on stop, by `ExecStopPost` and on the next start.
- Freeze and recovery state is bound to the cgroup's inode as well as its path. A unit recreated at the same path starts fresh: it is never frozen, thawed or timed on behalf of the instance before it. Record entries without an inode are ignored.
- New tests in `tests/test_recovery.py`.

## 1.4.0 (2026-12-03)

Apps other apps depend on stay awake.

- New keep-awake check, "Serving other apps", on by default. It keeps three kinds of app awake: a VPN or proxy app (its core, such as xray, sing-box, mihomo or openvpn, runs in the app's unit), an app with the TUN device open, and an app that another app is connected to over localhost. The app stays awake for 10 minutes after the last connection. It can be turned off with `nap set keepAwake.serving false` or in Settings.
- Copies of one app with the same wait are listed in their number order.
- Settings: "Forget learning" now sits beside the last keep-awake switch, so the page fits the square.

## 1.3.0 (2026-12-03)

Telling copies of one app apart.

- Each row shows its workspace and its window's title ("thesis.pdf"), without the app's name repeated.
- Copies of the same app get a number badge, ordered by workspace, in the panel and in `nap status`.
- New selectors for `nap wake`, `nap now` and `nap go`: `NAME#2`, `NAME@3` and `@3`. A plain name means every copy.
- New `nap go APP`, an arrow button on each row, and the `g` key jump to the app's hidden window, using the same dispatcher Omarchy uses.

## 1.2.0 (2026-12-03)

Smart mode and a square panel.

- Smart mode (on by default) sets each app's wait from what it sees. Apps you keep coming back to wait longer, apps you leave for hours nap sooner, and an app whose last nap was cut short waits longer next time. Heavy background apps nap sooner, and so does everything on battery (more so when it's low) and while a full-screen window has focus. See README.
- napd keeps what it learns in `~/.local/state/omarchy-nap/habits.json`. `nap forget [CLASS]` clears it, and `nap set smart false` turns smart mode off.
- The panel is now square, with Apps, Insights and Settings tabs. Pages slide when you switch tabs, and app rows animate between groups.
- Apps shows the live conditions smart mode is reacting to, and the reason when an app's wait was changed.
- Insights shows saved-all-time and what Nap learned about each app.
- Settings has the smart mode switch, the base wait, keep-awake chips for each signal, and a button to forget what Nap learned.
- Keys: `h` and `l` (or `1`, `2`, `3`) switch tabs, and `s` turns smart mode on or off.

## 1.1.0 (2026-12-03)

A redesigned panel.

- A hero card says what Nap is doing in one line, and how much CPU it is freeing right now.
- Apps are grouped into Asleep, Falling asleep and Awake, each group with its count.
- Falling-asleep apps show a live countdown and a progress bar. Asleep apps show the CPU time they've saved. Awake apps show why they're awake, with an icon, and their background CPU use.
- Hover the 24-hour chart to read any hour, and see the peak at a glance.
- The list fades at the bottom when there are more apps, and a key hint sits under the buttons.

## 1.0.0 (2026-12-03)

The first release.

- Apps sleep after being off screen for 5 minutes (1 to 60) and wake the instant they're on screen.
- Apps playing audio, using the microphone or camera, sharing the screen, downloading or holding the clipboard stay awake, and so does a keep-awake list.
- Napping apps breathe often enough that Hyprland never calls them not responding.
- Panel with today's stats, a 24-hour chart of CPU saved, every app with a countdown ring, a wait slider, pause and wake-all.
- `nap` command line and `omarchy-nap.service`.
- English and Persian.
