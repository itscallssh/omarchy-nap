// node tests/model.test.js
const fs = require("fs")
const path = require("path")
const assert = require("assert")

const src = fs.readFileSync(path.join(__dirname, "..", "Model.js"), "utf8").replace(".pragma library", "")
const M = new Function(src + "\nreturn { parseState, shortDuration, clock, waitProgress, mode, bars, cursorTargets, moveCursor, cleanText, groupOf, sortApps, groupCounts, freedCpu, hourStart, nextTab, cleanFactors, bytesText, nudgeAway, AWAY_STEPS, parseAway, parseMemory, parseEnergy }")()

let passed = 0
function test(name, fn) { fn(); passed++; console.log("ok - " + name) }

test("garbage is a stopped daemon", () => {
  assert.deepStrictEqual(M.parseState(""), { running: false })
  assert.deepStrictEqual(M.parseState("{"), { running: false })
  assert.deepStrictEqual(M.parseState("[]"), { running: false })
  assert.deepStrictEqual(M.parseState('{"running":"yes"}'), { running: false })
})

test("state is bounded and cleaned", () => {
  const apps = []
  for (let i = 0; i < 200; i++) apps.push({ name: "x".repeat(500) + "\n\u0007", status: "evil", reason: "rm -rf", windows: 1e9, napAt: -5, workspaces: new Array(50).fill("w") })
  const s = M.parseState(JSON.stringify({ running: true, apps, hours: [1, "2", null, -4], napAfterMinutes: 99999, todaySaved: "nan" }))
  assert.strictEqual(s.apps.length, 64)
  assert.strictEqual(s.apps[0].name.length, 120)
  assert.ok(!/[\n\u0007]/.test(s.apps[0].name))
  assert.strictEqual(s.apps[0].status, "visible")
  assert.strictEqual(s.apps[0].reason, "")
  assert.strictEqual(s.apps[0].windows, 999)
  assert.strictEqual(s.apps[0].napAt, 0)
  assert.strictEqual(s.apps[0].workspaces.length, 12)
  assert.strictEqual(s.hours.length, 24)
  assert.deepStrictEqual(s.hours.slice(0, 4), [1, 2, 0, 0])
  assert.strictEqual(s.napAfterMinutes, 240)
  assert.strictEqual(s.todaySaved, 0)
})

test("markup stays text", () => {
  const s = M.parseState(JSON.stringify({ running: true, apps: [{ name: "<img src=https://x>", status: "napping" }] }))
  assert.strictEqual(s.apps[0].name, "<img src=https://x>")
})

test("durations", () => {
  assert.strictEqual(M.shortDuration(0), "0s")
  assert.strictEqual(M.shortDuration(59.9), "59s")
  assert.strictEqual(M.shortDuration(60), "1m")
  assert.strictEqual(M.shortDuration(3599), "59m")
  assert.strictEqual(M.shortDuration(3600), "1h 00m")
  assert.strictEqual(M.shortDuration(3600 + 5 * 60), "1h 05m")
  assert.strictEqual(M.shortDuration(-10), "0s")
  const fa = n => String(n).replace(/\d/g, d => "۰۱۲۳۴۵۶۷۸۹"[d])
  assert.strictEqual(M.shortDuration(7385, fa, { s: "%1 ث", m: "%1 د", h: "%1 س %2 د" }), "۲ س ۰۳ د")
})

test("countdown clock pads seconds in any digits", () => {
  assert.strictEqual(M.clock(125), "2:05")
  assert.strictEqual(M.clock(60), "1:00")
  assert.strictEqual(M.clock(-3), "0:00")
  const fa = n => String(n).replace(/\d/g, d => "۰۱۲۳۴۵۶۷۸۹"[d])
  assert.strictEqual(M.clock(125, fa), "۲:۰۵")
})

test("wait progress", () => {
  const app = { status: "waiting", napAt: 1000 }
  assert.strictEqual(M.waitProgress(app, 1000 - 300, 5), 0)
  assert.strictEqual(M.waitProgress(app, 1000 - 150, 5), 0.5)
  assert.strictEqual(M.waitProgress(app, 1200, 5), 1)
  assert.strictEqual(M.waitProgress({ status: "napping", napAt: 1000 }, 900, 5), 0)
})

