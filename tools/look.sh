#!/bin/bash
# Renders Nap's bar icon with its panel open, in a headless compositor,
# against a fake napd state, and saves a screenshot.
#   tools/look.sh <state.json> <out.png> [theme] [language]
set -euo pipefail
here=$(cd "$(dirname "$0")/.." && pwd)
state=$(realpath "$1"); out=$(realpath -m "$2"); theme=${3:-tokyo-night}; lang=${4:-en}
: "${OMARCHY_PATH:?set OMARCHY_PATH to an Omarchy checkout}"
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
mkdir -p "$work/config" "$work/home/.local/state/omarchy/current" "$work/cfg/omarchy" "$XDG_RUNTIME_DIR/omarchy-nap"
for item in "$OMARCHY_PATH"/shell/*; do
  [[ $(basename "$item") == shell.qml ]] || ln -s "$item" "$work/config/$(basename "$item")"
done
python3 "$here/tools/theme_shell.py" "$OMARCHY_PATH" "$OMARCHY_PATH/themes/$theme" "$work/home/.local/state/omarchy/current/theme"
# Turn napAt / nappedSince offsets (seconds from now) into epochs.
now=$(date +%s)
if [[ ${LOOK_RAW:-0} == 1 ]]; then cp "$state" "$XDG_RUNTIME_DIR/omarchy-nap/state.json.look"; fi
[[ ${LOOK_RAW:-0} == 1 ]] || jq --argjson now "$now" '.apps |= ((. // []) | map(
  (if .napAt > 0 then .napAt = ($now + .napAt) else . end)
  | (if .nappedSince > 0 then .nappedSince = ($now - .nappedSince) else . end)))
  | (if (.pausedUntil // 0) > 0 then .pausedUntil = ($now + .pausedUntil) else . end)' "$state" > "$XDG_RUNTIME_DIR/omarchy-nap/state.json"
[[ ${LOOK_RAW:-0} == 1 ]] && mv "$XDG_RUNTIME_DIR/omarchy-nap/state.json.look" "$XDG_RUNTIME_DIR/omarchy-nap/state.json"
echo "$lang" > "$work/cfg/omarchy/language"
plugin_url="file://$here/BarWidget.qml"
cat > "$work/config/shell.qml" <<QML
//@ pragma IconTheme Papirus-Dark
import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons
import qs.Ui

ShellRoot {
  id: root
  property var widget: null
  PanelWindow {
    id: barWin
    anchors { top: true; left: true; right: true }
    implicitHeight: Style.bar.sizeHorizontal
    color: Commons.Color.bar && Commons.Color.bar.background ? Commons.Color.bar.background : Commons.Color.background
    PluginBarApi {
      id: api
      pluginId: "io.github.itscallssh.nap"
      moduleName: "io.github.itscallssh.nap"
      foreground: Commons.Color.foreground
      barForeground: Commons.Color.foreground
      background: Commons.Color.background
      urgent: Commons.Color.urgent
      fontFamily: Style.font.family
      barSize: Style.bar.sizeHorizontal
      _requestPopout: function(o) { api.activePopout = o }
      _releasePopout: function(o) { if (api.activePopout === o) api.activePopout = null }
    }
    Item { id: host; anchors.right: parent.right; anchors.rightMargin: 180; anchors.verticalCenter: parent.verticalCenter; height: Style.bar.sizeHorizontal; width: 60 }
  }
  Timer {
    interval: 900; running: true; repeat: true
    property int step: 0
    onTriggered: {
      step++
      if (step === 1) {
        var c = Qt.createComponent("$plugin_url")
        if (c.status !== Component.Ready) { console.log("LOOK_ERROR " + c.errorString()); Qt.quit(); return }
        root.widget = c.createObject(host, { bar: api, moduleName: "io.github.itscallssh.nap", height: Style.bar.sizeHorizontal })
        if (!root.widget) { console.log("LOOK_ERROR " + c.errorString()); Qt.quit(); return }
        root.widget.anchors.right = host.right
        root.widget.anchors.verticalCenter = host.verticalCenter
      } else if (step === 3) {
        root.widget.open()
        if ("${LOOK_TAB:-}" !== "") root.widget.tab = "${LOOK_TAB:-apps}"
      } else if (step === 4 && "${LOOK_CURSOR:-}" !== "") {
        root.widget.cursorActive = true; root.widget.cursor = Number("${LOOK_CURSOR:-0}")
      } else if (step === 7) {
        console.log("LOOK_READY");
      } else if ("${LOOK_DEMO:-0}" === "1" && step < 9 + ${LOOK_DEMO_STEPS:-14}) {
        // Demo: walk through the tabs while the caller changes the state.
        var plan = ["apps", "apps", "apps", "apps", "insights", "insights", "settings", "settings", "apps", "apps", "apps", "apps", "apps", "apps"]
        root.widget.tab = plan[(step - 8) % plan.length]
      } else if (step >= 9) { Qt.quit() }
    }
  }
}
QML
log="$work/log"
XDG_CONFIG_HOME="$work/cfg" HOME="$work/home" OMARCHY_LANGUAGE_FILE="$work/cfg/omarchy/language" \
  quickshell -p "$work/config" > "$log" 2>&1 &
qpid=$!
for _ in $(seq 1 80); do grep -q "LOOK_READY\|LOOK_ERROR" "$log" && break; sleep 0.1; done
if [[ ${LOOK_DEMO:-0} == 1 ]]; then
  mkdir -p "$out"; i=0
  while kill -0 $qpid 2>/dev/null; do grim -g "${LOOK_GEOM:-1060,20 560x520}" "$out/$(printf %04d $i).png" 2>/dev/null || true; i=$((i+1)); [[ -n ${LOOK_HOOK:-} && $i == ${LOOK_HOOK_AT:-30} ]] && bash -c "$LOOK_HOOK"; done
else
  grep -q LOOK_READY "$log" && grim "$out"
fi
wait $qpid || true
grep -E "LOOK_ERROR|WARN|ERROR|TypeError|ReferenceError|qrc|\.qml:" "$log" | grep -v "Bar.qml\|fontconfig" | sort -u | head -40 || true
echo "saved $out"
