import QtQuick
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io
import qs.Commons
import qs.Ui

BarWidget {
  id: root
  moduleName: "io.github.olivoil.omarchy-keyboard-switcher"

  property var snapshot: ({})
  property bool backendReady: false
  property bool backendBusy: false
  property string backendError: ""
  property bool refreshPending: false
  readonly property int backendTimeoutMs: 5000

  readonly property string backendCommand: {
    var url = String(Qt.resolvedUrl("bin/keyboard-layout-switcher"))
    return decodeURIComponent(url.replace(/^file:\/\//, ""))
  }
  readonly property var keyboards: Array.isArray(snapshot.keyboards) ? snapshot.keyboards : []
  readonly property string selectedKeyboardId: String(snapshot.selectedKeyboard || "")
  readonly property var selectedKeyboard: keyboardById(selectedKeyboardId)
  readonly property var primaryKeyboard: {
    for (var i = 0; i < keyboards.length; i++)
      if (keyboards[i].main === true) return keyboards[i]
    return keyboards.length > 0 ? keyboards[0] : null
  }
  readonly property int differingKeyboardCount: {
    if (!primaryKeyboard) return 0
    var count = 0
    for (var i = 0; i < keyboards.length; i++)
      if (keyboards[i].id !== primaryKeyboard.id
          && keyboards[i].currentLayoutId !== primaryKeyboard.currentLayoutId) count++
    return count
  }
  readonly property string indicatorLabel: primaryKeyboard
    ? String(primaryKeyboard.currentBrief || "KB")
      + (differingKeyboardCount > 0 ? " +" + differingKeyboardCount : "")
    : "KB"
  readonly property string indicatorText: "\uf11c  " + indicatorLabel
  readonly property string indicatorTooltip: {
    if (backendError) return "Keyboard Layout Switcher\n" + backendError
    if (keyboards.length === 0) return "Keyboard Layout Switcher\nNo keyboard found"
    var lines = []
    for (var i = 0; i < keyboards.length; i++)
      lines.push(String(keyboards[i].name || keyboards[i].id) + ": "
        + String(keyboards[i].currentName || "Unknown layout"))
    return lines.join("\n")
  }
  readonly property bool opened: panelLoader.item ? panelLoader.item.opened === true : false
  readonly property bool popoutSwitchClosing: panelLoader.item
    ? panelLoader.item.popoutSwitchClosing === true : false

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  function keyboardById(identifier) {
    for (var i = 0; i < keyboards.length; i++)
      if (String(keyboards[i].id) === String(identifier)) return keyboards[i]
    return null
  }

  function plainSharedText(value) {
    return String(value || "")
      .replace(/[\u0000-\u001f\u007f]/g, " ")
      .replace(/&/g, "\uff06")
      .replace(/</g, "\u2039")
      .replace(/>/g, "\u203a")
  }

  function refresh() {
    if (snapshotProcess.running) {
      refreshPending = true
      return
    }
    refreshPending = false
    snapshotProcess.timedOut = false
    snapshotProcess.command = [backendCommand, "snapshot"]
    snapshotWatchdog.restart()
    snapshotProcess.running = true
  }

  function injectPanel() {
    var target = panelLoader.item
    if (!target) return
    if ("bar" in target) target.bar = root.bar
    if ("settings" in target) target.settings = root.settings
    if ("anchorItem" in target) target.anchorItem = button
    if ("hostWidget" in target) target.hostWidget = root
    if ("backendCommand" in target) target.backendCommand = root.backendCommand
    if ("snapshot" in target) target.snapshot = root.snapshot
  }

  function togglePanel() {
    if (panelLoader.item && panelLoader.item.toggle) panelLoader.item.toggle()
  }

  function open() {
    if (panelLoader.item && panelLoader.item.open) panelLoader.item.open()
  }

  function close() {
    if (panelLoader.item && panelLoader.item.close) panelLoader.item.close()
  }

  function closeForPopoutSwitch() {
    if (panelLoader.item && panelLoader.item.closeForPopoutSwitch)
      panelLoader.item.closeForPopoutSwitch()
  }

  function cycleLayout(direction) {
    if (!selectedKeyboard || selectedKeyboard.layouts.length < 2 || applyProcess.running)
      return
    applyProcess.command = [
      backendCommand,
      "--quiet",
      "cycle",
      "--keyboard", selectedKeyboardId,
      "--direction", direction > 0 ? "next" : "previous"
    ]
    backendBusy = true
    applyProcess.timedOut = false
    applyWatchdog.restart()
    applyProcess.running = true
  }

  Component.onCompleted: refresh()
  onBarChanged: injectPanel()
  onSettingsChanged: injectPanel()

  Timer {
    id: refreshTimer
    interval: 300
    onTriggered: root.refresh()
  }

  Connections {
    target: Hyprland
    function onRawEvent(event) {
      if (!event || !event.name) return
      var name = String(event.name)
      if (name.indexOf("activelayout") !== -1 || name === "configreloaded")
        refreshTimer.restart()
    }
  }

  Timer {
    interval: 10000
    repeat: true
    running: root.keyboards.length > 1 || !root.backendReady
    onTriggered: root.refresh()
  }

  Process {
    id: snapshotProcess
    property bool timedOut: false
    stdout: StdioCollector {
      id: snapshotOutput
      waitForEnd: true
    }
    onExited: function(exitCode) {
      snapshotWatchdog.stop()
      root.backendReady = true
      if (timedOut) {
        root.backendError = "Keyboard Layout Switcher timed out"
        if (root.refreshPending) Qt.callLater(root.refresh)
        return
      }
      try {
        var payload = JSON.parse(String(snapshotOutput.text || "{}"))
        if (exitCode === 0 && payload.ok === true) {
          root.snapshot = payload
          root.backendError = ""
          root.injectPanel()
        } else {
          root.backendError = payload.error
            ? String(payload.error.message || "Backend unavailable") : "Backend unavailable"
        }
      } catch (error) {
        root.backendError = "Backend returned invalid data"
      }
      if (root.refreshPending) Qt.callLater(root.refresh)
    }
  }

  Timer {
    id: snapshotWatchdog
    interval: root.backendTimeoutMs
    onTriggered: {
      if (!snapshotProcess.running) return
      snapshotProcess.timedOut = true
      snapshotProcess.running = false
    }
  }

  Process {
    id: applyProcess
    property bool timedOut: false
    onExited: function() {
      applyWatchdog.stop()
      root.backendBusy = false
      if (timedOut) root.backendError = "Keyboard Layout Switcher timed out"
      refreshTimer.restart()
    }
  }

  Timer {
    id: applyWatchdog
    interval: root.backendTimeoutMs
    onTriggered: {
      if (!applyProcess.running) return
      applyProcess.timedOut = true
      applyProcess.running = false
    }
  }

  Loader {
    id: panelLoader
    active: true
    source: Qt.resolvedUrl("Panel.qml")
    visible: false
    onLoaded: {
      root.injectPanel()
      Qt.callLater(root.injectPanel)
    }
    onStatusChanged: {
      if (status === Loader.Error) {
        var detail = errorString && errorString() ? errorString() : "unknown QML error"
        console.warn("Keyboard Layout Switcher panel failed to load:", detail)
      }
    }
  }

  IpcHandler {
    target: root.moduleName

    function open(): void { root.open() }
    function close(): void { root.close() }
    function show(): void { root.open() }
    function hide(): void { root.close() }
    function toggle(): void { root.togglePanel() }
    function next(): void { root.cycleLayout(1) }
    function previous(): void { root.cycleLayout(-1) }
    function refresh(): void { root.refresh() }
    function status(): string { return JSON.stringify(root.snapshot) }
    function panelStatus(): string {
      return JSON.stringify({
        loaderStatus: panelLoader.status,
        hasItem: panelLoader.item !== null,
        opened: root.opened
      })
    }
  }

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: root.plainSharedText(root.indicatorText)
    fontSize: Style.font.caption
    horizontalMargin: 7
    active: root.opened || root.backendBusy
    dimmed: root.backendReady && (root.backendError !== "" || root.keyboards.length === 0)
    tooltipText: root.plainSharedText(root.indicatorTooltip)
    onPressed: function(buttonCode) {
      if (buttonCode === Qt.RightButton) root.cycleLayout(1)
      else if (buttonCode === Qt.MiddleButton) root.cycleLayout(-1)
      else root.togglePanel()
    }
    onWheelMoved: function(delta) { root.cycleLayout(delta < 0 ? 1 : -1) }
  }
}