test("mode", () => {
  assert.strictEqual(M.mode({ running: false }, 0), "stopped")
  assert.strictEqual(M.mode({ running: true, enabled: false }, 0), "off")
  assert.strictEqual(M.mode({ running: true, enabled: true, pausedUntil: 50 }, 10), "paused")
  assert.strictEqual(M.mode({ running: true, enabled: true, pausedUntil: 5 }, 10), "watching")
  assert.strictEqual(M.mode({ running: true, enabled: true, napping: 2 }, 10), "napping")
})

test("bars", () => {
  assert.deepStrictEqual(M.bars([]), new Array(24).fill(0))
  const b = M.bars([0, 50, 100].concat(new Array(21).fill(0)))
  assert.strictEqual(b[1], 0.5)
  assert.strictEqual(b[2], 1)
})

test("keyboard cursor", () => {
  const t = M.cursorTargets(3, "apps")
  assert.deepStrictEqual(t.map(x => x.kind), ["pause", "wake", "app", "app", "app"])
  assert.deepStrictEqual(M.cursorTargets(3, "insights"), [])
  const st = M.cursorTargets(3, "settings").map(x => x.kind)
  // Top to bottom, as the Settings tab draws them.
  assert.deepStrictEqual(st, ["smart", "slider", "away", "awaySlider", "terminals", "messengers", "reclaim",
                              "keep", "keep", "keep", "keep", "keep", "keep", "keep", "forget"])
  assert.strictEqual(M.nextTab("apps", 1), "insights")
  assert.strictEqual(M.nextTab("apps", -1), "settings")
  assert.strictEqual(M.nextTab("bogus", 1), "insights")
  assert.strictEqual(M.moveCursor(-1, 1, 6), 0)
  assert.strictEqual(M.moveCursor(-1, -1, 6), 5)
  assert.strictEqual(M.moveCursor(5, 1, 6), 5)
  assert.strictEqual(M.moveCursor(0, -1, 6), 0)
  assert.strictEqual(M.moveCursor(0, 1, 0), -1)
})

test("apps sort into napping, waiting, awake", () => {
  const apps = [
    { name: "term", status: "visible", never: true },
    { name: "soon", status: "waiting", napAt: 200 },
    { name: "old", status: "napping", nappedSince: 10, backgroundCpu: 18 },
    { name: "music", status: "held", reason: "audio" },
    { name: "later", status: "waiting", napAt: 500 },
    { name: "new", status: "napping", nappedSince: 90, backgroundCpu: 9.4 },
    { name: "front", status: "visible" },
  ]
  assert.deepStrictEqual(M.sortApps(apps).map(a => a.name), ["old", "new", "soon", "later", "music", "front", "term"])
  assert.deepStrictEqual(M.groupCounts(apps), { napping: 2, waiting: 2, awake: 3 })
  assert.strictEqual(M.freedCpu(apps), 27)
  assert.deepStrictEqual(M.sortApps(undefined), [])
})

test("chart hours", () => {
  const now = new Date(2026, 11, 3, 13, 47).getTime() / 1000
  assert.strictEqual(M.hourStart(23, now).getHours(), 13)
  assert.strictEqual(M.hourStart(0, now).getHours(), 14)
  assert.strictEqual(M.hourStart(0, now).getDate(), 2)
})

test("smart fields are validated", () => {
  const st = M.parseState(JSON.stringify({ running: true, smart: false, focus: true,
    power: { onBattery: true, percent: 140 },
    habits: [{ klass: "discord", name: "discord", returns: 6, typicalGap: 280, learnedWait: 420, factors: ["habit.longer", "evil"] }, 7],
    apps: [{ id: "a", name: "x", status: "waiting", waitSeconds: 420, factors: ["battery", "battery", "<b>"] }] }))
  assert.strictEqual(st.smart, false)
  assert.strictEqual(st.focus, true)
  assert.deepStrictEqual(st.power, { onBattery: true, percent: 100 })
  assert.strictEqual(st.habits.length, 1)
  assert.deepStrictEqual(st.habits[0].factors, ["habit.longer"])
  assert.deepStrictEqual(st.apps[0].factors, ["battery"])
  assert.strictEqual(st.apps[0].waitSeconds, 420)
  assert.strictEqual(M.parseState(JSON.stringify({ running: true })).smart, true)
})


