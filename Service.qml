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

  readonly property string backendCommand: {
    var source = manifest && manifest.__sourceDir ? String(manifest.__sourceDir) : ""
    return source ? source.replace(/\/$/, "") + "/bin/keyboard-layout-switcher" : "keyboard-layout-switcher"
  }

  function restore() {
    if (restoreProcess.running) return
    restoreProcess.command = [backendCommand, "restore"]
    restoreProcess.running = true
  }

  function reconcileFocus() {
    if (focusProcess.running) {
      focusPending = true
      return
    }
    focusPending = false
    focusProcess.command = [backendCommand, "focus-current"]
    focusProcess.running = true
  }

  Component.onCompleted: initialRestore.restart()
  Component.onDestruction: Quickshell.execDetached([
    backendCommand, "focus-update", "--window-class", ""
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
    stdout: StdioCollector {
      id: restoreOutput
      waitForEnd: true
    }
    onExited: {
      root.lastResult = String(restoreOutput.text || "")
      root.reconcileFocus()
    }
  }

  Process {
    id: focusProcess
    stdout: StdioCollector {
      id: focusOutput
      waitForEnd: true
    }
    onExited: {
      root.lastResult = String(focusOutput.text || "")
      if (root.focusPending) Qt.callLater(root.reconcileFocus)
    }
  }

  IpcHandler {
    target: "io.github.olivoil.omarchy-keyboard-switcher.service"

    function restore(): void { root.restore() }
    function refresh(): void { root.reconcileFocus() }
    function status(): string { return root.lastResult }
  }
}
