import QtQuick
import qs.Commons

// One tab's page. It fills its parent, and slides and fades in from the side
// it sits on when its tab is picked.
Item {
  id: page

  property int pageIndex: 0
  property int currentIndex: 0
  property bool live: true

  readonly property int offset: pageIndex - currentIndex
  readonly property bool current: offset === 0 && live

  width: parent ? parent.width : 0
  height: parent ? parent.height : 0
  x: (LayoutMirroring.enabled ? -offset : offset) * Style.space(36)
  opacity: current ? 1 : 0
  visible: opacity > 0.01
  enabled: current

  Behavior on x { NumberAnimation { duration: Style.duration(240); easing.type: Easing.Bezier; easing.bezierCurve: Style.easeOut } }
  Behavior on opacity { NumberAnimation { duration: Style.duration(200) } }
}
