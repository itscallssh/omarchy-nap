pragma ComponentBehavior: Bound

import QtQuick
import qs.Commons
import qs.Commons as Commons

// CPU time saved in each of the last 24 hours, the newest on the right
// (mirrored in right-to-left languages). Bars grow in when the data changes.
Item {
  id: root

  property var values: []          // 24 numbers, 0..1
  property color foreground: Commons.Color.foreground
  property color accent: Commons.Color.accent
  property string fontFamily: Style.font.family
  property string startLabel: ""
  property string endLabel: ""
  property string emptyLabel: ""
  property int hoveredIndex: -1
  readonly property bool empty: {
    for (var i = 0; i < values.length; i++) if (values[i] > 0) return false
    return true
  }

  implicitHeight: plot.height + labels.implicitHeight + Style.space(4)

  Item {
    id: plot
    anchors.left: parent.left
    anchors.right: parent.right
    anchors.top: parent.top
    height: Style.space(56)

    Rectangle {
      anchors.left: parent.left
      anchors.right: parent.right
      anchors.bottom: parent.bottom
      height: 1
      color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.14)
    }

    Row {
      id: barsRow
      anchors.fill: parent
      spacing: Math.max(2, Style.space(3))

      Repeater {
        model: 24

        Item {
          id: slot
          required property int index
          readonly property real fraction: root.values.length > index ? root.values[index] : 0
          readonly property bool newest: index === 23
          readonly property bool hot: root.hoveredIndex === index
          readonly property bool dimmed: root.hoveredIndex >= 0 && !hot
          width: (barsRow.width - barsRow.spacing * 23) / 24
          height: barsRow.height

          Rectangle {
            anchors.bottom: parent.bottom
            width: parent.width
            radius: Math.min(width / 2, Style.space(2))
            height: slot.fraction > 0 ? Math.max(Style.space(3), slot.fraction * (parent.height - Style.space(2))) : 0
            color: slot.hot || (slot.newest && root.hoveredIndex < 0) ? root.accent : Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.45 + 0.4 * slot.fraction)
            opacity: slot.dimmed ? 0.45 : 1
            Behavior on height { NumberAnimation { duration: Style.duration(260); easing.type: Easing.Bezier; easing.bezierCurve: Style.easeOut } }
            Behavior on opacity { NumberAnimation { duration: Style.duration(120) } }
          }

          // The hovered hour's column, even where it saved nothing.
          Rectangle {
            anchors.fill: parent
            z: -1
            radius: Math.min(width / 2, Style.space(2))
            visible: slot.hot
            color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.06)
          }
        }
      }
    }

    MouseArea {
      anchors.fill: parent
      hoverEnabled: true
      visible: !root.empty
      onPositionChanged: function(mouse) {
        var slotWidth = barsRow.width / 24
        var i = Math.floor(mouse.x / slotWidth)
        if (LayoutMirroring.enabled) i = 23 - i
        root.hoveredIndex = Math.max(0, Math.min(23, i))
      }
      onExited: root.hoveredIndex = -1
    }

    Text {
      anchors.centerIn: parent
      visible: root.empty && root.emptyLabel !== ""
      width: parent.width - Style.space(20)
      horizontalAlignment: Text.AlignHCenter
      wrapMode: Text.WordWrap
      textFormat: Text.PlainText
      text: root.emptyLabel
      color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.5)
      font.family: root.fontFamily
      font.pixelSize: Style.font.bodySmall
    }
  }

  Item {
    id: labels
    anchors.left: parent.left
    anchors.right: parent.right
    anchors.top: plot.bottom
    anchors.topMargin: Style.space(4)
    implicitHeight: startText.implicitHeight

    Text {
      id: startText
      anchors.left: parent.left
      textFormat: Text.PlainText
      text: root.startLabel
      color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.45)
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
    }

    Text {
      anchors.right: parent.right
      textFormat: Text.PlainText
      text: root.endLabel
      color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.45)
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
    }
  }
}
