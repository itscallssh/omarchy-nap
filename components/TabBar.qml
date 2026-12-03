pragma ComponentBehavior: Bound

import QtQuick
import qs.Commons
import qs.Commons as Commons

// A segmented row of tabs with a pill that slides to the current one.
Item {
  id: root

  property var tabs: []            // [{ value, label, icon }]
  property string current: ""
  property color foreground: Commons.Color.foreground
  property color accent: Commons.Color.accent
  property string fontFamily: Style.font.family

  signal picked(string value)

  readonly property int currentIndex: {
    for (var i = 0; i < tabs.length; i++) if (tabs[i].value === current) return i
    return 0
  }
  readonly property real slotWidth: tabs.length > 0 ? (width - pad * 2) / tabs.length : width
  readonly property real pad: Style.space(3)

  implicitHeight: Style.space(34)

  Rectangle {
    anchors.fill: parent
    radius: Math.min(height / 2, Math.max(Style.cornerRadius, Style.space(6)))
    color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.06)
  }

  Rectangle {
    id: indicator
    y: root.pad
    height: parent.height - root.pad * 2
    width: root.slotWidth
    x: root.pad + root.slotWidth * (LayoutMirroring.enabled ? root.tabs.length - 1 - root.currentIndex : root.currentIndex)
    radius: Math.min(height / 2, Math.max(Style.cornerRadius - 1, Style.space(5)))
    color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.18)
    border.width: 1
    border.color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.45)
    Behavior on x { NumberAnimation { duration: Style.duration(240); easing.type: Easing.Bezier; easing.bezierCurve: Style.easeOut } }
  }

  Row {
    anchors.fill: parent
    anchors.margins: root.pad

    Repeater {
      model: root.tabs

      Item {
        id: tab
        required property var modelData
        required property int index
        readonly property bool active: index === root.currentIndex
        width: root.slotWidth
        height: parent.height

        Row {
          anchors.centerIn: parent
          spacing: Style.space(6)

          Text {
            anchors.verticalCenter: parent.verticalCenter
            textFormat: Text.PlainText
            text: tab.modelData.icon || ""
            visible: text !== ""
            color: tab.active ? root.accent : Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.55)
            font.family: root.fontFamily
            font.pixelSize: Style.font.body
            Behavior on color { ColorAnimation { duration: Style.duration(200) } }
          }

          Text {
            anchors.verticalCenter: parent.verticalCenter
            textFormat: Text.PlainText
            text: tab.modelData.label || ""
            color: tab.active ? root.foreground : Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.6)
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
            font.bold: tab.active
            Behavior on color { ColorAnimation { duration: Style.duration(200) } }
          }
        }

        MouseArea {
          anchors.fill: parent
          cursorShape: Qt.PointingHandCursor
          onClicked: root.picked(tab.modelData.value)
        }
      }
    }
  }
}
