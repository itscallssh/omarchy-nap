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
  - on your keep-awake list (terminals, editors, OBS, Steam and VMs are on it by default)
- **Lets apps breathe.** A napping app is thawed for a quarter of a second every few seconds. That is often enough to answer Hyprland's "are you alive?" ping, so you never get a "not responding" dialog. It also keeps connections from timing out and lets messages arrive. If the dialog ever does appear, Nap wakes everything and breathes longer for ten minutes.
- **Never leaves anything frozen.** When Nap stops, crashes, is turned off or is uninstalled, everything it froze is thawed. The service's `ExecStopPost` thaws from a record file even after a `kill -9`.

## The panel

Click the moon in the bar.

- **At the top:** what Nap is doing in one line ("3 apps are asleep"), how much CPU that frees right now, a status pill and an on/off switch.
- **Today:** apps asleep now, CPU time saved today, and naps today.
- **Last 24 hours:** CPU time saved in each hour. Hover a bar to see that hour, or read the peak.
- **Apps,** in three groups:
  - **Asleep:** how long each app has slept and the CPU time it has saved.
  - **Falling asleep:** a live countdown and a bar that fills as the nap gets closer.
  - **Awake:** why each app is awake (playing audio, on a call, sharing the screen, downloading, kept awake), with an icon, and how much CPU it uses in the background.
  - The sun or zz button wakes an app, or puts it to sleep now. The cup button keeps an app awake for good, or lets it nap again.
- **Nap after:** a slider from 1 to 60 minutes.
- **Pause 1h** and **Wake all**.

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

### Requirements

- Omarchy 4.5 or 4.6+ with Hyprland. Apps must be launched the Omarchy way, through `uwsm-app`, which gives each app its own systemd unit. Apps started some other way are simply never touched.
- Python 3 (ships with Arch).
- Optional, each one turns on one keep-awake check: `pactl` (audio and microphone), `pw-dump` (screen sharing), `ss` (downloads) and `wl-paste` (clipboard). All ship with Omarchy.

`nap doctor` checks all of this.

## Command line

```
nap status [--json]      what is napping, waiting and held awake
nap wake [APP|all]       wake an app (or all) and keep it up for a while
nap now APP              put a hidden app to sleep right away
nap never CLASS          never nap this window class
nap allow CLASS          let this window class nap again
nap pause [MINUTES]      stop napping for a while (default 60)
nap resume               end a pause
nap on | off             turn Nap on or off
nap set KEY VALUE        napAfterMinutes, keepAwake.audio, keepAwake.downloads, ...
nap setup                install and start the background service
nap uninstall            stop and remove the background service
nap doctor               check that this machine can run Nap
```

To open the panel from a key binding, call `omarchy-shell io.github.itscallssh.nap toggle`.

## Settings

The settings live in `~/.config/omarchy/nap/config.json`. The panel and `nap set` edit it, and Nap picks up changes on its own.

```json
{
  "enabled": true,
  "napAfterMinutes": 5,
  "breatheMs": 250,
  "downloadKBps": 150,
  "keepAwake": { "audio": true, "camera": true, "microphone": true, "screenShare": true, "downloads": true, "clipboard": true },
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
NAP_TEST_CGROUP=1 tests/run.sh       # plus the real-freezer tests (use a VM: they need sudo to lay out an app.slice)
node tests/model.test.js             # the panel's model
OMARCHY_PATH=~/.local/share/omarchy tools/look.sh tests/fixtures/busy.json /tmp/nap.png tokyo-night en
```

`tools/look.sh` renders the bar icon with its panel open, from a state file, in any theme and language.

The [roadmap](ROADMAP.md) lists what comes next.

## License

MIT © 2026 Saman Shirdel
