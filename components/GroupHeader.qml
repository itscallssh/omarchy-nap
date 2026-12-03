import QtQuick
import qs.Commons
import qs.Commons as Commons

// "● NAPPING  3" above a group of app rows.
Item {
  id: root

  property string text: ""
  property int count: 0
  property string countText: String(count)
  property color dotColor: Commons.Color.accent
  property color foreground: Commons.Color.foreground
  property string fontFamily: Style.font.family

  implicitHeight: row.implicitHeight + Style.space(10)

  Row {
    id: row
    anchors.left: parent.left
    anchors.leftMargin: Style.space(8)
    anchors.bottom: parent.bottom
    anchors.bottomMargin: Style.space(3)
    spacing: Style.space(6)

    Rectangle {
      anchors.verticalCenter: parent.verticalCenter
      width: Style.space(6)
      height: width
      radius: width / 2
      color: root.dotColor
    }

    Text {
      anchors.verticalCenter: parent.verticalCenter
      textFormat: Text.PlainText
      text: root.text.toUpperCase()
      color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.72)
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      font.bold: true
      font.letterSpacing: 1
    }

    Rectangle {
      anchors.verticalCenter: parent.verticalCenter
      implicitWidth: Math.max(height, countLabel.implicitWidth + Style.space(8))
      width: implicitWidth
      height: countLabel.implicitHeight + Style.space(2)
      radius: height / 2
      color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.09)

      Text {
        id: countLabel
        anchors.centerIn: parent
        textFormat: Text.PlainText
        text: root.countText
        color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.72)
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        font.bold: true
      }
    }
  }
}
