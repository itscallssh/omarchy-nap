# Changelog

## 1.5.4

- **Uninstall waits for systemd's word.** `nap uninstall` always asks systemd to stop the service (even when the unit file is gone), then goes on only once `systemctl --user show` reports it inactive or failed with no main process, and no napd process is left in the session. A silent control socket no longer counts as stopped. If systemd can't confirm it, nothing is recovered or removed.

## 1.5.3

- **`nap uninstall` never removes the safety net early.** It stops the service and checks the stop worked, waits until napd is gone, then runs the same recovery as `nap recover`. The unit (and its automatic thaw on every start) is removed only when that recovery proves nothing Nap froze is left frozen. Otherwise nothing is removed and it says what still needs attention.
- The service's post-stop thaw now fails the unit when a frozen app's thaw is unresolved or unknown, so `systemctl --user status omarchy-nap` shows it instead of a clean stop. The record stays for `nap recover` and the next start.
- **No freezer decision on a stale view of the desktop.** When a snapshot from Hyprland fails, Nap wakes everything it froze, freezes nothing, and retries every half second until a snapshot works. Nothing is frozen before the first good snapshot either. The panel shows the reason "Awake while Nap can't see your screen".
- **Hyprland input is bounded.** Replies over 8 MiB and event lines over 64 KiB are treated as broken and dropped. Window and workspace events no longer take a desktop snapshot on the event thread: one refresher turns any burst into one snapshot at a time, at most ten a second.
- Tests in `tests/test_review5.py`.

## 1.5.2

