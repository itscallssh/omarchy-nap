pragma ComponentBehavior: Bound

import QtQuick
import qs.Commons
import qs.Commons as Commons

// The hero's moon. While apps nap, three small z's drift up from it and fade,
// one after another. They stop when the panel closes or motion is off.
Item {
  id: root

  property color foreground: Commons.Color.foreground
  property color accent: Commons.Color.accent
  property string fontFamily: Style.font.family
  property bool sleeping: false
  property bool running: true
  property real glyphSize: Style.font.display

  implicitWidth: moon.implicitWidth + Style.space(10)
  implicitHeight: Math.max(moon.implicitHeight, glyphSize * 1.25)

  Text {
    id: moon
    anchors.left: parent.left
    anchors.verticalCenter: parent.verticalCenter
    textFormat: Text.PlainText
    // md-weather_night
    text: "\u{F0594}"
    color: root.sleeping ? root.accent : root.foreground
    font.family: root.fontFamily
    font.pixelSize: root.glyphSize
    Behavior on color { ColorAnimation { duration: Style.duration(220) } }
  }

  Repeater {
    model: 3

    Text {
      id: zed
      required property int index
      readonly property real startX: moon.x + moon.paintedWidth * 0.78 + index * Style.space(3)
      readonly property real startY: moon.y + moon.height * 0.30
      textFormat: Text.PlainText
      text: "z"
      color: root.accent
      font.family: root.fontFamily
      font.pixelSize: Math.round(root.glyphSize * (0.30 + index * 0.08))
      font.bold: true
      x: startX
      y: startY
      opacity: 0
      visible: root.sleeping && !Style.reduceMotion

      SequentialAnimation {
        running: zed.visible && root.running
        loops: Animation.Infinite
        onRunningChanged: if (!running) { zed.opacity = 0; zed.y = zed.startY; zed.x = zed.startX }

        PauseAnimation { duration: zed.index * 700 }
        ParallelAnimation {
          NumberAnimation { target: zed; property: "y"; from: zed.startY; to: zed.startY - root.glyphSize * 0.75; duration: 2100; easing.type: Easing.OutCubic }
          NumberAnimation { target: zed; property: "x"; from: zed.startX; to: zed.startX + root.glyphSize * 0.22; duration: 2100; easing.type: Easing.OutCubic }
          SequentialAnimation {
            NumberAnimation { target: zed; property: "opacity"; from: 0; to: 0.85; duration: 500; easing.type: Easing.OutCubic }
            NumberAnimation { target: zed; property: "opacity"; to: 0; duration: 1600; easing.type: Easing.OutCubic }
          }
        }
        PauseAnimation { duration: (2 - zed.index) * 700 }
      }
    }
  }
}
