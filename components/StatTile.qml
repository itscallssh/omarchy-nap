import QtQuick
import qs.Commons
import qs.Commons as Commons

// One figure with its caption: "41m · SAVED TODAY".
Rectangle {
  id: root

  property string value: ""
  property string caption: ""
  property color foreground: Commons.Color.foreground
  property color accent: Commons.Color.accent
  property bool highlight: false
  property string fontFamily: Style.font.family
  property string icon: ""

  Text {
    anchors.top: parent.top
    anchors.right: parent.right
    anchors.topMargin: Style.space(8)
    anchors.rightMargin: Style.space(9)
    visible: root.icon !== ""
    textFormat: Text.PlainText
    text: root.icon
    color: root.highlight ? root.accent : Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.35)
    font.family: root.fontFamily
    font.pixelSize: Style.font.body
  }

  implicitHeight: column.implicitHeight + Style.space(18)
  radius: Style.cornerRadius
  color: Qt.rgba(foreground.r, foreground.g, foreground.b, 0.05)
  border.width: 1
  border.color: highlight ? Qt.rgba(accent.r, accent.g, accent.b, 0.55) : Qt.rgba(foreground.r, foreground.g, foreground.b, 0.08)

  Behavior on border.color { ColorAnimation { duration: Style.duration(200) } }

  Column {
    id: column
    anchors.left: parent.left
    anchors.right: parent.right
    anchors.verticalCenter: parent.verticalCenter
    anchors.leftMargin: Style.space(10)
    anchors.rightMargin: Style.space(10)
    spacing: Style.space(3)

    Text {
      width: parent.width
      horizontalAlignment: Text.AlignLeft
      textFormat: Text.PlainText
      text: root.value
      color: root.highlight ? root.accent : root.foreground
      font.family: root.fontFamily
      font.pixelSize: Style.font.heading
      font.bold: true
      elide: Text.ElideRight
      Behavior on color { ColorAnimation { duration: Style.duration(200) } }
    }

    Text {
      width: parent.width
      horizontalAlignment: Text.AlignLeft
      textFormat: Text.PlainText
      text: root.caption.toUpperCase()
      color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.6)
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      font.bold: true
      font.letterSpacing: 0.8
      elide: Text.ElideRight
    }
  }
}
