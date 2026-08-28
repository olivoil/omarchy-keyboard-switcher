import QtQuick
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io

// Restore remembered runtime choices after config reloads and reconcile
// application rules whenever the focused window changes.
Item {
  id: root

  property var shell: null
  property var manifest: null
  property string lastResult: ""
  property bool focusPending: false
  readonly property int backendTimeoutMs: 5000

  readonly property string backendCommand: {
    var source = manifest && manifest.__sourceDir ? String(manifest.__sourceDir) : ""
    return source ? source.replace(/\/$/, "") + "/bin/keyboard-layout-switcher" : "keyboard-layout-switcher"
  }

  function restore() {
    if (restoreProcess.running) return
    restoreProcess.timedOut = false
    restoreProcess.command = [backendCommand, "--quiet", "restore"]
    restoreWatchdog.restart()
    restoreProcess.running = true
  }

  function reconcileFocus() {
    if (focusProcess.running) {
      focusPending = true
      return
    }
    focusPending = false
    focusProcess.timedOut = false
    focusProcess.command = [backendCommand, "--quiet", "focus-current"]
    focusWatchdog.restart()
    focusProcess.running = true
  }

  Component.onCompleted: initialRestore.restart()
  Component.onDestruction: Quickshell.execDetached([
    backendCommand, "--quiet", "focus-update", "--window-class", ""
  ])

  Timer {
    id: initialRestore
    interval: 900
    onTriggered: root.restore()
  }

  Timer {
    id: focusDebounce
    interval: 120
    onTriggered: root.reconcileFocus()
  }

  Connections {
    target: Hyprland
    function onRawEvent(event) {
      if (!event || !event.name) return
      var name = String(event.name)
      if (name === "configreloaded") {
        initialRestore.restart()
      } else if (name === "activewindow" || name === "activewindowv2") {
        focusDebounce.restart()
      }
    }
  }

  Process {
    id: restoreProcess
    property bool timedOut: false
    onExited: function(exitCode) {
      restoreWatchdog.stop()
      root.lastResult = timedOut ? "restore timed out" : (exitCode === 0 ? "restore complete" : "restore failed")
      root.reconcileFocus()
    }
  }

  Timer {
    id: restoreWatchdog
    interval: root.backendTimeoutMs
    onTriggered: {
      if (!restoreProcess.running) return
      restoreProcess.timedOut = true
      restoreProcess.running = false
    }
  }

  Process {
    id: focusProcess
    property bool timedOut: false
    onExited: function(exitCode) {
      focusWatchdog.stop()
      root.lastResult = timedOut ? "focus update timed out" : (exitCode === 0 ? "focus update complete" : "focus update failed")
      if (root.focusPending) Qt.callLater(root.reconcileFocus)
    }
  }


  Timer {
    id: focusWatchdog
    interval: root.backendTimeoutMs
    onTriggered: {
      if (!focusProcess.running) return
      focusProcess.timedOut = true
      focusProcess.running = false
    }
  }

  IpcHandler {
    target: "io.github.olivoil.omarchy-keyboard-switcher.service"

    function restore(): void { root.restore() }
    function refresh(): void { root.reconcileFocus() }
    function status(): string { return root.lastResult }
  }
}
