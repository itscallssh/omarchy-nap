# Nap roadmap

## 1.0: shipped

- [x] `napd`: cgroup v2 freezer per app unit, driven by Hyprland's event socket
- [x] Instant wake when any window of the app is on screen (workspace, special workspace, pinned, a second monitor)
- [x] Breathing below Hyprland's not-responding threshold, read live from `misc:anr_missed_pings`
- [x] Stays awake for audio, microphone, camera, screen sharing, downloads and the clipboard owner
- [x] Keep-awake list with wildcards. Terminals, editors, OBS, Steam and VMs are on it by default
- [x] Safe by construction: only `app.slice` units, never one holding a part of the desktop, everything thawed on stop and crash
- [x] CPU-saved accounting from `cpu.stat`, with today's total and a 24-hour history
- [x] Panel: hero, stats, 24-hour chart, app rows with countdown rings, wait slider, pause and wake-all, full keyboard control
- [x] English and Persian, with right-to-left mirroring
- [x] `nap` CLI, systemd user service, `nap doctor`
- [x] Tests: daemon (real kernel freezer), CLI and panel model; `tools/look.sh` renders the panel headless

## 1.1 and 1.2: shipped

- [x] 1.1: redesigned panel with groups, countdown bars, reason icons and a chart readout
- [x] 1.2: smart mode, with a learned wait per app, restless-nap detection, sooner naps for heavy apps, on battery and during full-screen focus
- [x] 1.2: square panel with Apps, Insights and Settings tabs, animated pages and rows
- [x] 1.2: shorter waits on battery, read from `/sys/class/power_supply`
- [x] 1.2: lifetime total in Insights

## 1.4: smarter keep-awake

- [x] Keep VPNs, proxies and local servers other apps use awake (1.4.0)
- [ ] Manual per-app wait times ("Discord after 2 minutes, Chromium after 15"), on top of the learned ones
- [ ] Recognize a running build or test in an editor's terminal by its CPU pattern, so editors can leave the default keep-awake list
- [ ] Hold an app awake while it shows a notification you haven't read
- [ ] Gamescope and Steam game detection, so games never nap even when they're windowed
- [ ] Keep awake while a file in the app is uploading (outgoing traffic, not only downloads)

## 1.5: battery and power

- [ ] Estimated battery minutes saved, from RAPL package power where available
- [ ] A "deep nap" mode on battery: longer breaths for apps that have been asleep for an hour

## 1.5: more of the panel

- [ ] Weekly view in the chart
- [ ] Hover a row to see its windows and their workspaces
- [ ] Drag an app from the list onto keep-awake
- [ ] A small "just woke" flash on rows woken by a workspace switch
- [ ] More translations: German, Spanish, French, Portuguese, Turkish, Arabic, Russian, Chinese, Japanese

## 1.6: reach

- [ ] Memory pressure mode: apps that have napped for a long time are the first to hand back cache under pressure (`memory.reclaim`)
- [ ] Optional per-app CPU cap instead of a full freeze, for apps that must keep ticking
- [ ] Integration with Omarchy's Agents panel, so AI agents running in a terminal can opt in

## Never

- Killing or restarting apps. Nap only pauses and resumes them, and a napping app keeps all its state.
- Touching anything outside your own user session, or anything that needs root.
