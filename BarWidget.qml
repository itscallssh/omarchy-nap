pragma ComponentBehavior: Bound

import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Model.js" as Model
import "components"

// Nap: the bar icon and its panel. The work is done by napd, a user service
// (bin/napd.py); this widget reads its state file and sends it commands
// through bin/nap. Nothing here polls: the state file is watched, and the
// only timer is the panel's one-second countdown, which runs while it's open.
Panel {
  id: root

  moduleName: "io.github.itscallssh.nap"
  ipcTarget: "io.github.itscallssh.nap"
  manageIpc: false

  readonly property string pluginDir: String(Qt.resolvedUrl(".")).replace(/^file:\/\//, "").replace(/\/+$/, "")
  readonly property string napCli: pluginDir + "/bin/nap"
  readonly property string runtimeDir: Quickshell.env("XDG_RUNTIME_DIR") || ""
  readonly property string statePath: runtimeDir ? runtimeDir + "/omarchy-nap/state.json" : ""

  readonly property color fg: bar && bar.foreground ? bar.foreground : Commons.Color.foreground
  readonly property color accent: Commons.Color.accent
  readonly property string fontFamily: bar && bar.fontFamily ? String(bar.fontFamily) : (Style.font.family || "")

  property var napState: ({ running: false })
  property real nowSec: Date.now() / 1000
  property int cursor: -1
  property bool cursorActive: false
  property string busyCommand: ""
  property string lastError: ""
  // What the recovery record still holds that isn't proven settled.
  readonly property int recoveryCount: {
    var r = napState.recovery || {}
    return ((r.items || []).length) + (r.error ? 1 : 0)
  }
  readonly property string noticeText: lastError !== "" ? lastError
    : recoveryCount > 0 ? fill(strings.tn("recovery.attention", recoveryCount), [fmt(recoveryCount)]) : ""

  readonly property string mode: Model.mode(napState, nowSec)
  readonly property var apps: Model.sortApps(napState.apps || [])
  readonly property var groups: Model.groupCounts(apps)
  readonly property int freedCpu: Model.freedCpu(apps)
  property int chartHover: -1
  property string tab: "apps"
  readonly property var targets: Model.cursorTargets(apps.length, tab, !(napState.away && napState.away.enabled === false))
  readonly property bool sleeping: mode === "napping"

  Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  function fmt(n) {
    var s = Commons.I18n.formatNumber(n)
    return s === undefined || s === null ? String(n) : String(s)
  }
  // %1, %2... without QString::arg's complaint about unused arguments.
  function fill(template, values) {
    return String(template).replace(/%(\d)/g, function(m, d) {
      var v = values[Number(d) - 1]
      return v === undefined ? m : String(v)
    })
  }
  function dur(seconds) {
    return Model.shortDuration(seconds, fmt, { s: strings.t("unit.seconds"), m: strings.t("unit.minutes"), h: strings.t("unit.hours") })
  }

  readonly property var reasonIcons: ({
    never: "\u{F0176}",        // md-coffee
    audio: "\u{F057E}",        // md-volume_high
    microphone: "\u{F036C}",   // md-microphone
    camera: "\u{F0567}",       // md-video
    screenShare: "\u{F1483}",  // md-monitor_share
    downloads: "\u{F01DA}",    // md-download
    clipboard: "\u{F0147}",    // md-clipboard
    serving: "\u{F0318}",      // md-lan_connect
    woken: "\u{F0599}",        // md-weather_sunny
    protected: "\u{F0498}",    // md-shield
    visible: "\u{F0208}",      // md-eye
    terminal: "\u{F018D}",     // md-console
    agent: "\u{F06A9}",        // md-robot
    job: "\u{F040A}",          // md-play
    build: "\u{F08EA}",        // md-hammer
    busy: "\u{F061A}",         // md-chip
    shared: "\u{F0337}",       // md-link
    doze: "\u{F009A}"          // md-bell
  })

  function bytes(n) {
    return Model.bytesText(n, fmt, { b: strings.t("unit.b"), kb: strings.t("unit.kb"), mb: strings.t("unit.mb"), gb: strings.t("unit.gb") })
  }

  // "1 m 30 s" style for the away wait: minutes once it's a whole number of them.
  function secondsText(n) {
    return n >= 60 && n % 60 === 0 ? minutesText(n / 60) : dur(n)
  }

  function minutesText(n) {
    return fill(strings.tn("slider.value", n), [fmt(n)])
  }

  function subtitleFor(app) {
    if (!app) return ""
    if (app.status === "napping" && app.tier === "doze") return fill(strings.t("row.dozing"), [dur(nowSec - app.nappedSince)])
    if (app.status === "napping" && !app.confirmed) return fill(strings.t("row.unconfirmed"), [dur(nowSec - app.nappedSince)])
    if (app.status === "napping") return fill(strings.t("row.napping"), [dur(nowSec - app.nappedSince)])
    if (app.status === "waiting") {
      let wait = app.waitSeconds > 0 ? app.waitSeconds : (napState.napAfterMinutes || 5) * 60
      let hidden = Math.max(0, wait - Math.max(0, app.napAt - nowSec))
      let line = fill(strings.t("row.offScreen"), [dur(hidden)])
      let why = factorText(app)
      return why ? fill(strings.t("row.because"), [line, why]) : line
    }
    if (app.never) return app.neverBy ? fill(strings.t("reason.neverBy"), [app.neverBy]) : strings.t("reason.never")
    if (app.status === "visible") return strings.t("row.onScreen")
    var why = strings.t("reason." + (app.reason || "held"))
    return app.holder ? fill(strings.t("row.holder"), [why, app.holder]) : why
  }

  function subtitleIconFor(app) {
    if (!app) return ""
    if (app.status === "waiting") return app.factors && app.factors.length > 0 ? factorIcons[app.factors[0]] || "" : ""
    if (app.status === "napping") return app.tier === "doze" ? reasonIcons.doze : ""
    if (app.never) return reasonIcons.never
    if (app.status === "visible") return reasonIcons.visible
    return reasonIcons[app.reason] || ""
  }

  function metaFor(app) {
    if (!app) return ""
    if (app.status === "waiting") return Model.clock(app.napAt - nowSec, fmt)
    if (app.status === "napping") return app.savedSeconds > 0 ? fill(strings.t("meta.saved"), [dur(app.savedSeconds)]) : ""
    if (app.backgroundCpu >= 1) return fill(strings.t("meta.cpu"), [fmt(Math.round(app.backgroundCpu))])
    return ""
  }

  function metaColorFor(app) {
    if (app && app.status === "waiting") return Commons.Color.warning
    if (app && app.status === "napping") return accent
    return Qt.rgba(fg.r, fg.g, fg.b, 0.55)
  }

  readonly property color modeColor: mode === "napping" ? accent
    : mode === "paused" ? Commons.Color.warning
    : mode === "watching" ? Qt.rgba(fg.r, fg.g, fg.b, 0.75)
    : Commons.Color.muted

  readonly property string statusLine: {
    var s = mode === "stopped" ? strings.t("status.stopped") : strings.t("status." + mode)
    return s.toUpperCase()
  }

  readonly property string heroHeadline: {
    if (mode === "napping") return fill(strings.tn("headline.napping", napState.napping || 0), [fmt(napState.napping || 0)])
    if (mode === "stopped") return ""
    return strings.t("headline." + mode)
  }

  readonly property string heroDetail: {
    if (mode === "stopped") return strings.t("stopped.body")
    if (mode === "napping")
      return freedCpu >= 1 ? fill(strings.t("detail.napping"), [fmt(freedCpu)]) : strings.t("detail.nappingNoCpu")
    if (mode === "paused")
      return fill(strings.t("detail.paused"), [Qt.formatTime(new Date((napState.pausedUntil || 0) * 1000), Qt.locale(Commons.I18n.formatLocale).timeFormat(Locale.ShortFormat))])
    if (mode === "watching") return fill(strings.t("detail.watching"), [minutesText(napState.napAfterMinutes || 5)])
    return strings.t("detail.off")
  }

  readonly property string chartReadout: {
    var hours = napState.hours || []
    if (chartHover >= 0 && chartHover < hours.length) {
      let start = Model.hourStart(chartHover, nowSec)
      let time = Qt.formatTime(start, Qt.locale(Commons.I18n.formatLocale).timeFormat(Locale.ShortFormat))
      return fill(strings.t("chart.hover"), [time, dur(hours[chartHover])])
    }
    var peak = 0
    for (let i = 0; i < hours.length; i++) peak = Math.max(peak, hours[i])
    return peak > 0 ? fill(strings.t("chart.peak"), [dur(peak)]) : ""
  }

  readonly property var factorIcons: ({
    "habit.longer": "\u{F02DA}",  // md-history
    "habit.sooner": "\u{F02DA}",
    restless: "\u{F0954}",        // md-clock
    heavy: "\u{F061A}",           // md-chip
    battery: "\u{F0079}",         // md-battery
    lowBattery: "\u{F0083}",      // md-battery_alert
    focus: "\u{F0293}",           // md-fullscreen
    away: "\u{F033E}"             // md-lock
  })

  // The live conditions smart mode is reacting to, as chips on the Apps tab.
  readonly property var conditions: {
    var out = []
    if (mode === "off" || mode === "paused" || mode === "stopped") return out
    var aw = napState.away || {}
    if (aw.active && aw.why)
      out.push({ icon: factorIcons.away, text: fill(strings.t("cond.away"), [strings.t("away.why." + aw.why)]), warn: false })
    else if ((aw.savedToday || 0) > 0)
      out.push({ icon: factorIcons.away, text: fill(strings.t("cond.awaySaved"), [dur(aw.savedToday)]), warn: false })
    if (!napState.smart) return out
    var p = napState.power || {}
    if (p.onBattery) {
      let low = p.percent >= 0 && p.percent <= 20
      out.push({ icon: factorIcons[low ? "lowBattery" : "battery"],
                 text: fill(strings.t(low ? "cond.lowBattery" : "cond.battery"), [fmt(Math.max(0, p.percent))]),
                 warn: low })
    }
    if (napState.focus) out.push({ icon: factorIcons.focus, text: strings.t("cond.focus"), warn: false })
    var learned = 0
    for (let i = 0; i < (napState.habits || []).length; i++) if ((napState.habits[i].factors || []).length > 0) learned++
    if (learned > 0) out.push({ icon: "\u{F0674}", text: fill(strings.tn("cond.learned", learned), [fmt(learned)]), warn: false })
    return out
  }

  function factorText(app) {
    if (!app || !app.factors || app.factors.length === 0) return ""
    return strings.t("factor." + app.factors[0])
  }

  // ---------- talking to napd

  function command(args) {
    if (cmdProc.running) return
    root.lastError = ""
    root.busyCommand = args[0]
    cmdProc.command = [root.napCli].concat(args)
    cmdProc.running = true
  }

  Process {
    id: cmdProc
    stderr: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        var t = String(text || "").trim()
        if (t !== "") root.lastError = t.split("\n")[0].replace(/^nap: /, "").slice(0, 160)
      }
    }
    onExited: function(code) {
      root.busyCommand = ""
      if (code === 0) root.lastError = ""
      stateFile.reload()
    }
  }

  FileView {
    id: stateFile
    path: root.statePath
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: root.napState = Model.parseState(text())
    onLoadFailed: root.napState = ({ running: false })
  }

  Timer {
    // Countdowns only; napd's state file carries absolute times.
    interval: 1000
    repeat: true
    running: root.opened
    triggeredOnStart: true
    onTriggered: root.nowSec = Date.now() / 1000
  }

  onOpenedChanged: {
    if (opened) {
      nowSec = Date.now() / 1000
      cursor = -1
      cursorActive = false
      lastError = ""
      tab = "apps"
      stateFile.reload()
    }
  }

  // ---------- keyboard model

  function moveCursor(dy) {
    cursor = Model.moveCursor(cursor, dy, targets.length)
    var t = targets[cursor]
    if (t && t.kind === "app" && panel.loadedContent) panel.loadedContent.revealRow(t.index)
  }

  function setTab(value) {
    if (value === tab) return
    tab = value
    cursor = -1
    cursorActive = false
  }

  function activate() {
    var t = targets[cursor]
    if (!t) return
    if (t.kind === "app") primaryFor(apps[t.index])
    else if (t.kind === "pause") togglePause()
    else if (t.kind === "wake") command(["wake", "all"])
    else if (t.kind === "smart") command(["set", "smart", napState.smart ? "false" : "true"])
    else if (t.kind === "keep") toggleKeep(t.key)
    else if (t.kind === "forget") command(["forget", "all"])
    else if (t.kind === "away") command(["set", "away", awayOn ? "false" : "true"])
    else if (t.kind === "terminals") command(["set", "smartTerminals", napState.smartTerminals === false ? "true" : "false"])
    else if (t.kind === "messengers") command(["set", "messengerTier", napState.messengerTier === false ? "true" : "false"])
    else if (t.kind === "reclaim") command(["set", "reclaim", reclaimOn ? "off" : "pressure"])
  }

  readonly property bool awayOn: !(napState.away && napState.away.enabled === false)
  readonly property bool reclaimOn: !(napState.memory && napState.memory.reclaim === "off")

  function nudgeAway(dx) {
    var current = (napState.away && napState.away.afterSeconds) || 60
    var next = Model.nudgeAway(current, dx)
    if (next !== current) command(["set", "awayAfterSeconds", String(next)])
  }

  function toggleKeep(key) {
    var on = !(napState.keepAwake && napState.keepAwake[key] === false)
    command(["set", "keepAwake." + key, on ? "false" : "true"])
  }

  function cursorOnKeep(key) {
    var t = cursorActive ? targets[cursor] : null
    return !!t && t.kind === "keep" && t.key === key
  }

  function targetIndex(kind, key) {
    for (let i = 0; i < targets.length; i++)
      if (targets[i].kind === kind && (key === undefined || targets[i].key === key)) return i
    return -1
  }

  function hoverTarget(kind, key) {
    var i = targetIndex(kind, key)
    if (i >= 0) { cursorActive = true; cursor = i }
  }

  function nudgeSlider(dx) {
    var current = napState.napAfterMinutes || 5
    var steps = [1, 2, 3, 5, 10, 15, 20, 30, 45, 60, 90, 120]
    var i = 0
    while (i < steps.length - 1 && steps[i] < current) i++
    var next = steps[Math.max(0, Math.min(steps.length - 1, i + dx))]
    if (next !== current) command(["set", "napAfterMinutes", String(next)])
  }

  function cursorOn(kind) {
    var t = cursorActive ? targets[cursor] : null
    return !!t && t.kind === kind
  }

  function primaryFor(app) {
    if (!app || app.status === "visible" || app.never) return
    command(app.status === "napping" ? ["wake", app.id] : ["now", app.id])
  }

  function goTo(app) {
    if (!app || !app.id) return
    command(["go", app.id])
    root.close()
  }

  function workspacesText(app) {
    if (!app || !app.workspaces || app.workspaces.length === 0) return ""
    var out = []
    for (let i = 0; i < app.workspaces.length && i < 3; i++) {
      let w = app.workspaces[i]
      if (/^[0-9]+$/.test(w)) { out.push(fmt(Number(w))); continue }
      let special = /^special:(.+)$/.exec(w)
      if (special) {
        // qconsole -> Console, scratchpad -> Scratchpad, in the panel's language.
        let key = "ws." + special[1]
        let label = app.workspaceLabels && app.workspaceLabels[i] ? app.workspaceLabels[i] : special[1]
        out.push(strings.t(key, label))
        continue
      }
      out.push(w)
    }
    return out.join(", ") + (app.workspaces.length > 3 ? "…" : "")
  }

  function toggleNever(app) {
    if (!app) return
    command([app.never ? "allow" : "never", app.klass || app.name])
  }

  function togglePause() {
    if (mode === "paused") command(["resume"])
    else command(["pause", "60"])
  }

  ShellIpc {
    target: root.ipcTarget
    function open() { root.open() }
    function close() { root.close() }
    function show() { root.open() }
    function hide() { root.close() }
    function toggle() { root.toggle() }
  }

  // ---------- bar icon

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    // md-weather_night, or md-sleep_off while Nap is off or stopped
    text: root.mode === "off" || root.mode === "stopped" ? "\u{F04B3}" : "\u{F0594}"
    labelText: root.napState.napping > 0 && !(root.bar && root.bar.vertical) ? root.fmt(root.napState.napping) : ""
    dimmed: root.mode !== "napping"
    tooltipText: root.opened ? "" : root.fill(strings.t("tooltip." + root.mode), [root.fmt(root.napState.napping || 0), root.dur(root.napState.todaySaved || 0)])
    onPressed: function(b) {
      if (b === Qt.RightButton) {
        if (root.mode === "stopped") root.command(["setup"])
        else root.command([root.napState.enabled ? "off" : "on"])
      } else if (b === Qt.MiddleButton) {
        root.command(["wake", "all"])
      } else {
        root.toggle()
      }
    }
  }

  // ---------- the app list's model
  //
  // A ListModel kept in step with napd's list, one row per app id, so rows
  // slide between groups instead of the whole list being rebuilt.

  ListModel { id: appModel }

  function syncApps() {
    var want = apps
    var ids = {}
    for (let i = 0; i < want.length; i++) ids[want[i].id] = true
    for (let r = appModel.count - 1; r >= 0; r--)
      if (!ids[appModel.get(r).uid]) appModel.remove(r, 1)
    for (let j = 0; j < want.length; j++) {
      let a = want[j]
      let payload = JSON.stringify(a)
      let group = Model.groupOf(a)
      let found = -1
      for (let k = j; k < appModel.count; k++) if (appModel.get(k).uid === a.id) { found = k; break }
      if (found < 0) appModel.insert(j, { uid: a.id, group: group, payload: payload })
      else {
        if (found !== j) appModel.move(found, j, 1)
        let row = appModel.get(j)
        if (row.payload !== payload) appModel.setProperty(j, "payload", payload)
        if (row.group !== group) appModel.setProperty(j, "group", group)
      }
    }
  }

  onAppsChanged: syncApps()

  // ---------- panel

  readonly property real side: Style.space(452)

  KeyboardPanel {
    id: panel
    anchorItem: button
    owner: root
    bar: root.bar
    open: root.opened
    focusTarget: panel.loadedContent
    contentWidth: panel.fittedContentWidth(root.side)
    contentHeight: panel.fittedContentHeight(root.side - panel.verticalContentInset)

    content: PanelKeyCatcher {
      id: keys
      anchors.fill: parent
      implicitHeight: root.side

      function revealRow(index) {
        appList.positionViewAtIndex(index, ListView.Contain)
      }

      onMoveRequested: function(dx, dy) {
        if (dx !== 0 && root.cursorOn("slider")) { root.nudgeSlider(dx); return }
        if (dx !== 0 && root.cursorOn("awaySlider")) { root.nudgeAway(LayoutMirroring.enabled ? -dx : dx); return }
        if (dx !== 0) { root.setTab(Model.nextTab(root.tab, LayoutMirroring.enabled ? -dx : dx)); return }
        if (!root.cursorActive) { root.cursorActive = true; root.cursor = dy > 0 ? 0 : root.targets.length - 1; return }
        root.moveCursor(dy)
      }
      onActivateRequested: if (root.cursorActive) root.activate()
      onCloseRequested: root.close()
      onTabRequested: function(direction) { root.switchPanel(direction) }
      onTextKey: function(text, modifiers) {
        if (text === "1") root.setTab("apps")
        else if (text === "2") root.setTab("insights")
        else if (text === "3") root.setTab("settings")
        else if (text === "w") root.command(["wake", "all"])
        else if (text === "p") root.togglePause()
        else if (text === "s") root.command(["set", "smart", root.napState.smart ? "false" : "true"])
        else if (text === "g" && root.cursorOn("app"))
          root.goTo(root.apps[root.targets[root.cursor].index])
        else if (text === "n" && root.cursorOn("app"))
          root.toggleNever(root.apps[root.targets[root.cursor].index])
      }

      // ---------- header
      Item {
        id: header
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        implicitHeight: Math.max(moon.implicitHeight, titleCol.implicitHeight, power.implicitHeight)
        height: implicitHeight

        NapMoon {
          id: moon
          anchors.left: parent.left
          anchors.verticalCenter: parent.verticalCenter
          foreground: root.fg
          accent: root.accent
          fontFamily: root.fontFamily
          sleeping: root.sleeping
          running: root.opened
        }

        Column {
          id: titleCol
          anchors.left: moon.right
          anchors.leftMargin: Style.space(6)
          anchors.right: headerActions.left
          anchors.rightMargin: Style.space(10)
          anchors.verticalCenter: parent.verticalCenter
          spacing: Style.space(4)

          Row {
            spacing: Style.space(8)

            Text {
              anchors.verticalCenter: parent.verticalCenter
              textFormat: Text.PlainText
              text: strings.t("title")
              color: root.fg
              font.family: root.fontFamily
              font.pixelSize: Style.font.title
              font.bold: true
            }

            // Smart badge: sparkles while smart mode is on.
            Rectangle {
              anchors.verticalCenter: parent.verticalCenter
              visible: root.mode !== "stopped" && root.napState.smart === true
              implicitWidth: smartRow.implicitWidth + Style.space(12)
              implicitHeight: smartRow.implicitHeight + Style.space(4)
              radius: height / 2
              color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.14)
              border.width: 1
              border.color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.35)

              Row {
                id: smartRow
                anchors.centerIn: parent
                spacing: Style.space(4)

                Text {
                  id: sparkle
                  anchors.verticalCenter: parent.verticalCenter
                  textFormat: Text.PlainText
                  // md-creation
                  text: "\u{F0674}"
                  color: root.accent
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.caption

                  SequentialAnimation on rotation {
                    running: root.opened && root.napState.smart === true
                    loops: Animation.Infinite
                    alwaysRunToEnd: true
                    PauseAnimation { duration: 2600 }
                    NumberAnimation { from: 0; to: 18; duration: 180; easing.type: Easing.OutCubic }
                    NumberAnimation { from: 18; to: 0; duration: 260; easing.type: Easing.OutBack }
                  }
                }

                Text {
                  anchors.verticalCenter: parent.verticalCenter
                  textFormat: Text.PlainText
                  text: strings.t("smart.badge").toUpperCase()
                  color: root.accent
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.caption
                  font.bold: true
                  font.letterSpacing: 1
                }
              }
            }
          }

          Row {
            spacing: Style.space(6)

            Rectangle {
              id: statusDot
              anchors.verticalCenter: parent.verticalCenter
              width: Style.space(7)
              height: width
              radius: width / 2
              color: root.modeColor

              SequentialAnimation on opacity {
                running: root.opened && root.sleeping
                loops: Animation.Infinite
                alwaysRunToEnd: true
                NumberAnimation { from: 1; to: 0.3; duration: 1400; easing.type: Easing.InOutSine }
                NumberAnimation { from: 0.3; to: 1; duration: 1400; easing.type: Easing.InOutSine }
              }
            }

            Text {
              anchors.verticalCenter: parent.verticalCenter
              textFormat: Text.PlainText
              text: root.statusLine
              color: root.modeColor
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
              font.bold: true
              font.letterSpacing: 0.6
            }
          }
        }

        Row {
          id: headerActions
          anchors.right: power.left
          anchors.rightMargin: Style.space(8)
          anchors.verticalCenter: parent.verticalCenter
          spacing: Style.space(2)
          visible: root.mode !== "stopped"

          PanelActionButton {
            // md-play / md-pause
            iconText: root.mode === "paused" ? "\u{F040A}" : "\u{F03E4}"
            tooltipText: root.mode === "paused" ? strings.t("action.resume") : strings.t("action.pause")
            enabled: root.napState.enabled === true
            hasCursor: root.cursorOn("pause")
            foreground: root.mode === "paused" ? Commons.Color.warning : root.fg
            fontFamily: root.fontFamily
            onHovered: function(h) { if (h) root.hoverTarget("pause") }
            onClicked: root.togglePause()
          }

          PanelActionButton {
            // md-weather_sunny
            iconText: "\u{F0599}"
            tooltipText: strings.t("action.wakeAll")
            enabled: (root.napState.napping || 0) > 0
            hasCursor: root.cursorOn("wake")
            foreground: root.fg
            fontFamily: root.fontFamily
            onHovered: function(h) { if (h) root.hoverTarget("wake") }
            onClicked: root.command(["wake", "all"])
          }
        }

        ToggleSwitch {
          id: power
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          visible: root.mode !== "stopped"
          checked: root.napState.enabled === true
          busy: root.busyCommand === "on" || root.busyCommand === "off"
          foreground: root.fg
          accent: root.accent
          onToggled: root.command([checked ? "off" : "on"])
        }
      }

      // ---------- tabs
      TabBar {
        id: tabBar
        visible: root.mode !== "stopped"
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: header.bottom
        anchors.topMargin: Style.space(12)
        current: root.tab
        foreground: root.fg
        accent: root.accent
        fontFamily: root.fontFamily
        tabs: [
          // md-apps, md-chart_bar, md-tune
          { value: "apps", label: strings.t("tab.apps"), icon: "\u{F003B}" },
          { value: "insights", label: strings.t("tab.insights"), icon: "\u{F0128}" },
          { value: "settings", label: strings.t("tab.settings"), icon: "\u{F062E}" }
        ]
        onPicked: function(value) { root.setTab(value) }
      }

      // ---------- pages
      Item {
        id: pages
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: tabBar.visible ? tabBar.bottom : header.bottom
        anchors.topMargin: Style.space(12)
        anchors.bottom: errorText.visible ? errorText.top : parent.bottom
        anchors.bottomMargin: errorText.visible ? Style.space(6) : 0
        clip: true

        readonly property int index: Model.TABS.indexOf(root.tab)

        // Not running: the one thing to do.
        Column {
          visible: root.mode === "stopped"
          anchors.left: parent.left
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          spacing: Style.space(14)

          Text {
            width: parent.width
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.WordWrap
            textFormat: Text.PlainText
            text: strings.t("stopped.body")
            color: root.fg
            font.family: root.fontFamily
            font.pixelSize: Style.font.body
            lineHeight: 1.2
          }

          Button {
            anchors.horizontalCenter: parent.horizontalCenter
            text: strings.t("stopped.start")
            bordered: true
            foreground: root.fg
            accent: root.accent
            fontFamily: root.fontFamily
            onClicked: root.command(["setup"])
          }
        }

        // ===== Apps
        TabPage {
          id: appsPage
          pageIndex: 0
          currentIndex: pages.index
          live: root.mode !== "stopped"

          Column {
            id: appsTop
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            spacing: Style.space(6)

            Text {
              width: parent.width
              horizontalAlignment: Text.AlignLeft
              textFormat: Text.PlainText
              elide: Text.ElideRight
              text: root.heroHeadline
              visible: text !== ""
              color: root.fg
              font.family: root.fontFamily
              font.pixelSize: Style.font.heading
              font.bold: true
            }

            Text {
              width: parent.width
              horizontalAlignment: Text.AlignLeft
              textFormat: Text.PlainText
              wrapMode: Text.WordWrap
              maximumLineCount: 2
              elide: Text.ElideRight
              text: root.heroDetail
              color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.65)
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }

            Flow {
              width: parent.width
              spacing: Style.space(6)
              visible: root.conditions.length > 0

              Repeater {
                model: root.conditions

                Rectangle {
                  id: chip
                  required property var modelData
                  implicitWidth: chipRow.implicitWidth + Style.space(14)
                  implicitHeight: chipRow.implicitHeight + Style.space(6)
                  radius: height / 2
                  readonly property color tint: modelData.warn ? Commons.Color.warning : root.accent
                  color: Qt.rgba(tint.r, tint.g, tint.b, 0.12)

                  Row {
                    id: chipRow
                    anchors.centerIn: parent
                    spacing: Style.space(5)

                    Text {
                      anchors.verticalCenter: parent.verticalCenter
                      textFormat: Text.PlainText
                      text: chip.modelData.icon || ""
                      color: chip.tint
                      font.family: root.fontFamily
                      font.pixelSize: Style.font.caption
                    }

                    Text {
                      anchors.verticalCenter: parent.verticalCenter
                      textFormat: Text.PlainText
                      text: chip.modelData.text || ""
                      color: chip.tint
                      font.family: root.fontFamily
                      font.pixelSize: Style.font.caption
                      font.bold: true
                    }
                  }
                }
              }
            }
          }

          Text {
            visible: root.apps.length === 0
            anchors.centerIn: appList
            width: parent.width - Style.space(40)
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.WordWrap
            textFormat: Text.PlainText
            text: strings.t("apps.empty")
            color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.5)
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
          }

          ListView {
            id: appList
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: appsTop.bottom
            anchors.topMargin: Style.space(4)
            anchors.bottom: parent.bottom
            clip: true
            model: appModel
            spacing: Style.space(1)
            boundsBehavior: Flickable.StopAtBounds
            interactive: contentHeight > height

            section.property: "group"
            section.delegate: GroupHeader {
              required property string section
              width: ListView.view.width
              text: strings.t("group." + section)
              count: root.groups[section] || 0
              countText: root.fmt(root.groups[section] || 0)
              dotColor: section === "napping" ? root.accent
                : section === "waiting" ? Commons.Color.warning
                : Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.4)
              foreground: root.fg
              fontFamily: root.fontFamily
            }

            delegate: AppRow {
              id: row
              required property int index
              required property string payload
              readonly property var data: JSON.parse(payload)
              width: ListView.view.width
              app: data
              subtitle: root.subtitleFor(data)
              subtitleIcon: root.subtitleIconFor(data)
              meta: root.metaFor(data)
              metaColor: root.metaColorFor(data)
              metaStrong: data.status === "waiting"
              progress: data.status === "waiting" && data.waitSeconds > 0
                ? Math.max(0, Math.min(1, 1 - (data.napAt - root.nowSec) / data.waitSeconds))
                : Model.waitProgress(data, root.nowSec, root.napState.napAfterMinutes)
              rowCursor: root.cursorActive && root.tab === "apps" && root.cursor === index + 2
              foreground: root.fg
              accent: root.accent
              fontFamily: root.fontFamily
              wakeTip: strings.t("action.wake")
              napTip: strings.t("action.napNow")
              neverTip: strings.t("action.never")
              allowTip: strings.t("action.allow")
              goTip: strings.t("action.go")
              instanceText: data.instances > 1 ? root.fmt(data.instance) : ""
              workspaceText: root.workspacesText(data)
              onGoRequested: root.goTo(row.data)
              onHovered: function(isHovered) { if (isHovered) { root.cursorActive = true; root.cursor = row.index + 2 } }
              onPrimaryAction: root.primaryFor(row.data)
              onNeverToggled: root.toggleNever(row.data)
            }

            add: Transition {
              ParallelAnimation {
                NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Style.duration(240) }
                NumberAnimation { property: "scale"; from: 0.94; to: 1; duration: Style.duration(240); easing.type: Easing.Bezier; easing.bezierCurve: Style.easeOut }
              }
            }
            remove: Transition {
              ParallelAnimation {
                NumberAnimation { property: "opacity"; to: 0; duration: Style.duration(180) }
                NumberAnimation { property: "scale"; to: 0.94; duration: Style.duration(180) }
              }
            }
            move: Transition {
              NumberAnimation { properties: "y"; duration: Style.duration(260); easing.type: Easing.Bezier; easing.bezierCurve: Style.easeOut }
            }
            displaced: Transition {
              NumberAnimation { properties: "y"; duration: Style.duration(260); easing.type: Easing.Bezier; easing.bezierCurve: Style.easeOut }
              NumberAnimation { property: "opacity"; to: 1; duration: Style.duration(120) }
              NumberAnimation { property: "scale"; to: 1; duration: Style.duration(120) }
            }

            WheelScroll { flickable: appList }
          }

          // Fades the last row out while more are hidden below.
          Rectangle {
            anchors.left: appList.left
            anchors.right: appList.right
            anchors.bottom: appList.bottom
            height: Style.space(26)
            visible: !appList.atYEnd && appList.contentHeight > appList.height
            gradient: Gradient {
              GradientStop { position: 0; color: "transparent" }
              GradientStop { position: 1; color: Commons.Color.popups.background }
            }
          }

        }

        // ===== Insights
        TabPage {
          id: insightsPage
          pageIndex: 1
          currentIndex: pages.index
          live: root.mode !== "stopped"

          Flickable {
            id: insightsFlick
            anchors.fill: parent
            contentHeight: insightsCol.implicitHeight
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            interactive: contentHeight > height

            WheelScroll { flickable: insightsFlick }

            Column {
              id: insightsCol
              width: insightsFlick.width
              spacing: Style.space(12)

              Row {
                width: parent.width
                spacing: Style.space(8)
                readonly property real tileWidth: (width - spacing * 2) / 3

                StatTile {
                  width: parent.tileWidth
                  // md-lightning_bolt
                  icon: "\u{F140B}"
                  value: root.dur(root.napState.todaySaved || 0)
                  caption: strings.t("stat.saved")
                  highlight: (root.napState.todaySaved || 0) > 0
                  foreground: root.fg
                  accent: root.accent
                  fontFamily: root.fontFamily
                }
                StatTile {
                  width: parent.tileWidth
                  // md-sleep
                  icon: "\u{F04B2}"
                  value: root.fmt(root.napState.todayNaps || 0)
                  caption: strings.t("stat.naps")
                  foreground: root.fg
                  accent: root.accent
                  fontFamily: root.fontFamily
                }
                StatTile {
                  width: parent.tileWidth
                  // md-history
                  icon: "\u{F02DA}"
                  value: root.dur(root.napState.totalSaved || 0)
                  caption: strings.t("stat.total")
                  foreground: root.fg
                  accent: root.accent
                  fontFamily: root.fontFamily
                }
              }

              Row {
                width: parent.width
                spacing: Style.space(8)
                readonly property real tileWidth: (width - spacing * 2) / 3
                readonly property var energyState: root.napState.energy || {}

                StatTile {
                  width: parent.tileWidth
                  // md-lock
                  icon: "\u{F033E}"
                  value: root.dur((root.napState.away && root.napState.away.savedToday) || 0)
                  caption: strings.t("stat.away")
                  highlight: ((root.napState.away && root.napState.away.savedToday) || 0) > 0
                  foreground: root.fg
                  accent: root.accent
                  fontFamily: root.fontFamily
                }
                StatTile {
                  width: parent.tileWidth
                  // md-memory
                  icon: "\u{F035B}"
                  value: root.bytes((root.napState.memory && root.napState.memory.freedToday) || 0)
                  caption: strings.t("stat.ram")
                  highlight: ((root.napState.memory && root.napState.memory.freedToday) || 0) > 0
                  foreground: root.fg
                  accent: root.accent
                  fontFamily: root.fontFamily
                }
                StatTile {
                  width: parent.tileWidth
                  // md-battery_heart_variant, or md-lightning_bolt on a desktop
                  icon: (parent.energyState.batteryDrawW || 0) > 0 ? "\u{F0079}" : "\u{F140B}"
                  // Battery minutes once a battery draw is known, energy otherwise.
                  value: (parent.energyState.batteryDrawW || 0) > 0
                    ? root.fill(strings.t("battery.minutes"), [root.fmt(Math.round(parent.energyState.batteryMinutesToday || 0))])
                    : root.fill(strings.t("energy.wh"), [root.fmt(Math.round((parent.energyState.todayWh || 0) * 10) / 10)])
                  caption: (parent.energyState.batteryDrawW || 0) > 0 ? strings.t("stat.battery") : strings.t("stat.energy")
                  foreground: root.fg
                  accent: root.accent
                  fontFamily: root.fontFamily
                }
              }

              Text {
                width: parent.width
                horizontalAlignment: Text.AlignLeft
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
                // Always says it is an estimate, and from what.
                text: root.fill(strings.t("energy.source." + ((root.napState.energy && root.napState.energy.source) || "typical")),
                                [root.fmt(Math.round(((root.napState.energy && root.napState.energy.wattsPerCore) || 3) * 10) / 10)])
                color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.5)
                font.family: root.fontFamily
                font.pixelSize: Style.font.caption
              }

              Column {
                width: parent.width
                spacing: Style.space(6)

                Item {
                  width: parent.width
                  implicitHeight: chartHeader.implicitHeight

                  PanelSectionHeader {
                    id: chartHeader
                    anchors.left: parent.left
                    anchors.right: readout.left
                    anchors.rightMargin: Style.space(8)
                    text: strings.t("section.saved")
                    foreground: root.fg
                    fontFamily: root.fontFamily
                  }

                  Text {
                    id: readout
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    textFormat: Text.PlainText
                    text: root.chartReadout
                    color: root.chartHover >= 0 ? root.accent : Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.55)
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.caption
                    font.bold: root.chartHover >= 0
                  }
                }

                SavingsChart {
                  width: parent.width
                  values: Model.bars(root.napState.hours || [])
                  foreground: root.fg
                  accent: root.accent
                  fontFamily: root.fontFamily
                  startLabel: strings.t("chart.start")
                  endLabel: strings.t("chart.now")
                  emptyLabel: strings.t("chart.empty")
                  onHoveredIndexChanged: root.chartHover = hoveredIndex
                }
              }

              Column {
                width: parent.width
                spacing: Style.space(2)

                PanelSectionHeader {
                  text: strings.t("section.learned")
                  foreground: root.fg
                  fontFamily: root.fontFamily
                }

                Text {
                  visible: (root.napState.habits || []).length === 0
                  width: parent.width
                  horizontalAlignment: Text.AlignLeft
                  wrapMode: Text.WordWrap
                  textFormat: Text.PlainText
                  text: root.napState.smart ? strings.t("learned.empty") : strings.t("learned.off")
                  color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.5)
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.caption
                  topPadding: Style.space(4)
                }

                Repeater {
                  model: root.napState.habits || []

                  HabitRow {
                    required property var modelData
                    width: parent.width
                    name: modelData.name || ""
                    ratio: modelData.learnedWait / Math.max(60, (root.napState.napAfterMinutes || 5) * 60)
                    waitText: root.fill(strings.t("learned.waits"), [root.dur(modelData.learnedWait)])
                    detail: root.fill(strings.tn("learned.detail", modelData.returns), [root.dur(modelData.typicalGap), root.fmt(modelData.returns)])
                      + ((modelData.factors || []).indexOf("restless") >= 0 ? strings.t("learned.sep") + strings.t("factor.restless") : "")
                    foreground: root.fg
                    accent: root.accent
                    fontFamily: root.fontFamily
                  }
                }
              }
            }
          }
        }

        // ===== Settings
        TabPage {
          id: settingsPage
          pageIndex: 2
          currentIndex: pages.index
          live: root.mode !== "stopped"

          Flickable {
            id: settingsFlick
            anchors.fill: parent
            contentHeight: settingsCol.implicitHeight
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            interactive: contentHeight > height

            WheelScroll { flickable: settingsFlick }

            Column {
              id: settingsCol
              width: settingsFlick.width
              spacing: Style.space(10)

              Toggle {
                width: parent.width
                label: strings.t("smart.label")
                description: strings.t("smart.description")
                checked: root.napState.smart === true
                hasCursor: root.cursorOn("smart")
                foreground: root.fg
                accent: root.accent
                fontFamily: root.fontFamily
                titleSize: Style.font.body
                onHovered: function(h) { if (h) root.hoverTarget("smart") }
                onClicked: root.command(["set", "smart", root.napState.smart ? "false" : "true"])
              }

              CursorSurface {
                width: parent.width
                implicitHeight: sliderColumn.implicitHeight + Style.space(12)
                hasCursor: root.cursorOn("slider")
                foreground: root.fg
                accent: root.accent

                Column {
                  id: sliderColumn
                  anchors.left: parent.left
                  anchors.right: parent.right
                  anchors.verticalCenter: parent.verticalCenter
                  anchors.leftMargin: Style.space(8)
                  anchors.rightMargin: Style.space(8)
                  spacing: Style.space(6)

                  Item {
                    width: parent.width
                    implicitHeight: sliderLabel.implicitHeight

                    Text {
                      id: sliderLabel
                      anchors.left: parent.left
                      textFormat: Text.PlainText
                      text: root.napState.smart ? strings.t("slider.labelSmart") : strings.t("slider.label")
                      color: root.fg
                      font.family: root.fontFamily
                      font.pixelSize: Style.font.body
                    }

                    Text {
                      anchors.right: parent.right
                      textFormat: Text.PlainText
                      text: root.minutesText(Math.round(waitSlider.liveValue))
                      color: root.accent
                      font.family: root.fontFamily
                      font.pixelSize: Style.font.body
                      font.bold: true
                    }
                  }

                  PanelSlider {
                    id: waitSlider
                    width: parent.width
                    bar: root.bar
                    minimum: 1
                    maximum: 60
                    step: 1
                    integer: true
                    value: Math.min(60, root.napState.napAfterMinutes || 5)
                    onReleased: function(v) { root.command(["set", "napAfterMinutes", String(Math.round(v))]) }
                  }
                }
              }

              Column {
                width: parent.width
                spacing: Style.space(6)

                PanelSectionHeader {
                  text: strings.t("section.smarter")
                  foreground: root.fg
                  fontFamily: root.fontFamily
                }

                Toggle {
                  width: parent.width
                  label: strings.t("away.label")
                  description: root.fill(strings.t("away.description"), [root.secondsText((root.napState.away && root.napState.away.idleSeconds) || 120)])
                  checked: root.awayOn
                  hasCursor: root.cursorOn("away")
                  foreground: root.fg
                  accent: root.accent
                  fontFamily: root.fontFamily
                  titleSize: Style.font.body
                  onHovered: function(h) { if (h) root.hoverTarget("away") }
                  onClicked: root.command(["set", "away", root.awayOn ? "false" : "true"])
                }

                CursorSurface {
                  id: awaySurface
                  width: parent.width
                  visible: root.awayOn
                  opacity: root.awayOn ? 1 : 0
                  Behavior on opacity { NumberAnimation { duration: Style.duration(180); easing.type: Easing.Bezier; easing.bezierCurve: Style.easeOut } }
                  implicitHeight: awayColumn.implicitHeight + Style.space(12)
                  hasCursor: root.cursorOn("awaySlider")
                  foreground: root.fg
                  accent: root.accent

                  Column {
                    id: awayColumn
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    anchors.leftMargin: Style.space(8)
                    anchors.rightMargin: Style.space(8)
                    spacing: Style.space(6)

                    Item {
                      width: parent.width
                      implicitHeight: awayLabel.implicitHeight

                      Text {
                        id: awayLabel
                        anchors.left: parent.left
                        textFormat: Text.PlainText
                        text: strings.t("away.slider")
                        color: root.fg
                        font.family: root.fontFamily
                        font.pixelSize: Style.font.body
                      }

                      Text {
                        anchors.right: parent.right
                        textFormat: Text.PlainText
                        text: root.secondsText(Model.AWAY_STEPS[Math.max(0, Math.min(Model.AWAY_STEPS.length - 1, Math.round(awaySlider.liveValue)))])
                        color: root.accent
                        font.family: root.fontFamily
                        font.pixelSize: Style.font.body
                        font.bold: true
                      }
                    }

                    PanelSlider {
                      id: awaySlider
                      width: parent.width
                      bar: root.bar
                      minimum: 0
                      maximum: Model.AWAY_STEPS.length - 1
                      step: 1
                      integer: true
                      value: Math.max(0, Model.AWAY_STEPS.indexOf(Model.nudgeAway((root.napState.away && root.napState.away.afterSeconds) || 60, 0)))
                      onReleased: function(v) {
                        var secs = Model.AWAY_STEPS[Math.max(0, Math.min(Model.AWAY_STEPS.length - 1, Math.round(v)))]
                        root.command(["set", "awayAfterSeconds", String(secs)])
                      }
                    }
                  }
                }

                Toggle {
                  width: parent.width
                  label: strings.t("terminals.label")
                  description: strings.t("terminals.description")
                  checked: root.napState.smartTerminals !== false
                  hasCursor: root.cursorOn("terminals")
                  foreground: root.fg
                  accent: root.accent
                  fontFamily: root.fontFamily
                  titleSize: Style.font.body
                  onHovered: function(h) { if (h) root.hoverTarget("terminals") }
                  onClicked: root.command(["set", "smartTerminals", root.napState.smartTerminals === false ? "true" : "false"])
                }

                Toggle {
                  width: parent.width
                  label: strings.t("messengers.label")
                  description: strings.t("messengers.description")
                  checked: root.napState.messengerTier !== false
                  hasCursor: root.cursorOn("messengers")
                  foreground: root.fg
                  accent: root.accent
                  fontFamily: root.fontFamily
                  titleSize: Style.font.body
                  onHovered: function(h) { if (h) root.hoverTarget("messengers") }
                  onClicked: root.command(["set", "messengerTier", root.napState.messengerTier === false ? "true" : "false"])
                }

                Toggle {
                  width: parent.width
                  label: strings.t("reclaim.label")
                  description: root.napState.memory && root.napState.memory.supported === false
                    ? strings.t("reclaim.unsupported")
                    : root.fill(strings.t("reclaim.description"), [root.minutesText(30)])
                  checked: root.reclaimOn
                  hasCursor: root.cursorOn("reclaim")
                  foreground: root.fg
                  accent: root.accent
                  fontFamily: root.fontFamily
                  titleSize: Style.font.body
                  onHovered: function(h) { if (h) root.hoverTarget("reclaim") }
                  onClicked: root.command(["set", "reclaim", root.reclaimOn ? "off" : "pressure"])
                }
              }

              Column {
                width: parent.width
                spacing: Style.space(6)

                PanelSectionHeader {
                  text: strings.t("section.keepAwake")
                  foreground: root.fg
                  fontFamily: root.fontFamily
                }

                Grid {
                  width: parent.width
                  columns: 2
                  columnSpacing: Style.space(6)
                  rowSpacing: Style.space(6)

                  Repeater {
                    model: [
                      { key: "audio", icon: "\u{F057E}" },
                      { key: "microphone", icon: "\u{F036C}" },
                      { key: "camera", icon: "\u{F0567}" },
                      { key: "screenShare", icon: "\u{F1483}" },
                      { key: "downloads", icon: "\u{F01DA}" },
                      { key: "clipboard", icon: "\u{F0147}" },
                      { key: "serving", icon: "\u{F0318}" }
                    ]

                    KeepChip {
                      required property var modelData
                      width: (settingsCol.width - Style.space(6)) / 2
                      icon: modelData.icon || ""
                      label: strings.t("keep." + modelData.key)
                      checked: !(root.napState.keepAwake && root.napState.keepAwake[modelData.key] === false)
                      hasCursor: root.cursorOnKeep(modelData.key)
                      foreground: root.fg
                      accent: root.accent
                      fontFamily: root.fontFamily
                      onHovered: function(h) { if (h) root.hoverTarget("keep", modelData.key) }
                      onClicked: root.toggleKeep(modelData.key)
                    }
                  }
                  Button {
                    // Sits beside the last chip, so the page keeps its height.
                    width: (settingsCol.width - Style.space(6)) / 2
                    height: Style.space(32)
                    // md-trash_can_outline
                    iconText: "\u{F0A7A}"
                    text: strings.t("action.forget")
                    bordered: true
                    enabled: (root.napState.habits || []).length > 0
                    hasCursor: root.cursorOn("forget")
                    foreground: root.fg
                    accent: root.accent
                    fontFamily: root.fontFamily
                    onHovered: function(h) { if (h) root.hoverTarget("forget") }
                    onClicked: root.command(["forget", "all"])
                  }

                }
              }

              Text {
                width: parent.width
                horizontalAlignment: Text.AlignLeft
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
                text: strings.t("hint.keys")
                color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.4)
                font.family: root.fontFamily
                font.pixelSize: Style.font.caption
              }
            }
          }
        }
      }

      // ---------- error
      Text {
        id: errorText
        visible: root.noticeText !== ""
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        horizontalAlignment: Text.AlignLeft
        wrapMode: Text.WordWrap
        textFormat: Text.PlainText
        text: root.noticeText
        color: root.lastError !== "" ? Commons.Color.urgent : Commons.Color.warning
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
      }
    }
  }
}