test("away, memory and energy are validated", () => {
  const s = M.parseState(JSON.stringify({ running: true,
    away: { enabled: true, active: true, why: "rm -rf", since: -1, afterSeconds: 5, savedToday: "x" },
    memory: { reclaim: "evil", supported: "yes", freedToday: -5, freedNow: 1e20 },
    energy: { source: "guess", wattsPerCore: 1e9, todayWh: -2, batteryMinutesToday: "12" } }))
  assert.strictEqual(s.away.why, "")
  assert.strictEqual(s.away.afterSeconds, 10)
  assert.strictEqual(s.away.savedToday, 0)
  assert.strictEqual(s.memory.reclaim, "pressure")
  assert.strictEqual(s.memory.supported, null)
  assert.strictEqual(s.memory.freedToday, 0)
  assert.strictEqual(s.memory.freedNow, 1e15)
  assert.strictEqual(s.energy.source, "typical")
  assert.strictEqual(s.energy.wattsPerCore, 100)
  assert.strictEqual(s.energy.todayWh, 0)
  assert.strictEqual(s.energy.batteryMinutesToday, 12)
  const old = M.parseState(JSON.stringify({ running: true }))
  assert.strictEqual(old.away.enabled, true)
  assert.strictEqual(old.smartTerminals, true)
  assert.strictEqual(old.messengerTier, true)
})

test("terminal reasons, doze and workspace labels survive parsing", () => {
  const s = M.parseState(JSON.stringify({ running: true, apps: [
    { name: "kitty", status: "held", reason: "agent", holder: "claude\u001b[2J", terminal: true, workspaceLabels: ["Console"], workspaces: ["special:qconsole"] },
    { name: "Telegram", status: "napping", tier: "doze", awayNap: true, factors: ["away", "bogus"] },
    { name: "x", status: "napping", tier: "deep" }] }))
  assert.strictEqual(s.apps[0].reason, "agent")
  assert.strictEqual(s.apps[0].holder, "claude [2J")
  assert.deepStrictEqual(s.apps[0].workspaceLabels, ["Console"])
  assert.strictEqual(s.apps[1].tier, "doze")
  assert.strictEqual(s.apps[1].awayNap, true)
  assert.deepStrictEqual(s.apps[1].factors, ["away"])
  assert.strictEqual(s.apps[2].tier, "")
})

test("bytes read like a person would say them", () => {
  assert.strictEqual(M.bytesText(0), "0 B")
  assert.strictEqual(M.bytesText(1536), "1.5 KB")
  assert.strictEqual(M.bytesText(340 * 1048576), "340 MB")
  assert.strictEqual(M.bytesText(1.25 * 1073741824), "1.3 GB")
  assert.strictEqual(M.bytesText(-4), "0 B")
  assert.strictEqual(M.bytesText("junk"), "0 B")
})

test("the away slider walks fixed steps", () => {
  assert.strictEqual(M.nudgeAway(60, 1), 90)
  assert.strictEqual(M.nudgeAway(60, -1), 45)
  assert.strictEqual(M.nudgeAway(15, -1), 15)
  assert.strictEqual(M.nudgeAway(600, 1), 600)
  assert.strictEqual(M.nudgeAway(70, 0), 90)
  assert.ok(M.AWAY_STEPS.indexOf(M.nudgeAway(60, 0)) >= 0)
})

test("settings targets follow the away switch", () => {
  const on = M.cursorTargets(0, "settings", true).map(t => t.kind)
  const off = M.cursorTargets(0, "settings", false).map(t => t.kind)
  for (const k of ["away", "terminals", "messengers", "reclaim"]) assert.ok(on.includes(k), k)
  assert.ok(on.includes("awaySlider"))
  assert.ok(!off.includes("awaySlider"))
  assert.strictEqual(on.length, off.length + 1)
})

test("an unconfirmed nap and a split unit survive parsing", () => {
  const s = M.parseState(JSON.stringify({ running: true, apps: [
    { name: "chromium", status: "napping", confirmed: false },
    { name: "brave", status: "napping" },
    { name: "x", status: "held", reason: "split", shared: "omarchy-browser-prewarm.service" }] }))
  assert.strictEqual(s.apps[0].confirmed, false)
  assert.strictEqual(s.apps[1].confirmed, true)
  assert.strictEqual(s.apps[2].reason, "split")
  assert.strictEqual(s.apps[2].shared, "omarchy-browser-prewarm.service")
})

console.log(passed + " model tests passed")
