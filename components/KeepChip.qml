import QtQuick
import qs.Commons
import qs.Commons as Commons

// One keep-awake signal as a chip: its icon, its name, on or off.
Rectangle {
  id: root

  property string icon: ""
  property string label: ""
  property bool checked: true
  property bool hasCursor: false
  property color foreground: Commons.Color.foreground
  property color accent: Commons.Color.accent
  property string fontFamily: Style.font.family

  signal clicked()
  signal hovered(bool isHovered)

  readonly property bool hot: hasCursor || mouse.containsMouse

  implicitHeight: Style.space(32)
  radius: Math.min(height / 2, Math.max(Style.cornerRadius, Style.space(6)))
  color: checked ? Qt.rgba(accent.r, accent.g, accent.b, hot ? 0.22 : 0.14)
                 : Qt.rgba(foreground.r, foreground.g, foreground.b, hot ? 0.10 : 0.04)
  border.width: 1
  border.color: hasCursor ? accent
    : checked ? Qt.rgba(accent.r, accent.g, accent.b, 0.4)
    : Qt.rgba(foreground.r, foreground.g, foreground.b, 0.1)
  Behavior on color { ColorAnimation { duration: Style.duration(160) } }
  Behavior on border.color { ColorAnimation { duration: Style.duration(160) } }

  Row {
    anchors.left: parent.left
    anchors.leftMargin: Style.space(10)
    anchors.right: parent.right
    anchors.rightMargin: Style.space(8)
    anchors.verticalCenter: parent.verticalCenter
    spacing: Style.space(7)

    Text {
      id: glyph
      anchors.verticalCenter: parent.verticalCenter
      textFormat: Text.PlainText
      text: root.icon
      color: root.checked ? root.accent : Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.45)
      font.family: root.fontFamily
      font.pixelSize: Style.font.body
    }

    Text {
      anchors.verticalCenter: parent.verticalCenter
      width: parent.width - glyph.width - parent.spacing
      horizontalAlignment: Text.AlignLeft
      textFormat: Text.PlainText
      text: root.label
      elide: Text.ElideRight
      color: root.checked ? root.foreground : Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.55)
      font.family: root.fontFamily
      font.pixelSize: Style.font.bodySmall
      font.strikeout: !root.checked
    }
  }

  MouseArea {
    id: mouse
    anchors.fill: parent
    hoverEnabled: true
    cursorShape: Qt.PointingHandCursor
    onEntered: root.hovered(true)
    onExited: root.hovered(false)
    onClicked: root.clicked()
  }
}