- **Browsers split across units now nap whole.** Omarchy keeps the default Chromium running hidden in `omarchy-browser-prewarm.service`; Chromium then moves its main process (the one that owns the windows) into `app-org.chromium.Chromium-PID.scope`, but its zygote and every tab stay behind. Nap froze only the window's unit, so a busy tab kept a core at 100% while `nap status` said "napping". Nap now follows each window's process tree into every unit that runs it and freezes them all together, all or nothing, with each one in the crash-recovery record first.
- A helper unit counts only when everything in it is the app's own (its process tree, or a program shipped beside it, like `chrome_crashpad_handler`). If it also runs something else, the app stays awake and says why: `awake: split (… also runs other programs)`.
- **"Napping" is the kernel's word now.** A nap is shown as confirmed only once every unit's `cgroup.events` reports `frozen 1`; otherwise `nap status` adds "(not confirmed by the kernel)" and the log says so.
- **Opening a new window never waits on a napping browser.** Chromium and Electron apps take a second launch over their singleton socket (Omarchy's handoff gives it 2 s). Nap watches for that handoff, or a second copy of the app starting, and wakes the right app at once, then keeps it up for 20 s while the window opens.
- Memory hand-back (`memory.reclaim`) and the panel's "napping" memory now cover every unit of an app, so a browser's tabs are included.
- The panel shows an unconfirmed nap as "Napping · 2m · not confirmed", and the new reason "Its tabs run in a unit with other programs".
- Real-kernel tests for all three in `tests/test_split.py`.

## 1.5.1

- An app kept awake because a keep-awake window shares its unit (an image viewer opened from a file manager) now says so: `awake: never (omaview in this app)` in `nap status`, and "Kept awake for omaview inside it" in the panel.

## 1.5.0

### Away mode

- While the screen is **locked**, the **screensaver** is up or the **display is off**, every app naps after `awayAfterSeconds` (60), the ones on screen included, and what is on screen wakes the moment you unlock.
- After `awayIdleSeconds` (120) without input, with the screen still lit, the apps **off screen** nap after the same short wait. The app on screen stays awake, because someone may be reading it: a lit, unlocked screen is never assumed unwatched.
- Every keep-awake reason still holds while you're away: audio, calls, screen shares, downloads, servers, the clipboard, agents.
- The signals need no root and no change to your config:
  - **Lock**: Hyprland's `solitaryBlockedBy` shows `LOCK` for an ext-session-lock, which is what Omarchy's shell lock and `hyprlock` both are (the same field `omarchy-hyprland-session-locked` reads). On a Hyprland without the field, a running `hyprlock` counts.
  - **Screensaver**: the `org.omarchy.screensaver` layer surface (the check `omarchy-debug-idle` uses), or the older Alacritty `Screensaver` window.
  - **Display off**: `dpmsStatus` false on every enabled monitor.
  - **Idle**: `ext-idle-notify-v1`, spoken directly over the Wayland socket by a small standard-library client (`bin/away.py`). It's the protocol `hypridle` and the Omarchy shell's `IdleMonitor` use, so no hypridle hook and no edit to `hypridle.conf` or `shell.json` is needed. `get_idle_notification` respects idle inhibitors, so a video that keeps the screen on keeps you present. Tested against a fake compositor, and against real wlroots (sway 1.10 headless).
  - Why not a hypridle `on-timeout` hook: current Omarchy no longer runs hypridle (the shell owns idle), and a hook would mean editing the user's config.
- While the screen is covered Nap polls Hyprland ten times a second once someone is typing (twice a second while nobody is), so unlocking wakes the screen's apps at once. Measured from unlock to thawed: 243 ms with the 0.25 s fallback the test environment uses.
- Never frozen, whatever the lists say: the screensaver (its window class and processes), and **1Password**, which `omarchy-system-lock` locks with `1password --lock` as the screen locks.
- Naps caused only by your absence teach smart mode nothing.
- The panel shows "Saved X while you were away" on the Apps tab and a **While away** tile in Insights. `nap status` says when you're away.

### Terminals and editors nap when they're truly idle

- Terminals and editors left the default keep-awake list. A new rule (`smartTerminals`, on) naps one only when nothing in its unit is working. It reads `/proc` for every process in the unit:
  - an **AI agent** anywhere: `claude`, `codex`, `opencode`, `aider`, `gemini`, `crush`, `omarchy-agent` and the other agents `omarchy-agent` launches, matched by comm or by the script an interpreter runs (`node /usr/bin/gemini`);
  - a **foreground job** (`tpgid == pgrp`) that isn't a shell, an editor or a key-driven TUI, plus `tail -f` and `less +F`;
  - a **known worker** (`cargo`, `make`, `ninja`, `npm`/`pnpm`/`bun`, `node`, `python`, `go`, `gcc`, `docker`, `ssh`, ...) started from a shell, in the foreground or the background. One started by an editor (a language server) doesn't count, though its CPU does;
  - a **listening TCP socket** (a dev server);
  - a **multiplexer server** another terminal is attached to;
  - **CPU** over `terminalCpuPercent` (2%), from the unit's `cpu.stat`, or **output** (`wchar`), in the last `terminalQuietSeconds` (60).
- The hidden Quake console (`special:qconsole`) is covered: an agent running there keeps working.
- Classes come from Omarchy's own terminal tags (`default/hypr/apps/terminals.lua`: Alacritty, kitty, Ghostty, foot, WezTerm, `org.omarchy.*`, `TUI.*`) and the usual editors. `nap set smartTerminals false` keeps them all awake as before.
- **Migration**, once (`configVersion` 2): if a config still holds the whole old default keep-awake list, possibly with additions, its 19 terminal and editor entries leave it, and the additions stay. A list the user cut down is theirs and isn't touched; `nap doctor` names the terminals it still holds. The old file is kept as `config.json.pre-1.5`.

### Messengers doze

- Telegram, Discord, Slack, Signal, WhatsApp, Element, Teams and the others, Omarchy's web apps included (`chrome-web.whatsapp.com__-Default`, `chrome-discord.com__channels_@me-Default`, any Chromium, Brave, Chrome or Edge `--app` class), **doze** instead of napping: frozen, but thawed for 200 ms every second.
- A breath in which the app keeps busy is stretched in 250 ms steps from a 2 s bucket that refills at 0.1 s a second. A burst (decrypting a message, showing the notification, starting a ring) finishes at once, and an app that is busy all the time stays held down (under 30% duty).
- A busy breath asks for an evaluation, and Nap now follows `pactl subscribe`, so a new audio stream (a call) holds its app awake within a second instead of at the next five-second check. That helps every app, not only messengers.
- **Why a freeze and not a `cpu.max` cap.** A hidden chat client typically uses less than 1-3% of a core in short wakeups. A cap low enough to save anything (say 1-2%) is above what it already uses, so it saves next to nothing. It also throttles exactly the bursts that matter: with a 2% cap, 100 ms of work to show a notification takes about 5 s. The kernel also limits `cpu.max.burst` to the quota, so bursting can't make up for that. A freeze removes the idle wakeups altogether, and the one-second breath bounds how late a message can be. It needs no cpu controller delegation either. Measured (below): dozing keeps the worst message round trip at 1.0 s, against 2.5 s on a plain nap, while a timer-heavy app still saves 83%.
- `messengerTier` and `messengers` are configurable; `nap set messengerTier false` makes them nap like everything else.

### Memory and battery

- **Memory**: apps asleep for `reclaimAfterMinutes` (30) hand memory back through `memory.reclaim` (Linux 5.19+), written through the same inode-bound handle as every freeze, so a recreated unit is never touched. Each step takes at most a tenth of what the app holds, or 256 MiB, once every ten minutes per app, and never goes below half of what the app held when the nap began (or 64 MiB). In the default `"pressure"` mode this happens only while memory runs short (MemAvailable under 15%, or PSI memory `some` avg10 over 10%). `"always"` and `"off"` are the other modes. Where it's unsupported, Nap notices once and stops asking. Insights shows **RAM handed back**. Verified on a real frozen cgroup: asked for 32 MiB of 64 MiB of page cache, the kernel freed 32 MiB.
- **Energy**: CPU time saved becomes energy at the measured cost of a busy core, fitted from the RAPL package counter when readable (it is root-only on many kernels) or the battery's draw while discharging, against `/proc/stat`. Until then Nap uses a typical laptop figure of 3 W. Energy saved while on battery, over the measured draw, gives **battery minutes saved**. Insights always says it's an estimate and which source it came from.

### Special workspaces (from the PR #1 review)

- Special workspaces with no id (Hyprland 0.57) and with a negative one (older) sort after every numbered workspace, so copies numbered 1, 2 stay put.
- They read **Console** and **Scratchpad** in the panel (in Persian too) and in `nap status`.
- Selectors `@qconsole`, `@console`, `@special:qconsole` and `@scratchpad` work.
- `nap go` to an app on a hidden special workspace focuses it, and if that doesn't show the workspace, toggles it the way Omarchy's bindings do (`hl.dsp.workspace.toggle_special`, then `togglespecialworkspace`) and focuses again. Only a plain workspace name is ever dispatched.
- Tests for the old format (negative id with name) and for a hidden special workspace reported as `{id: 0, name: ""}`.

### Hardening found by the new fuzz tests

- A workspace, monitor or client that isn't a JSON object, or has a non-scalar id or name, no longer crashes the refresh.
- Unknown config keys are kept, but made JSON-safe (no NaN or infinity), so a broken hand edit can't break later writes.

### Tests

- 167 Python tests and 17 panel-model tests, all passing, the real-kernel ones included (`NAP_TEST_CGROUP=1`):
  - `test_away`: lock, screensaver, display off and idle on both lock and screensaver styles; the state machine; the Wayland wire format; the client against a fake compositor and against real sway.
  - `test_terminals`: process tables for every rule, and the migration.
  - `test_messenger`: Omarchy's real web-app classes, produced by `omarchy-webapp-window-class`; the doze schedule, stretch and bucket; ANR bounds; recreated units.
  - `test_memory_energy`: the reclaim policy, real `memory.reclaim`, RAPL with counter wrap, battery draw, the fit.
  - `test_special`: the special-workspace work above.
  - `test_fuzz`: seeded fuzzing of config, malformed Hyprland JSON, process tables and the Wayland wire, plus random walks through whole sessions that check after every step: nothing on screen or playing audio is frozen, everything frozen is recorded first, 1Password and the screensaver never are, every write hits the instance it meant, and stopping thaws everything. Passes at 400 seeds.
  - `test_real15`: on the real freezer, the lock naps the app on screen and unlock wakes it within 0.5 s; a dozing messenger answers within 1.5 s (measured worst 994 ms); and six `kill -9`s of a live napd at random moments, mid-breath included, each leave nothing frozen after `--thaw-recorded`, as does the next napd's startup recovery.
- `tests/bench/bench.py`: the benchmark, with results in the README.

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
