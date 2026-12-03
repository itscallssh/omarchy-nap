import QtQuick
import qs.Commons
import qs.Commons as Commons

// What Nap learned about one app: how often you come back to it, and the
// wait it settled on, drawn against the base wait.
Item {
  id: root

  property string name: ""
  property string detail: ""
  property string waitText: ""
  property real ratio: 1           // learned wait / base wait
  property color foreground: Commons.Color.foreground
  property color accent: Commons.Color.accent
  property string fontFamily: Style.font.family

  implicitHeight: col.implicitHeight + Style.space(10)

  Column {
    id: col
    anchors.left: parent.left
    anchors.right: parent.right
    anchors.verticalCenter: parent.verticalCenter
    anchors.leftMargin: Style.space(4)
    anchors.rightMargin: Style.space(4)
    spacing: Style.space(4)

    Item {
      width: parent.width
      implicitHeight: nameText.implicitHeight

      Text {
        id: nameText
        anchors.left: parent.left
        anchors.right: waitLabel.left
        anchors.rightMargin: Style.space(8)
        horizontalAlignment: Text.AlignLeft
        textFormat: Text.PlainText
        text: root.name
        elide: Text.ElideRight
        color: root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
        font.bold: true
      }

      Text {
        id: waitLabel
        anchors.right: parent.right
        textFormat: Text.PlainText
        text: root.waitText
        color: root.ratio > 1.05 ? Commons.Color.warning : root.ratio < 0.95 ? root.accent : Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.6)
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        font.bold: true
      }
    }

    // The learned wait against the base: the tick marks the base.
    Item {
      width: parent.width
      height: Math.max(3, Style.space(4))

      Rectangle {
        anchors.fill: parent
        radius: height / 2
        color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.08)
      }

      Rectangle {
        anchors.left: parent.left
        anchors.top: parent.top
        anchors.bottom: parent.bottom
        radius: height / 2
        width: parent.width * Math.min(1, Math.max(0.04, root.ratio / 4))
        color: waitLabel.color
        opacity: 0.8
        Behavior on width { NumberAnimation { duration: Style.duration(280); easing.type: Easing.Bezier; easing.bezierCurve: Style.easeOut } }
      }

      Rectangle {
        x: LayoutMirroring.enabled ? parent.width * 0.75 - width : parent.width * 0.25
        y: -Style.space(2)
        width: Math.max(1, Style.space(1))
        height: parent.height + Style.space(4)
        color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.45)
      }
    }

    Text {
      width: parent.width
      horizontalAlignment: Text.AlignLeft
      textFormat: Text.PlainText
      text: root.detail
      elide: Text.ElideRight
      color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.55)
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
    }
  }
}
