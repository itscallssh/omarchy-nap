# Nap

**App Nap for Omarchy.** Apps you haven't looked at in a while go to sleep and use no CPU at all. They wake the moment you look at them again.

![Nap: off-screen apps sleep. One busy tab off screen: -36% power, -88% background CPU](preview.png)

Chromium on workspace 3, Discord on 5 and Obsidian on 4 all keep burning CPU while you work on workspace 1. They run timers, animations and trackers that nobody is watching. macOS has stopped this for years with App Nap. Nap brings the same thing to Omarchy, and you can see it working in the bar.

## Real numbers

One Chromium tab spinning a busy loop, parked on workspace 3, on a real laptop running on battery. Five minutes with Nap off, five minutes with Nap on, hands off the keyboard.

![Nap benchmark: 29.11 W to 18.63 W, apps CPU 101.8% to 12.3%](images/benchmark.webp)

| | Nap off | Nap on | |
|---|---:|---:|---:|
| Power draw | 29.11 W | 18.63 W | **−36%** |
| Background apps CPU | 101.8% | 12.3% | **−88%** |

That is a third of the laptop's power going to a tab nobody was looking at. Nap froze it, and the tab was back, exactly where it was, the moment the workspace came on screen. The CPU that is left is Nap's short breaths (so apps never look frozen to the system) and the apps that stayed awake on purpose.


## What it does

