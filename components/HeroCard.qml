import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// The top of the panel: the moon, what Nap is doing in one big line, what
// that means right now in a smaller one, a status pill and the on/off switch.
Rectangle {
  id: root

  property string mode: "watching"      // napping | watching | paused | off | stopped
  property string title: ""
  property string statusText: ""
  property string headline: ""
  property string detail: ""
  property bool switchVisible: true
  property bool switchChecked: false
  property bool switchBusy: false
  property bool animate: true
  property color foreground: Commons.Color.foreground
  property color accent: Commons.Color.accent
  property string fontFamily: Style.font.family

  signal switchToggled(bool checked)

  readonly property color modeColor: mode === "napping" ? accent
    : mode === "paused" ? Commons.Color.warning
    : mode === "watching" ? Qt.rgba(foreground.r, foreground.g, foreground.b, 0.75)
    : Commons.Color.muted
  readonly property real pad: Style.space(14)

  implicitHeight: content.implicitHeight + pad * 2
  radius: Math.max(Style.cornerRadius, Style.space(6))
  color: Qt.rgba(modeColor.r, modeColor.g, modeColor.b, mode === "napping" ? 0.09 : 0.05)
  border.width: 1
  border.color: Qt.rgba(modeColor.r, modeColor.g, modeColor.b, mode === "napping" ? 0.35 : 0.14)
  Behavior on color { ColorAnimation { duration: Style.duration(240) } }
  Behavior on border.color { ColorAnimation { duration: Style.duration(240) } }

  Column {
    id: content
    anchors.left: parent.left
    anchors.right: parent.right
    anchors.top: parent.top
    anchors.margins: root.pad
    spacing: Style.space(10)

    Item {
      width: parent.width
      implicitHeight: Math.max(moon.implicitHeight, titleColumn.implicitHeight, power.implicitHeight)

      NapMoon {
        id: moon
        anchors.left: parent.left
        anchors.verticalCenter: parent.verticalCenter
        foreground: root.foreground
        accent: root.accent
        fontFamily: root.fontFamily
        sleeping: root.mode === "napping"
        running: root.animate
      }

      Column {
        id: titleColumn
        anchors.left: moon.right
        anchors.leftMargin: Style.space(6)
        anchors.right: power.left
        anchors.rightMargin: Style.space(10)
        anchors.verticalCenter: parent.verticalCenter
        spacing: Style.space(4)

        Text {
          width: parent.width
          horizontalAlignment: Text.AlignLeft
          textFormat: Text.PlainText
          text: root.title
          color: root.foreground
          font.family: root.fontFamily
          font.pixelSize: Style.font.title
          font.bold: true
          elide: Text.ElideRight
        }

        // Status pill: a dot that breathes while apps are asleep.
        Rectangle {
          id: pill
          implicitWidth: pillRow.implicitWidth + Style.space(14)
          implicitHeight: pillRow.implicitHeight + Style.space(4)
          width: Math.min(implicitWidth, parent.width)
          height: implicitHeight
          radius: height / 2
          color: Qt.rgba(root.modeColor.r, root.modeColor.g, root.modeColor.b, 0.16)

          Row {
            id: pillRow
            anchors.centerIn: parent
            spacing: Style.space(5)

            Rectangle {
              id: dot
              anchors.verticalCenter: parent.verticalCenter
              width: Style.space(6)
              height: width
              radius: width / 2
              color: root.modeColor

              SequentialAnimation on opacity {
                running: root.animate && root.mode === "napping"
                loops: Animation.Infinite
                alwaysRunToEnd: true
                NumberAnimation { from: 1; to: 0.3; duration: 1400; easing.type: Easing.InOutSine }
                NumberAnimation { from: 0.3; to: 1; duration: 1400; easing.type: Easing.InOutSine }
              }
            }

            Text {
              anchors.verticalCenter: parent.verticalCenter
              textFormat: Text.PlainText
              text: root.statusText.toUpperCase()
              color: root.modeColor
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
              font.bold: true
              font.letterSpacing: 1
            }
          }
        }
      }

      ToggleSwitch {
        id: power
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        visible: root.switchVisible
        checked: root.switchChecked
        busy: root.switchBusy
        foreground: root.foreground
        accent: root.accent
        onToggled: root.switchToggled(checked)
      }
    }

    Column {
      width: parent.width
      spacing: Style.space(3)
      visible: root.headline !== "" || root.detail !== ""

      Text {
        width: parent.width
        visible: root.headline !== ""
        horizontalAlignment: Text.AlignLeft
        textFormat: Text.PlainText
        wrapMode: Text.WordWrap
        text: root.headline
        color: root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.heading
        font.bold: true
      }

      Text {
        width: parent.width
        visible: root.detail !== ""
        horizontalAlignment: Text.AlignLeft
        textFormat: Text.PlainText
        wrapMode: Text.WordWrap
        text: root.detail
        color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.68)
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
        lineHeight: 1.15
      }
    }
  }
}
