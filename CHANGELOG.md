# Changelog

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
