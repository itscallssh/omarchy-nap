# Changelog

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
