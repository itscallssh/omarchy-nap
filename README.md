# Nap

**App Nap for Omarchy.** Apps you haven't looked at in a while go to sleep and use no CPU at all. They wake the moment you look at them again.

![Nap's panel](preview.png)

Chromium on workspace 3, Discord on 5 and Obsidian on 4 all keep burning CPU while you work on workspace 1. They run timers, animations and trackers that nobody is watching. macOS has stopped this for years with App Nap. Nap brings the same thing to Omarchy, and you can see it working in the bar.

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
  - on your keep-awake list (terminals, editors, OBS, Steam and VMs are on it by default)
- **Lets apps breathe.** A napping app is thawed for a quarter of a second every few seconds. That is often enough to answer Hyprland's "are you alive?" ping, so you never get a "not responding" dialog. It also keeps connections from timing out and lets messages arrive. If the dialog ever does appear, Nap wakes everything and breathes longer for ten minutes.
- **Never leaves anything frozen.** When Nap stops, crashes, is turned off or is uninstalled, everything it froze is thawed. The record of what Nap froze is written to disk before each freeze, and an entry leaves it only once its thaw is confirmed, so the service's `ExecStopPost` (or the next start) can thaw everything even after a `kill -9` or a failed thaw. Each entry is bound to that cgroup's inode, so an app restarted at the same unit path never inherits an old freeze or thaw.

## The panel

Click the moon in the bar. The panel is a square with three tabs, and you can switch between them with `h` and `l`, or with `1`, `2` and `3`.

- **The header** shows the status (Napping, Watching, Paused or Off), a Smart badge when smart mode is on, Pause and Wake all buttons, and the on/off switch.
- **Apps** says what Nap is doing in one line, how much CPU it is freeing right now, and which conditions smart mode is reacting to (on battery, full screen, habits it has learned). Apps are grouped into Asleep, Falling asleep and Awake, and a row slides to its new group when its state changes.
  - Falling asleep: a live countdown, a progress bar, and the reason when the wait was changed ("heavy on CPU", "you come back often").
  - Asleep: how long the app has slept and the CPU time it has saved.
  - Awake: why the app is awake, with an icon, and its background CPU use.
- **Several of one app.** Every row shows the app's workspace and the title of its window, so you can tell `thesis.pdf` on workspace 3 from `notes.pdf` on workspace 6. When two or more copies of an app are open, each gets a number badge (1, 2, …), ordered by workspace, and each naps and wakes on its own. The arrow button (or `g`) jumps straight to that window, and it wakes on the way.
- **Insights** shows the CPU time saved today and in total, the naps today, a 24-hour chart (hover a bar to see that hour), and what Nap has learned about each app.
- **Settings** has smart mode, the base wait, which activities keep an app awake, and a button to forget everything Nap has learned.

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
nap set KEY VALUE        napAfterMinutes, keepAwake.audio, keepAwake.downloads, ...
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
- a unit id from `nap status --json`.

`nap go folio` asks which one when two are open.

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
  "neverNap": ["Alacritty", "kitty", "com.mitchellh.ghostty", "code", "jetbrains-*", "steam", "obs"]
}
```

`neverNap` takes window classes, with `*` wildcards. `hyprctl clients` shows an app's class.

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
tests/run.sh                         # unit tests
NAP_TEST_CGROUP=1 tests/run.sh       # plus the real-freezer tests (use a VM: they need root to lay out an app.slice)
node tests/model.test.js             # the panel's model
OMARCHY_PATH=~/.local/share/omarchy tools/look.sh tests/fixtures/busy.json /tmp/nap.png tokyo-night en
```

`tools/look.sh` renders the bar icon with its panel open, from a state file, in any theme and language.

The [roadmap](ROADMAP.md) lists what comes next.

## License

MIT © 2026 Saman Shirdel
