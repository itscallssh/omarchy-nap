.pragma library

// Pure helpers for the Nap panel: no QML types, so they can be tested with
// node (tests/model.test.js).

var STATE_VERSION = 1

function clampInt(value, low, high, fallback) {
  var n = Number(value)
  if (!isFinite(n)) return fallback
  n = Math.round(n)
  return Math.max(low, Math.min(high, n))
}

function cleanText(value, max) {
  var s = value === undefined || value === null ? "" : String(value)
  // Control characters never reach a label.
  s = s.replace(/[\u0000-\u001f\u007f]/g, " ")
  return s.length > max ? s.slice(0, max) : s
}

var STATUSES = { napping: true, waiting: true, held: true, visible: true }
var REASONS = {
  never: true, audio: true, microphone: true, camera: true, screenShare: true,
  downloads: true, clipboard: true, woken: true, protected: true, empty: true,
  error: true, paused: true, off: true
}

// The daemon's state file, bounded and validated. Anything malformed comes
// back as a stopped daemon rather than a half-drawn panel.
function parseState(raw) {
  var data
  try { data = JSON.parse(raw || "") } catch (e) { return { running: false } }
  if (!data || typeof data !== "object" || data.running !== true) return { running: false }
  var hours = []
  var srcHours = Array.isArray(data.hours) ? data.hours : []
  for (var h = 0; h < 24; h++) hours.push(clampInt(srcHours[h], 0, 86400, 0))
  var apps = []
  var src = Array.isArray(data.apps) ? data.apps : []
  for (var i = 0; i < src.length && apps.length < 64; i++) {
    var a = src[i]
    if (!a || typeof a !== "object") continue
    var status = STATUSES[a.status] ? a.status : "visible"
    var reason = REASONS[a.reason] ? a.reason : ""
    var workspaces = []
    if (Array.isArray(a.workspaces)) {
      for (var w = 0; w < a.workspaces.length && w < 12; w++) workspaces.push(cleanText(a.workspaces[w], 40))
    }
    apps.push({
      id: cleanText(a.id, 200),
      name: cleanText(a.name, 120) || "?",
      klass: cleanText(a.klass, 120),
      windows: clampInt(a.windows, 0, 999, 0),
      workspaces: workspaces,
      status: status,
      reason: reason,
      napAt: clampInt(a.napAt, 0, 4102444800, 0),
      nappedSince: clampInt(a.nappedSince, 0, 4102444800, 0),
      savedSeconds: clampInt(a.savedSeconds, 0, 1e9, 0),
      backgroundCpu: clampInt(a.backgroundCpu, 0, 6400, 0),
      never: a.never === true
    })
  }
  var keep = data.keepAwake && typeof data.keepAwake === "object" ? data.keepAwake : {}
  return {
    running: true,
    version: cleanText(data.version, 20),
    enabled: data.enabled !== false,
    pausedUntil: clampInt(data.pausedUntil, 0, 4102444800, 0),
    napAfterMinutes: clampInt(data.napAfterMinutes, 1, 240, 5),
    keepAwake: {
      audio: keep.audio !== false, camera: keep.camera !== false, microphone: keep.microphone !== false,
      screenShare: keep.screenShare !== false, downloads: keep.downloads !== false, clipboard: keep.clipboard !== false
    },
    breatheEvery: Math.max(0, Number(data.breatheEvery) || 0),
    breatheMs: clampInt(data.breatheMs, 0, 5000, 250),
    napping: clampInt(data.napping, 0, 999, 0),
    todaySaved: clampInt(data.todaySaved, 0, 1e9, 0),
    todayNaps: clampInt(data.todayNaps, 0, 1e9, 0),
    totalSaved: clampInt(data.totalSaved, 0, 1e12, 0),
    backgroundCpu: clampInt(data.backgroundCpu, 0, 64000, 0),
    hours: hours,
    apps: apps
  }
}

// "45s", "12m", "1h 05m": short, for rows and tiles. Numbers go through
// `formatNumber` so they take the language's digits.
function shortDuration(seconds, formatNumber, units) {
  var s = Math.max(0, Math.floor(Number(seconds) || 0))
  var f = formatNumber || function(n) { return String(n) }
  var u = units || { s: "%1s", m: "%1m", h: "%1h %2m" }
  if (s < 60) return u.s.replace("%1", f(s))
  if (s < 3600) return u.m.replace("%1", f(Math.floor(s / 60)))
  var mins = Math.floor((s % 3600) / 60)
  return u.h.replace("%1", f(Math.floor(s / 3600))).replace("%2", (mins < 10 ? f(0) : "") + f(mins))
}

// "2:05" for a countdown.
function clock(seconds, formatNumber) {
  var s = Math.max(0, Math.floor(Number(seconds) || 0))
  var f = formatNumber || function(n) { return String(n) }
  var m = Math.floor(s / 60)
  var r = s % 60
  return f(m) + ":" + (r < 10 ? f(0) : "") + f(r)
}

// 0..1: how far a waiting app is through its wait.
function waitProgress(app, nowSec, napAfterMinutes) {
  if (!app || app.status !== "waiting" || !app.napAt) return 0
  var wait = Math.max(60, (napAfterMinutes || 5) * 60)
  var left = Math.max(0, app.napAt - nowSec)
  return Math.max(0, Math.min(1, 1 - left / wait))
}

// What the bar icon's tooltip and the hero caption lead with.
function mode(state, nowSec) {
  if (!state || !state.running) return "stopped"
  if (!state.enabled) return "off"
  if (state.pausedUntil && state.pausedUntil > nowSec) return "paused"
  return state.napping > 0 ? "napping" : "watching"
}

// The 24 hourly buckets scaled to 0..1 against the tallest; an empty day
// stays flat rather than dividing by zero.
function bars(hours) {
  var out = []
  var max = 0
  for (var i = 0; i < 24; i++) max = Math.max(max, Number(hours && hours[i]) || 0)
  for (var j = 0; j < 24; j++) out.push(max > 0 ? (Number(hours[j]) || 0) / max : 0)
  return out
}

// Cursor targets, top to bottom: each app row, then the slider, then the
// footer buttons. Kept here so the keyboard model is testable.
function cursorTargets(appCount) {
  var list = []
  for (var i = 0; i < appCount; i++) list.push({ kind: "app", index: i })
  list.push({ kind: "slider", index: 0 })
  list.push({ kind: "pause", index: 0 })
  list.push({ kind: "wake", index: 0 })
  return list
}

function moveCursor(current, delta, count) {
  if (count <= 0) return -1
  if (current < 0) return delta > 0 ? 0 : count - 1
  return Math.max(0, Math.min(count - 1, current + delta))
}
