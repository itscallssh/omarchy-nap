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
  downloads: true, clipboard: true, serving: true, woken: true, protected: true, empty: true,
  error: true, paused: true, off: true,
  // Terminals and editors (bin/terminals.py)
  terminal: true, agent: true, job: true, build: true, busy: true, shared: true, split: true, unsure: true
}

var AWAY_WHY = { locked: true, screensaver: true, displayOff: true, idle: true }
var ENERGY_SOURCES = { rapl: true, battery: true, typical: true }
var RECLAIM_MODES = { off: true, pressure: true, always: true }

var FACTORS = {
  "habit.longer": true, "habit.sooner": true, restless: true, heavy: true,
  battery: true, lowBattery: true, focus: true, away: true
}

function cleanFactors(list) {
  var out = []
  if (!Array.isArray(list)) return out
  for (var i = 0; i < list.length && out.length < 6; i++)
    if (FACTORS[list[i]] && out.indexOf(list[i]) < 0) out.push(list[i])
  return out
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
    var labels = []
    if (Array.isArray(a.workspaceLabels)) {
      for (var wl = 0; wl < a.workspaceLabels.length && wl < 12; wl++) labels.push(cleanText(a.workspaceLabels[wl], 40))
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
      never: a.never === true,
      waitSeconds: clampInt(a.waitSeconds, 0, 86400, 0),
      factors: cleanFactors(a.factors),
      instance: clampInt(a.instance, 1, 999, 1),
      instances: clampInt(a.instances, 1, 999, 1),
      title: cleanText(a.title, 80),
      tier: a.tier === "doze" ? "doze" : "",
      terminal: a.terminal === true,
      holder: cleanText(a.holder, 40),
      neverBy: cleanText(a.neverBy, 40),
      confirmed: a.confirmed !== false,
      shared: cleanText(a.shared, 60),
      awayNap: a.awayNap === true,
      reclaimed: clampInt(a.reclaimed, 0, 1e13, 0),
      workspaceLabels: labels
    })
  }
  var keep = data.keepAwake && typeof data.keepAwake === "object" ? data.keepAwake : {}
  var power = data.power && typeof data.power === "object" ? data.power : {}
  var habits = []
  var srcHabits = Array.isArray(data.habits) ? data.habits : []
  for (var k = 0; k < srcHabits.length && habits.length < 8; k++) {
    var hb = srcHabits[k]
    if (!hb || typeof hb !== "object") continue
    habits.push({
      klass: cleanText(hb.klass, 120),
      name: cleanText(hb.name, 120) || cleanText(hb.klass, 120) || "?",
      returns: clampInt(hb.returns, 0, 1e6, 0),
      typicalGap: clampInt(hb.typicalGap, 0, 7 * 86400, 0),
      learnedWait: clampInt(hb.learnedWait, 0, 86400, 0),
      naps: clampInt(hb.naps, 0, 1e9, 0),
      factors: cleanFactors(hb.factors)
    })
  }
  return {
    smart: data.smart !== false,
    focus: data.focus === true,
    power: { onBattery: power.onBattery === true, percent: clampInt(power.percent, -1, 100, -1) },
    habits: habits,
    running: true,
    version: cleanText(data.version, 20),
    enabled: data.enabled !== false,
    pausedUntil: clampInt(data.pausedUntil, 0, 4102444800, 0),
    napAfterMinutes: clampInt(data.napAfterMinutes, 1, 240, 5),
    keepAwake: {
      audio: keep.audio !== false, camera: keep.camera !== false, microphone: keep.microphone !== false,
      screenShare: keep.screenShare !== false, downloads: keep.downloads !== false, clipboard: keep.clipboard !== false,
      serving: keep.serving !== false
    },
    breatheEvery: Math.max(0, Number(data.breatheEvery) || 0),
    breatheMs: clampInt(data.breatheMs, 0, 5000, 250),
    napping: clampInt(data.napping, 0, 999, 0),
    todaySaved: clampInt(data.todaySaved, 0, 1e9, 0),
    todayNaps: clampInt(data.todayNaps, 0, 1e9, 0),
    totalSaved: clampInt(data.totalSaved, 0, 1e12, 0),
    backgroundCpu: clampInt(data.backgroundCpu, 0, 64000, 0),
    hours: hours,
    apps: apps,
    away: parseAway(data.away),
    smartTerminals: data.smartTerminals !== false,
    messengerTier: data.messengerTier !== false,
    dozing: clampInt(data.dozing, 0, 999, 0),
    memory: parseMemory(data.memory),
    energy: parseEnergy(data.energy)
  }
}

