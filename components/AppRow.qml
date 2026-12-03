import QtQuick
import Quickshell
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// One app: its icon, its name, what Nap is doing with it, and two actions.
// A waiting app's icon wears a ring that fills as its nap comes closer; a
// napping one is dimmed with a small moon on its corner.
CursorSurface {
  id: root

  property var app: ({})
  property string subtitle: ""
  property string subtitleIcon: ""  // a Nerd Font glyph before the subtitle
  property string meta: ""          // right-aligned: countdown, time saved or CPU use
  property color metaColor: foreground
  property bool metaStrong: false
  property real progress: 0        // 0..1 through the wait
  property bool rowCursor: false
  property color accent: Commons.Color.accent
  property string fontFamily: Style.font.family
  property string wakeTip: ""
  property string napTip: ""
  property string neverTip: ""
  property string allowTip: ""

  readonly property bool napping: app.status === "napping"
  readonly property bool waiting: app.status === "waiting"
  readonly property bool onScreen: app.status === "visible"
  readonly property real iconSize: Style.space(26)

  signal primaryAction()
  signal neverToggled()
  signal hovered(bool isHovered)

  hasCursor: rowCursor
  implicitHeight: Math.max(iconBox.height, labels.implicitHeight) + Style.space(14)

  function iconSourceFor(klass) {
    if (!klass) return ""
    var entry = DesktopEntries.heuristicLookup(klass)
    var names = []
    if (entry && entry.icon) names.push(entry.icon)
    names.push(klass, klass.toLowerCase())
    for (var i = 0; i < names.length; i++) {
      var path = Quickshell.iconPath(names[i], true)
      if (path && path.length > 0) return path
    }
    return ""
  }

  MouseArea {
    id: hoverArea
    anchors.fill: parent
    hoverEnabled: true
    acceptedButtons: Qt.LeftButton
    onEntered: root.hovered(true)
    onExited: root.hovered(false)
    onClicked: root.primaryAction()
  }

  Item {
    id: iconBox
    anchors.left: parent.left
    anchors.leftMargin: Style.space(8)
    anchors.verticalCenter: parent.verticalCenter
    width: root.iconSize + Style.space(8)
    height: width

    // Countdown ring for a waiting app.
    Canvas {
      id: ring
      anchors.fill: parent
      visible: root.waiting
      property real progress: root.progress
      property color track: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.12)
      property color fill: Commons.Color.warning
      onProgressChanged: requestPaint()
      onTrackChanged: requestPaint()
      onFillChanged: requestPaint()
      onVisibleChanged: if (visible) requestPaint()
      onPaint: {
        var ctx = getContext("2d")
        ctx.reset()
        var w = Math.max(2, Math.round(Style.space(2)))
        var r = Math.min(width, height) / 2 - w
        var cx = width / 2
        var cy = height / 2
        ctx.lineWidth = w
        ctx.lineCap = "round"
        ctx.strokeStyle = track
        ctx.beginPath()
        ctx.arc(cx, cy, r, 0, Math.PI * 2)
        ctx.stroke()
        if (progress > 0) {
          ctx.strokeStyle = fill
          ctx.beginPath()
          var start = -Math.PI / 2
          var end = start + Math.PI * 2 * Math.min(1, progress) * (LayoutMirroring.enabled ? -1 : 1)
          ctx.arc(cx, cy, r, start, end, LayoutMirroring.enabled)
          ctx.stroke()
        }
      }
    }

    Image {
      id: icon
      anchors.centerIn: parent
      width: root.iconSize
      height: root.iconSize
      sourceSize: Qt.size(root.iconSize * 2, root.iconSize * 2)
      source: root.iconSourceFor(root.app.klass || "")
      fillMode: Image.PreserveAspectFit
      asynchronous: true
      smooth: true
      mipmap: true
      visible: status === Image.Ready
      opacity: root.napping ? 0.45 : (root.onScreen ? 0.75 : 1)
      Behavior on opacity { NumberAnimation { duration: Style.duration(200) } }
    }

    // A letter when the app has no icon in the theme.
    Rectangle {
      anchors.centerIn: parent
      width: root.iconSize
      height: root.iconSize
      radius: Math.min(width / 2, Math.max(Style.cornerRadius, Style.space(6)))
      visible: icon.status !== Image.Ready
      color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.10)
      opacity: root.napping ? 0.55 : 1

      Text {
        anchors.centerIn: parent
        textFormat: Text.PlainText
        text: String(root.app.name || "?").charAt(0).toUpperCase()
        color: root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.title
        font.bold: true
      }
    }

    Rectangle {
      visible: root.napping
      anchors.right: parent.right
      anchors.bottom: parent.bottom
      width: Style.space(14)
      height: width
      radius: width / 2
      color: root.accent

      Text {
        anchors.centerIn: parent
        textFormat: Text.PlainText
        // md-weather_night
        text: "\u{F0594}"
        color: Commons.Color.background
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
      }
    }
  }

  Column {
    id: labels
    anchors.left: iconBox.right
    anchors.leftMargin: Style.space(10)
    anchors.right: metaText.left
    anchors.rightMargin: Style.space(8)
    anchors.verticalCenter: parent.verticalCenter
    spacing: Style.space(2)

    Text {
      width: parent.width
      horizontalAlignment: Text.AlignLeft
      textFormat: Text.PlainText
      text: root.app.name || ""
      color: root.foreground
      opacity: root.onScreen ? 0.8 : 1
      font.family: root.fontFamily
      font.pixelSize: Style.font.body
      font.bold: true
      elide: Text.ElideRight
    }

    Item {
      width: parent.width
      implicitHeight: subText.implicitHeight

      Text {
        id: subIcon
        anchors.left: parent.left
        anchors.verticalCenter: parent.verticalCenter
        visible: root.subtitleIcon !== ""
        width: visible ? implicitWidth : 0
        textFormat: Text.PlainText
        text: root.subtitleIcon
        color: subText.color
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
      }

      Text {
        id: subText
        anchors.left: subIcon.right
        anchors.leftMargin: subIcon.visible ? Style.space(4) : 0
        anchors.right: parent.right
        horizontalAlignment: Text.AlignLeft
        textFormat: Text.PlainText
        text: root.subtitle
        color: root.napping ? root.accent
          : root.waiting ? Commons.Color.warning
          : Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.6)
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        elide: Text.ElideRight
      }
    }

    // How far through its wait a hidden app is.
    Rectangle {
      visible: root.waiting
      width: parent.width
      height: Math.max(2, Style.space(2))
      radius: height / 2
      color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.10)

      Rectangle {
        anchors.left: parent.left
        anchors.top: parent.top
        anchors.bottom: parent.bottom
        width: parent.width * Math.min(1, Math.max(0, root.progress))
        radius: parent.radius
        color: Commons.Color.warning
        Behavior on width { NumberAnimation { duration: Style.duration(240); easing.type: Easing.Bezier; easing.bezierCurve: Style.easeOut } }
      }
    }
  }

  Text {
    id: metaText
    anchors.right: actions.left
    anchors.rightMargin: Style.space(8)
    anchors.verticalCenter: parent.verticalCenter
    visible: root.meta !== ""
    width: visible ? implicitWidth : 0
    textFormat: Text.PlainText
    text: root.meta
    color: root.metaColor
    font.family: root.fontFamily
    font.pixelSize: root.metaStrong ? Style.font.body : Style.font.caption
    font.bold: root.metaStrong
    font.features: { "tnum": 1 }
  }

  Row {
    id: actions
    anchors.right: parent.right
    anchors.rightMargin: Style.space(6)
    anchors.verticalCenter: parent.verticalCenter
    spacing: Style.space(2)

    PanelActionButton {
      // Wake a napping app, or put a hidden one to sleep now.
      visible: !root.onScreen && !root.app.never
      enabled: root.napping || root.waiting || root.app.reason === "woken"
      // md-weather_sunny / md-sleep
      iconText: root.napping ? "\u{F0599}" : "\u{F04B2}"
      tooltipText: root.napping ? root.wakeTip : root.napTip
      foreground: root.foreground
      fontFamily: root.fontFamily
      onClicked: root.primaryAction()
    }

    PanelActionButton {
      // Keep awake (never nap) or allow napping again.
      // md-coffee (kept awake) / md-coffee_outline
      iconText: root.app.never ? "\u{F0176}" : "\u{F06CA}"
      tooltipText: root.app.never ? root.allowTip : root.neverTip
      foreground: root.app.never ? root.accent : root.foreground
      hoverColor: root.foreground
      fontFamily: root.fontFamily
      onClicked: root.neverToggled()
    }
  }
}
