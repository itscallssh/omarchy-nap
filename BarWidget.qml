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

  readonly property color fg: bar ? bar.foreground : Commons.Color.foreground
  readonly property color accent: Commons.Color.accent
  readonly property string fontFamily: bar ? bar.fontFamily : Style.font.family

  property var napState: ({ running: false })
  property real nowSec: Date.now() / 1000
  property int cursor: -1
  property bool cursorActive: false
  property string busyCommand: ""
  property string lastError: ""

  readonly property string mode: Model.mode(napState, nowSec)
  readonly property var apps: Model.sortApps(napState.apps || [])
  readonly property var groups: Model.groupCounts(apps)
  readonly property int freedCpu: Model.freedCpu(apps)
  property int chartHover: -1
  readonly property var targets: Model.cursorTargets(apps.length)
  readonly property bool sleeping: mode === "napping"

  Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  function fmt(n) { return Commons.I18n.formatNumber(n) }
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
    woken: "\u{F0599}",        // md-weather_sunny
    protected: "\u{F0498}",    // md-shield
    visible: "\u{F0208}"       // md-eye
  })

  function minutesText(n) {
    return fill(strings.tn("slider.value", n), [fmt(n)])
  }

  function subtitleFor(app) {
    if (!app) return ""
    if (app.status === "napping") return fill(strings.t("row.napping"), [dur(nowSec - app.nappedSince)])
    if (app.status === "waiting") {
      var hidden = Math.max(0, (napState.napAfterMinutes || 5) * 60 - Math.max(0, app.napAt - nowSec))
      return fill(strings.t("row.offScreen"), [dur(hidden)])
    }
    if (app.never) return strings.t("reason.never")
    if (app.status === "visible") return strings.t("row.onScreen")
    return strings.t("reason." + (app.reason || "held"))
  }

  function subtitleIconFor(app) {
    if (!app) return ""
    if (app.status === "napping" || app.status === "waiting") return ""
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
      var start = Model.hourStart(chartHover, nowSec)
      var time = Qt.formatTime(start, Qt.locale(Commons.I18n.formatLocale).timeFormat(Locale.ShortFormat))
      return fill(strings.t("chart.hover"), [time, dur(hours[chartHover])])
    }
    var peak = 0
    for (var i = 0; i < hours.length; i++) peak = Math.max(peak, hours[i])
    return peak > 0 ? fill(strings.t("chart.peak"), [dur(peak)]) : ""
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
      stateFile.reload()
    }
  }

  // ---------- keyboard model

  function moveCursor(dy) {
    cursor = Model.moveCursor(cursor, dy, targets.length)
    var t = targets[cursor]
    if (t && t.kind === "app" && panel.loadedContent) panel.loadedContent.revealRow(t.index)
  }

  function activate() {
    var t = targets[cursor]
    if (!t) return
    if (t.kind === "app") primaryFor(apps[t.index])
    else if (t.kind === "pause") togglePause()
    else if (t.kind === "wake") command(["wake", "all"])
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

  // ---------- panel

  KeyboardPanel {
    id: panel
    anchorItem: button
    owner: root
    bar: root.bar
    open: root.opened
    focusTarget: panel.loadedContent
    contentWidth: panel.fittedContentWidth(Style.space(400))
    contentHeight: panel.fittedContentHeight(panel.loadedContentHeight)

    content: PanelKeyCatcher {
      id: keys
      anchors.fill: parent
      implicitHeight: body.implicitHeight

      function revealRow(index) {
        var item = rowsRepeater.itemAt(index)
        if (!item) return
        var y = item.y
        var h = item.height
        if (y < appsFlick.contentY) appsFlick.contentY = y
        else if (y + h > appsFlick.contentY + appsFlick.height)
          appsFlick.contentY = y + h - appsFlick.height
      }

      onMoveRequested: function(dx, dy) {
        if (!root.cursorActive) { root.cursorActive = true; root.cursor = 0; return }
        if (dy !== 0) root.moveCursor(dy)
        else if (dx !== 0 && root.cursorOn("slider")) root.nudgeSlider(dx)
      }
      onActivateRequested: if (root.cursorActive) root.activate()
      onCloseRequested: root.close()
      onTabRequested: function(direction) { root.switchPanel(direction) }
      onTextKey: function(text, modifiers) {
        if (text === "w") root.command(["wake", "all"])
        else if (text === "p") root.togglePause()
        else if (text === "n" && root.cursorOn("app"))
          root.toggleNever(root.apps[root.targets[root.cursor].index])
      }

      Column {
        id: body
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        spacing: Style.space(14)

        // ---------- hero
        HeroCard {
          width: parent.width
          mode: root.mode
          title: strings.t("title")
          statusText: root.mode === "stopped" ? strings.t("status.stopped") : strings.t("status." + root.mode)
          headline: root.heroHeadline
          detail: root.heroDetail
          switchVisible: root.mode !== "stopped"
          switchChecked: root.napState.enabled === true
          switchBusy: root.busyCommand === "on" || root.busyCommand === "off"
          animate: root.opened
          foreground: root.fg
          accent: root.accent
          fontFamily: root.fontFamily
          onSwitchToggled: function(checked) { root.command([checked ? "off" : "on"]) }
        }

        Button {
          visible: root.mode === "stopped"
          text: strings.t("stopped.start")
          bordered: true
          foreground: root.fg
          accent: root.accent
          fontFamily: root.fontFamily
          onClicked: root.command(["setup"])
        }

        // ---------- stats
        Row {
          visible: root.mode !== "stopped"
          width: parent.width
          spacing: Style.space(8)
          readonly property real tileWidth: (width - spacing * 2) / 3

          StatTile {
            width: parent.tileWidth
            // md-weather_night
            icon: "\u{F0594}"
            value: root.fmt(root.napState.napping || 0)
            caption: strings.t("stat.napping")
            highlight: root.sleeping
            foreground: root.fg
            accent: root.accent
            fontFamily: root.fontFamily
          }
          StatTile {
            width: parent.tileWidth
            // md-lightning_bolt
            icon: "\u{F140B}"
            value: root.dur(root.napState.todaySaved || 0)
            caption: strings.t("stat.saved")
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
        }

        // ---------- chart
        Column {
          visible: root.mode !== "stopped"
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

        // ---------- apps
        Column {
          visible: root.mode !== "stopped"
          width: parent.width
          spacing: Style.space(4)

          Text {
            visible: root.apps.length === 0
            width: parent.width
            horizontalAlignment: Text.AlignLeft
            wrapMode: Text.WordWrap
            textFormat: Text.PlainText
            text: strings.t("apps.empty")
            color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.55)
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
          }

          Item {
            visible: root.apps.length > 0
            width: parent.width
            height: appsFlick.height

          Flickable {
            id: appsFlick
            visible: root.apps.length > 0
            width: parent.width
            height: Math.min(rowsColumn.implicitHeight, Style.space(372))
            contentHeight: rowsColumn.implicitHeight
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            Behavior on contentY { NumberAnimation { duration: Style.duration(120); easing.type: Easing.OutCubic } }

            Column {
              id: rowsColumn
              width: appsFlick.width
              spacing: Style.space(1)

              Repeater {
                id: rowsRepeater
                model: root.apps

                Column {
                  id: rowWrap
                  required property var modelData
                  required property int index
                  readonly property string group: Model.groupOf(modelData)
                  readonly property bool firstOfGroup: index === 0 || Model.groupOf(root.apps[index - 1]) !== group
                  width: rowsColumn.width

                  GroupHeader {
                    visible: rowWrap.firstOfGroup
                    width: parent.width
                    text: strings.t("group." + rowWrap.group)
                    count: root.groups[rowWrap.group] || 0
                    countText: root.fmt(root.groups[rowWrap.group] || 0)
                    dotColor: rowWrap.group === "napping" ? root.accent
                      : rowWrap.group === "waiting" ? Commons.Color.warning
                      : Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.4)
                    foreground: root.fg
                    fontFamily: root.fontFamily
                  }

                  AppRow {
                    width: parent.width
                    app: rowWrap.modelData
                    subtitle: root.subtitleFor(rowWrap.modelData)
                    subtitleIcon: root.subtitleIconFor(rowWrap.modelData)
                    meta: root.metaFor(rowWrap.modelData)
                    metaColor: root.metaColorFor(rowWrap.modelData)
                    metaStrong: rowWrap.modelData.status === "waiting"
                    progress: Model.waitProgress(rowWrap.modelData, root.nowSec, root.napState.napAfterMinutes)
                    rowCursor: root.cursorActive && root.cursor === rowWrap.index
                    foreground: root.fg
                    accent: root.accent
                    fontFamily: root.fontFamily
                    wakeTip: strings.t("action.wake")
                    napTip: strings.t("action.napNow")
                    neverTip: strings.t("action.never")
                    allowTip: strings.t("action.allow")
                    onHovered: function(isHovered) { if (isHovered) { root.cursorActive = true; root.cursor = rowWrap.index } }
                    onPrimaryAction: root.primaryFor(rowWrap.modelData)
                    onNeverToggled: root.toggleNever(rowWrap.modelData)
                  }
                }
              }
            }
          }

          // Fades the last row out while more are hidden below.
          Rectangle {
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.bottom: parent.bottom
            height: Style.space(28)
            visible: appsFlick.contentY + appsFlick.height < appsFlick.contentHeight - 1
            gradient: Gradient {
              GradientStop { position: 0; color: "transparent" }
              GradientStop { position: 1; color: Commons.Color.popups.background }
            }
          }
          }
        }

        // ---------- wait slider
        CursorSurface {
          visible: root.mode !== "stopped"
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
                text: strings.t("slider.label")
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

        // ---------- error
        Text {
          visible: root.lastError !== ""
          width: parent.width
          horizontalAlignment: Text.AlignLeft
          wrapMode: Text.WordWrap
          textFormat: Text.PlainText
          text: root.lastError
          color: Commons.Color.urgent
          font.family: root.fontFamily
          font.pixelSize: Style.font.bodySmall
        }

        // ---------- footer
        Row {
          id: footerButtons
          visible: root.mode !== "stopped"
          spacing: Style.space(8)
          anchors.right: parent.right
          Button {
            // md-play / md-pause
            iconText: root.mode === "paused" ? "\u{F040A}" : "\u{F03E4}"
            text: root.mode === "paused" ? strings.t("action.resume") : strings.t("action.pause")
            bordered: true
            enabled: root.napState.enabled === true
            hasCursor: root.cursorOn("pause")
            foreground: root.fg
            accent: root.accent
            fontFamily: root.fontFamily
            onHovered: function(h) { if (h) { root.cursorActive = true; root.cursor = root.targets.length - 2 } }
            onClicked: root.togglePause()
          }

          Button {
            // md-weather_sunny
            iconText: "\u{F0599}"
            text: strings.t("action.wakeAll")
            bordered: true
            enabled: (root.napState.napping || 0) > 0
            hasCursor: root.cursorOn("wake")
            foreground: root.fg
            accent: root.accent
            fontFamily: root.fontFamily
            onHovered: function(h) { if (h) { root.cursorActive = true; root.cursor = root.targets.length - 1 } }
            onClicked: root.command(["wake", "all"])
          }
        }

        Text {
          visible: root.mode !== "stopped"
          width: parent.width
          horizontalAlignment: Text.AlignHCenter
          textFormat: Text.PlainText
          elide: Text.ElideRight
          text: strings.t("hint.keys")
          color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.38)
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
        }
      }
    }
  }
}