function parseAway(raw) {
  var a = raw && typeof raw === "object" ? raw : {}
  return {
    enabled: a.enabled !== false,
    active: a.active === true,
    why: AWAY_WHY[a.why] ? a.why : "",
    since: clampInt(a.since, 0, 4102444800, 0),
    afterSeconds: clampInt(a.afterSeconds, 10, 3600, 60),
    idleSeconds: clampInt(a.idleSeconds, 30, 3600, 120),
    savedToday: clampInt(a.savedToday, 0, 1e9, 0),
    savedTotal: clampInt(a.savedTotal, 0, 1e12, 0),
    napsToday: clampInt(a.napsToday, 0, 1e9, 0)
  }
}

function parseMemory(raw) {
  var m = raw && typeof raw === "object" ? raw : {}
  return {
    reclaim: RECLAIM_MODES[m.reclaim] ? m.reclaim : "pressure",
    supported: m.supported === true ? true : (m.supported === false ? false : null),
    freedToday: clampInt(m.freedToday, 0, 1e15, 0),
    freedTotal: clampInt(m.freedTotal, 0, 1e15, 0),
    freedNow: clampInt(m.freedNow, 0, 1e15, 0),
    napping: clampInt(m.napping, 0, 1e15, 0)
  }
}

function parseEnergy(raw) {
  var e = raw && typeof raw === "object" ? raw : {}
  var num = function(v, hi) { var n = Number(v); return isFinite(n) && n >= 0 ? Math.min(n, hi) : 0 }
  return {
    source: ENERGY_SOURCES[e.source] ? e.source : "typical",
    wattsPerCore: num(e.wattsPerCore, 100),
    todayWh: num(e.todayWh, 1e6),
    totalWh: num(e.totalWh, 1e9),
    batteryDrawW: num(e.batteryDrawW, 500),
    batteryMinutesToday: num(e.batteryMinutesToday, 1e5)
  }
}