- **Puts apps to sleep.** An app naps once every one of its windows has been off screen for 5 minutes (you can change this from 1 to 60). Nap uses the kernel's cgroup v2 freezer, so a napping app uses no CPU and causes no wakeups. Its memory and its windows stay exactly where they were.
- **Wakes them instantly.** Switch to the workspace, open the special workspace, or pin the window, and the app is thawed in a fraction of a second.
- **Keeps the right things awake.** Nap never sleeps an app that is:
  - playing audio (Spotify, a YouTube tab)
  - using the microphone or camera (a call)
  - sharing the screen
  - downloading (more than 150 KB/s by default)
  - holding the clipboard you just copied from
  - serving other apps: a VPN or proxy (v2rayN, Nekoray, Hiddify, Clash Verge and others, found by their core such as xray, sing-box or mihomo, or by an open TUN device), or any app another app is connected to over localhost. It stays awake for 10 minutes after the last connection, because a frozen proxy would make the next request hang.
  - on your keep-awake list (OBS, Steam, Blender, Kdenlive and VMs are on it by default)
  - a terminal or editor with something working in it (see [Terminals and editors](#terminals-and-editors))
- **Lets apps breathe.** A napping app is thawed for a quarter of a second every few seconds. That is often enough to answer Hyprland's "are you alive?" ping, so you never get a "not responding" dialog. It also keeps connections from timing out and lets messages arrive. If the dialog ever does appear, Nap wakes everything and breathes longer for ten minutes.
- **Naps everything while you're away.** While the screen is locked, the screensaver is up or the display is off, every app naps after a minute, then wakes the moment you unlock. See [Away mode](#away-mode).
- **Lets messengers doze.** Telegram, Discord, Slack, Signal, WhatsApp and the other chat apps (Omarchy's web apps included) are thawed every second instead of every few, so messages, notifications and calls arrive on time. See [Messengers](#messengers).
- **Hands back memory.** Apps asleep for half an hour give some of their memory back when the system runs short. See [Memory and battery](#memory-and-battery).
- **Never leaves anything frozen.** When Nap stops, crashes, is turned off or is uninstalled, everything it froze is thawed. The record of what Nap froze is written to disk before each freeze, and an entry leaves it only once its thaw is confirmed, so the service's `ExecStopPost` (or the next start) can thaw everything even after a `kill -9` or a failed thaw. Each entry is bound to that cgroup's inode, so an app restarted at the same unit path never inherits an old freeze or thaw.

## The panel

Click the moon in the bar. The panel is a square with three tabs, and you can switch between them with `h` and `l`, or with `1`, `2` and `3`.

- **The header** shows the status (Napping, Watching, Paused or Off), a Smart badge when smart mode is on, Pause and Wake all buttons, and the on/off switch.
- **Apps** says what Nap is doing in one line, how much CPU it is freeing right now, and which conditions smart mode is reacting to (on battery, full screen, habits it has learned). Apps are grouped into Asleep, Falling asleep and Awake, and a row slides to its new group when its state changes.
  - Falling asleep: a live countdown, a progress bar, and the reason when the wait was changed ("heavy on CPU", "you come back often").
  - Asleep: how long the app has slept and the CPU time it has saved.
  - Awake: why the app is awake, with an icon, and its background CPU use.
- **Several of one app.** Every row shows the app's workspace and the title of its window, so you can tell `thesis.pdf` on workspace 3 from `notes.pdf` on workspace 6. When two or more copies of an app are open, each gets a number badge (1, 2, …), ordered by workspace, and each naps and wakes on its own. The arrow button (or `g`) jumps straight to that window, and it wakes on the way.
- **Insights** shows the CPU time saved today and in total, the naps today, what was saved while you were away, the memory handed back, the battery minutes (or watt-hours) saved with where that estimate comes from, a 24-hour chart (hover a bar to see that hour), and what Nap has learned about each app.
- **Settings** has smart mode, the base wait, away mode and its wait, smart terminals and editors, the messenger tier, handing back memory, which activities keep an app awake, and a button to forget everything Nap has learned.

## Smart mode

Smart mode is on by default. It starts from your base wait and adjusts it for each app:

| What Nap sees | What it does |
| --- | --- |
| You keep coming back to an app soon after the wait | It waits longer for that app, up to 4× the base, so the app isn't put to sleep and woken over and over |
| You leave an app alone for hours at a time | It naps that app after half the base wait |
| A nap ended less than a minute after it started | That app waits longer next time |
| An app uses a quarter of a core or more in the background | It naps that app sooner |
| The laptop is on battery | Every wait is shorter (×0.6), and much shorter (×0.35) at 20% or below |
| A full-screen window has focus | Everything else naps sooner (×0.5) |

No wait is ever shorter than one minute. What Nap learns stays on your computer in `~/.local/state/omarchy-nap/habits.json`. To clear it, run `nap forget` (or `nap forget CLASS` for one app), or use the button in Settings. To turn smart mode off, run `nap set smart false`.

It follows your theme, your font and your language, and Persian and the other right-to-left languages are mirrored. It ships in English and Persian.

**Keyboard:** `j`/`k` or the arrow keys move between rows, `h`/`l` move the slider, `Enter` wakes or naps the app under the cursor, `n` keeps it awake, `w` wakes all, `p` pauses or resumes, and `Esc` closes the panel.

**Bar icon:** left-click opens the panel, right-click turns Nap on or off (or starts it), and middle-click wakes everything. The number next to the moon is how many apps are napping.

## Away mode

On by default. Nap asks two things, both without root and without any change to your config:

- **Is the screen covered?** Read from Hyprland's own socket on every refresh, so nothing extra runs:
  - *locked*: Hyprland reports a session lock (`LOCK` in a monitor's `solitaryBlockedBy`), which is how Omarchy's lock screen and `hyprlock` both lock. On an older Hyprland without that field, a running `hyprlock` counts (a setup that kept Omarchy 3's lock).
  - *screensaver*: Omarchy's screensaver layer (`org.omarchy.screensaver`), or the older Alacritty `Screensaver` window that Omarchy 3 used.
  - *display off*: every enabled monitor reports DPMS off.
- **Is anyone there?** Nap listens for idle on the `ext-idle-notify-v1` Wayland protocol, the one `hypridle` and the Omarchy shell use. It respects idle inhibitors, so a video that keeps your screen awake keeps you "present" too.

| What Nap sees | What naps |
| --- | --- |
| The screen is covered | Every app, the ones on screen included, after `awayAfterSeconds` (60) |
| No input for `awayIdleSeconds` (120), screen still lit | Only the apps off screen, after the same short wait. Someone may still be reading what's on screen, so it stays awake. |

Everything that keeps an app awake still does: music, calls, downloads, servers, agents. Anything the lock screen or the desktop needs is never frozen, and neither is 1Password: `omarchy-system-lock` locks it with `1password --lock` the moment the screen locks. When you unlock, what's on screen wakes at once. While the screen is locked, Nap checks ten times a second once you start typing (twice a second while nobody is), and any Hyprland focus event re-checks at once. Naps that happened only because you were away teach smart mode nothing.

## Terminals and editors

Before 1.5, terminals and editors never napped, because a build or an agent might be running in them. Now they nap only when nothing in them is working. Nap reads `/proc` for every process in the app's unit, and keeps it awake while:

| Reason | What it means |
| --- | --- |
| An AI agent | `claude`, `codex`, `opencode`, `aider`, `gemini`, `crush`, Omarchy's agents and the others, anywhere in the unit (an editor's extension included). They wait on the network with almost no CPU, so CPU alone would call them idle. |
| A command | The foreground job on one of its terminals is anything but a shell, an editor or a key-driven TUI waiting for a key (`less`, `btop`, `lazygit`, `yazi`, ...). `tail -f` and `less +F` count. |
| A task | A known worker (`cargo`, `make`, `ninja`, `npm`, `node`, `python`, `go`, `docker`, `ssh`, ...) started from a shell, in the foreground or the background. Language servers an editor started don't count, though their CPU does. |
| Serving | One of its processes listens on a TCP port (a dev server). |
| Shared | It holds a `tmux`, `zellij` or `screen` server that another terminal is attached to. |
| Busy | It used more than 2% of a core (`terminalCpuPercent`), or wrote output, in the last minute (`terminalQuietSeconds`). |

This covers the hidden Quake console too: an agent running on `special:qconsole` keeps working while the console is up out of sight.

**Updating from 1.4:** if your keep-awake list is still the old default (you may have added to it), the terminals and editors move off it once. A copy of the old file is kept as `config.json.pre-1.5`. A list you cut down yourself is left as it is, and `nap doctor` says which terminals it still holds. `nap set smartTerminals false` keeps every terminal awake as before.

## Messengers

Messengers are frozen like any napping app, but they **doze**: thawed for 200 ms every second, rather than for 250 ms every two or three seconds. A message that arrives while one is frozen waits in the kernel's socket buffer and is handled within a second. A breath in which the app keeps busy is stretched, up to 2 s more, so decrypting a message and showing the notification, or starting a ring, finishes at once. A call's audio stream is caught within a second (Nap listens to `pactl subscribe`) and holds the app awake.

Why a freeze and not a CPU cap (`cpu.max`): an idle chat client already uses less than any useful cap, so a cap saves almost nothing, and it would throttle exactly the bursts that matter, so a notification would arrive late. Dozing removes the idle wakeups too. The measurements below show both.

The list (`messengers`) covers the desktop apps and the web apps from Chromium, Brave, Chrome or Edge, matched by their `--app` class, such as Omarchy's own `chrome-web.whatsapp.com__-Default` or `chrome-discord.com__channels_@me-Default`. `nap set messengerTier false` makes them nap like everything else.

## Memory and battery

**Memory.** An app that has napped for `reclaimAfterMinutes` (30) can hand memory back through the kernel's `memory.reclaim` (Linux 5.19+). It does so gently: at most a tenth of what it holds, or 256 MiB, every ten minutes, and never below half of what it held when the nap began, so its working set is still there when it wakes. By default (`"reclaim": "pressure"`) this happens only when memory runs short (under 15% available, or kernel memory pressure over 10%), so napping apps make room before the apps you're using do. `"always"` does it regardless, and `"off"` never does. Insights shows how much was handed back.

**Battery.** Nap measures CPU time saved exactly, and estimates what it is worth in energy from what one busy core costs on your machine. Nap measures that cost from the CPU package's RAPL counter when your kernel lets a user read it (many make it root-only), otherwise from the battery's draw while on battery. Until then it uses a typical laptop figure of 3 W, and the panel says which one it used. Battery minutes saved are the energy saved while on battery, divided by your battery's measured draw. They are an estimate and the panel labels them that way: CPU time isn't energy one for one.

## Measured

`tests/bench/bench.py` runs four synthetic apps in their own app units, the way uwsm launches apps, and measures each one's CPU from its cgroup's `cpu.stat` with Nap off, napping and dozing. It also measures message round trips and wake latency. One run, in a 2-CPU aarch64 Linux 6.12 VM with a fake Hyprland (not a desktop):

| App | Nap off | Napping | Saved | Dozing | Saved |
|---|---:|---:|---:|---:|---:|
| busy (spins a core) | 99.9% | 8.0% | 92% | 38.3% | 62% |
| timer (wakes every 10 ms) | 3.0% | 0.25% | 92% | 0.51% | 83% |
| idle (sleeps) | 0.00% | 0.00% | - | 0.00% | - |

- Message round trip to a frozen app (p95 / max): 2.5 s napping, **1.0 s dozing**, instant when awake.
- Wake latency, from Hyprland's workspace event to the app running again: 1 ms median, 2 ms max.
- Nap's own CPU while everything naps: 0.2% of a core (0.3% with messengers dozing).
- Over a 12 s window, the dozing busy app includes its first 2 s stretch. A messenger that never stops working settles below 30%.

Your numbers on a real desktop will differ, mostly in what your apps use while hidden. `nap proof` measures your own apps.

## Install

```bash
omarchy plugin add https://github.com/itscallssh/omarchy-nap.git --enable
```

Then click the moon and press **Start Nap**, or run:

```bash
~/.config/omarchy/plugins/io.github.itscallssh.nap/bin/nap setup
```

This installs and starts a systemd user service, `omarchy-nap.service`, which runs `bin/napd.py`. Everything runs as you. **No sudo or pkexec is required**: systemd delegates the freezer of your own app units to your user.

### Updating

```bash
omarchy plugin update io.github.itscallssh.nap --yes && ~/.config/omarchy/plugins/io.github.itscallssh.nap/bin/nap setup && omarchy restart shell
```

`--yes` skips the change list and the question, `nap setup` restarts the service, and `omarchy restart shell` loads the new panel. The old daemon thaws everything as it stops, and then the unit's `ExecStopPost` runs the new code's recovery on whatever the record still holds. That recovery runs again when the service starts, and `nap recover` runs it by hand while the service is stopped.

A record line is only removed once it is proven settled: the app was thawed and read back, its cgroup is gone, or it isn't frozen. Anything else stays and is retried, and it shows in the panel and in `nap status`. Records written by Nap 1.4.0 and earlier name only a path, so they can't show which app they meant. Nap never thaws such an app on its own: it is listed as unverified, and `nap recover --legacy` thaws it once you've checked. `nap recover` exits 0 only when it knows nothing is left, 2 when something is, and 4 when it can't tell.

### Requirements

- Omarchy 4.5 or 4.6+ with Hyprland. Apps must be launched the Omarchy way, through `uwsm-app`, which gives each app its own systemd unit. Apps started some other way are simply never touched.
- Python 3 (ships with Arch).
- Optional, each one turns on one keep-awake check: `pactl` (audio and microphone), `pw-dump` (screen sharing), `ss` (downloads and apps serving other apps) and `wl-paste` (clipboard). All ship with Omarchy.
- Optional: Linux 5.19+ with the memory controller for handing back memory (`nap doctor` says), and a Wayland compositor with `ext-idle-notify-v1` (Hyprland has it) for the idle half of away mode.

`nap doctor` checks all of this.

## Command line

```
nap status [--json]      what is napping, waiting and held awake
nap wake [APP|all]       wake an app (or all) and keep it up for a while
nap now APP              put a hidden app to sleep right away
nap go APP               jump to an app's window (it wakes on the way)
nap never CLASS          never nap this window class
nap allow CLASS          let this window class nap again
nap pause [MINUTES]      stop napping for a while (default 60)
nap resume               end a pause
nap on | off             turn Nap on or off
nap set KEY VALUE        napAfterMinutes, smart, away, awayAfterSeconds, awayIdleSeconds,
                         smartTerminals, messengerTier, reclaim (off|pressure|always),
                         reclaimAfterMinutes, keepAwake.audio, keepAwake.downloads, ...
nap setup                install and start the background service
nap uninstall            stop and remove the background service
nap doctor               check that this machine can run Nap
nap proof [SECONDS]      measure each app's real CPU use and frozen state
nap recover              thaw anything a stopped or older Nap left frozen
```

`APP` can be:

- a name or a window class, such as `folio`, for every copy of it;
- `folio#2` for the second copy (the number shown in the panel and in `nap status`);
- `folio@3` for the copy on workspace 3, or `@3` for everything on workspace 3;
- `@qconsole` (or `@console`) for what is on the Quake console, `@scratchpad` for the scratchpad;
- a unit id from `nap status --json`.

`nap go folio` asks which one when two are open. `nap go` onto the Quake console or the scratchpad opens it, the way `Super` + `` ` `` or `Super + S` would, when focusing the window alone doesn't.

An app that runs all its windows from one process (most browsers, for example) is one app to Nap: the kernel freezes processes, not windows. It naps only when none of its windows is on screen, and its row lists every workspace it has a window on. Two copies started separately are separate apps and are numbered.

To open the panel from a key binding, call `omarchy-shell io.github.itscallssh.nap toggle`.

## Settings

The settings live in `~/.config/omarchy/nap/config.json`. The panel and `nap set` edit it, and Nap picks up changes on its own.

```json
{
  "enabled": true,
  "napAfterMinutes": 5,
  "breatheMs": 250,
  "downloadKBps": 150,
  "keepAwake": { "audio": true, "camera": true, "microphone": true, "screenShare": true, "downloads": true, "clipboard": true, "serving": true },
  "neverNap": ["steam", "com.obsproject.Studio", "obs", "org.kde.kdenlive", "blender", "virt-manager", "VirtualBox*"],
  "away": true, "awayAfterSeconds": 60, "awayIdleSeconds": 120,
  "smartTerminals": true, "terminals": ["Alacritty", "kitty", "com.mitchellh.ghostty", "org.omarchy.*", "TUI.*", "code", "jetbrains-*", "..."],
  "terminalCpuPercent": 2, "terminalQuietSeconds": 60,
  "messengerTier": true, "messengers": ["org.telegram.desktop", "discord", "Slack", "signal", "*web.whatsapp.com_*", "..."],
  "messengerBreatheEvery": 1.0, "messengerBreatheMs": 200,
  "reclaim": "pressure", "reclaimAfterMinutes": 30
}
```

`neverNap`, `terminals` and `messengers` take window classes, with `*` wildcards. `hyprctl clients` shows an app's class. The keep-awake list wins over the other two.

## How it works

`napd` watches Hyprland's event socket for workspace, window and monitor changes. It maps each window's process to its systemd app unit, and freezes and thaws that unit by writing `cgroup.freeze`. Only units under your own `app.slice` are ever frozen. A unit that holds a part of the desktop (the shell, PipeWire, the portal, the polkit agent) is never frozen. CPU saved is measured from each unit's `cpu.stat`: Nap compares what the app used in the background while awake with what it used while napping.

The panel only reads `$XDG_RUNTIME_DIR/omarchy-nap/state.json`. That file is watched, not polled, and is written only when something changes. Commands go through `bin/nap` to a private socket in the same directory.

## Remove

```bash
~/.config/omarchy/plugins/io.github.itscallssh.nap/bin/nap uninstall
omarchy plugin remove io.github.itscallssh.nap
```

`nap uninstall` thaws everything and removes the service. Your settings stay in `~/.config/omarchy/nap/` until you delete that folder.

## Development

```bash
tests/run.sh                         # unit, state-machine and fuzz tests, and the panel's model
NAP_TEST_CGROUP=1 tests/run.sh       # plus the real-kernel tests: freezer, memory.reclaim, kill -9 recovery
                                     # (use a VM: they need root to lay out an app.slice)
NAP_FUZZ_SEEDS=400 tests/run.sh      # a longer fuzz run
python3 tests/bench/bench.py         # the benchmark above (sudo, in a VM)
node tests/model.test.js             # the panel's model
OMARCHY_PATH=~/.local/share/omarchy tools/look.sh tests/fixtures/busy.json /tmp/nap.png tokyo-night en
```

`tools/look.sh` renders the bar icon with its panel open, from a state file, in any theme and language. `tests/fixtures/away.json` shows the 1.5 states: dozing messengers, a terminal held by an agent on the console, and savings while away.

The fuzz tests are seeded, so a failure replays exactly. They feed napd random configs, malformed Hyprland replies and random sessions (locks, screensavers, display off, idle, workspace switches, audio, terminal jobs, unit recreation, messenger breaths), and check after every step that nothing on screen or playing audio is frozen, that everything frozen is in the recovery record, that 1Password and the screensaver never are, and that stopping thaws everything.

The [roadmap](ROADMAP.md) lists what comes next.

## License

MIT © 2026 Saman Shirdel