// 1.2 GB, 340 MB, 12 KB: binary multiples, one decimal under ten.
function bytesText(bytes, formatNumber, units) {
  var f = formatNumber || function(n) { return String(n) }
  var u = units || { b: "%1 B", kb: "%1 KB", mb: "%1 MB", gb: "%1 GB" }
  var n = Math.max(0, Number(bytes) || 0)
  var steps = [["gb", 1073741824], ["mb", 1048576], ["kb", 1024]]
  for (var i = 0; i < steps.length; i++) {
    if (n >= steps[i][1]) {
      var v = n / steps[i][1]
      var shown = v < 10 ? Math.round(v * 10) / 10 : Math.round(v)
      return u[steps[i][0]].replace("%1", f(shown))
    }
  }
  return u.b.replace("%1", f(Math.round(n)))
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

// Away waits the slider walks through, in seconds.
var AWAY_STEPS = [15, 30, 45, 60, 90, 120, 180, 300, 600]

function nudgeAway(current, delta) {
  var i = 0
  while (i < AWAY_STEPS.length - 1 && AWAY_STEPS[i] < current) i++
  return AWAY_STEPS[Math.max(0, Math.min(AWAY_STEPS.length - 1, i + delta))]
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
// What the keyboard cursor walks through on each tab.
var KEEP_KEYS = ["audio", "microphone", "camera", "screenShare", "downloads", "clipboard", "serving"]

function cursorTargets(appCount, tab, awayOn) {
  var list = []
  if (tab === "settings") {
    list.push({ kind: "smart", index: 0 })
    list.push({ kind: "slider", index: 0 })
    list.push({ kind: "away", index: 0 })
    if (awayOn !== false) list.push({ kind: "awaySlider", index: 0 })
    list.push({ kind: "terminals", index: 0 })
    list.push({ kind: "messengers", index: 0 })
    list.push({ kind: "reclaim", index: 0 })
    for (var k = 0; k < KEEP_KEYS.length; k++) list.push({ kind: "keep", index: k, key: KEEP_KEYS[k] })
    list.push({ kind: "forget", index: 0 })
    return list
  }
  if (tab === "insights") return list
  list.push({ kind: "pause", index: 0 })
  list.push({ kind: "wake", index: 0 })
  for (var i = 0; i < appCount; i++) list.push({ kind: "app", index: i })
  return list
}

// The panel's tabs, in order.
var TABS = ["apps", "insights", "settings"]

function nextTab(tab, delta) {
  var i = TABS.indexOf(tab)
  if (i < 0) i = 0
  return TABS[(i + delta + TABS.length) % TABS.length]
}

function moveCursor(current, delta, count) {
  if (count <= 0) return -1
  if (current < 0) return delta > 0 ? 0 : count - 1
  return Math.max(0, Math.min(count - 1, current + delta))
}

// The panel shows apps in three groups, in this order.
function groupOf(app) {
  if (!app) return "awake"
  if (app.status === "napping") return "napping"
  if (app.status === "waiting") return "waiting"
  return "awake"
}

var GROUP_ORDER = { napping: 0, waiting: 1, awake: 2 }
var AWAKE_ORDER = { held: 0, visible: 1 }

// Napping apps longest asleep first, waiting apps soonest first, then the
// awake ones: held for a reason, on screen, and kept awake last. Ties keep
// napd's order, so rows don't shuffle between updates.
function sortApps(apps) {
  var list = (apps || []).map(function(app, i) { return { app: app, i: i } })
  list.sort(function(a, b) {
    var ga = GROUP_ORDER[groupOf(a.app)]
    var gb = GROUP_ORDER[groupOf(b.app)]
    if (ga !== gb) return ga - gb
    if (ga === 0 && a.app.nappedSince !== b.app.nappedSince) return a.app.nappedSince - b.app.nappedSince
    if (ga === 1 && a.app.napAt !== b.app.napAt) return a.app.napAt - b.app.napAt
    if (ga === 2) {
      var na = a.app.never ? 2 : (AWAKE_ORDER[a.app.status] || 0)
      var nb = b.app.never ? 2 : (AWAKE_ORDER[b.app.status] || 0)
      if (na !== nb) return na - nb
    }
    return a.i - b.i
  })
  return list.map(function(x) { return x.app })
}

function groupCounts(apps) {
  var out = { napping: 0, waiting: 0, awake: 0 }
  for (var i = 0; i < (apps || []).length; i++) out[groupOf(apps[i])]++
  return out
}

// What the napping apps were using in the background before they slept, in
// percent of one CPU core: what Nap is freeing right now.
function freedCpu(apps) {
  var total = 0
  for (var i = 0; i < (apps || []).length; i++)
    if (apps[i].status === "napping") total += Math.max(0, Number(apps[i].backgroundCpu) || 0)
  return Math.round(total)
}

// The start of the hour that chart bar `index` (0..23, 23 = this hour) covers.
function hourStart(index, nowSec) {
  var d = new Date(nowSec * 1000)
  d.setMinutes(0, 0, 0)
  d.setHours(d.getHours() - (23 - index))
  return d
}
