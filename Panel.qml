import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Ui

Panel {
  id: root
  moduleName: "io.github.olivoil.omarchy-keyboard-switcher"
  ipcTarget: "io.github.olivoil.omarchy-keyboard-switcher.panel"

  property var anchorItem: null
  property var hostWidget: null
  readonly property var barIdentity: hostWidget || root
  property string backendCommand: "keyboard-layout-switcher"
  property var snapshot: ({})
  property bool busy: false
  property bool refreshing: false
  readonly property int backendTimeoutMs: 5000
  property string notice: ""
  property bool noticeError: false
  property string pendingAction: ""
  property string view: "home"
  property string expandedRuleId: ""
  property string confirmDeleteId: ""

  property string editingRuleId: ""
  property string ruleApplication: ""
  property string ruleWindowClass: ""
  property string ruleKeyboard: ""
  property string ruleLayout: ""
  property bool ruleRestore: true
  property string ruleShortcuts: "normal"

  readonly property color contentForeground: bar ? bar.foreground : Color.foreground
  readonly property color contentUrgent: bar ? bar.urgent : Color.urgent
  readonly property color contentDim: Qt.darker(contentForeground, 1.5)
  readonly property string contentFontFamily: bar ? bar.fontFamily : Style.font.family
  readonly property int sectionGap: Style.space(12)
  readonly property int sectionContentGap: Style.space(6)
  readonly property int supportingTextGap: Style.space(2)
  readonly property int interItemGap: Style.space(1)
  readonly property int sectionLeadHeight: sectionGap - sectionContentGap
  readonly property int sectionHeaderHeight: Style.space(30)
  readonly property var keyboards: Array.isArray(snapshot.keyboards) ? snapshot.keyboards : []
  readonly property var rules: Array.isArray(snapshot.rules) ? snapshot.rules : []
  readonly property var applications: Array.isArray(snapshot.applications) ? snapshot.applications : []
  readonly property string selectedKeyboardId: String(snapshot.selectedKeyboard || "")
  readonly property var selectedKeyboard: keyboardById(selectedKeyboardId)
  readonly property var selectedLayouts: selectedKeyboard && Array.isArray(selectedKeyboard.layouts)
    ? selectedKeyboard.layouts : []
  readonly property var currentLayout: {
    if (!selectedKeyboard) return null
    for (var i = 0; i < selectedLayouts.length; i++)
      if (String(selectedLayouts[i].id) === String(selectedKeyboard.currentLayoutId))
        return selectedLayouts[i]
    return selectedLayouts.length > 0 ? selectedLayouts[0] : null
  }
  readonly property var shortcutBaseKeyboard: {
    for (var i = 0; i < keyboards.length; i++)
      if (keyboards[i].main === true) return keyboards[i]
    return selectedKeyboard
  }
  readonly property var shortcutBaseLayout: shortcutBaseKeyboard
    && Array.isArray(shortcutBaseKeyboard.layouts) && shortcutBaseKeyboard.layouts.length > 0
      ? shortcutBaseKeyboard.layouts[0] : null
  readonly property string shortcutBaseName: shortcutBaseLayout
    ? String(shortcutBaseLayout.name || "first configured layout") : "first configured layout"
  readonly property var ruleShortcutOptions: [
    { value: "normal", label: "Use main shortcut setting" },
    { value: "follow", label: "Follow app typing layout" },
    { value: "primary", label: plainSharedText("Keep " + shortcutBaseName + " positions") }
  ]
  readonly property var keyboardOptions: {
    var result = []
    for (var i = 0; i < keyboards.length; i++) {
      var keyboard = keyboards[i]
      result.push({
        value: String(keyboard.id || ""),
        label: plainSharedText(keyboard.name || keyboard.id || "Unknown keyboard"),
        description: plainSharedText(String(keyboard.kind || "Keyboard") + " · "
          + String(keyboard.currentName || "Unknown layout"))
      })
    }
    return result
  }
  readonly property var ruleKeyboardOptions: {
    var result = keyboardOptions.slice(0)
    result.push({ value: "all", label: "All connected keyboards", description: "Explicitly target every compatible keyboard" })
    if (ruleKeyboard && ruleKeyboard !== "all" && !keyboardById(ruleKeyboard))
      result.push({ value: ruleKeyboard, label: "Disconnected keyboard", description: plainSharedText(ruleKeyboard) })
    return result
  }
  readonly property var ruleLayoutOptions: {
    var source = keyboardById(ruleKeyboard) || selectedKeyboard
    var layouts = source && Array.isArray(source.layouts) ? source.layouts : []
    var result = []
    for (var i = 0; i < layouts.length; i++)
      result.push({
        value: String(layouts[i].id || ""),
        label: plainSharedText(layouts[i].name || layouts[i].id || "Unknown layout"),
        description: plainSharedText(layouts[i].brief || "KB")
      })
    if (ruleLayout && !optionExists(result, ruleLayout))
      result.push({ value: ruleLayout, label: plainSharedText(ruleLayout), description: "Unavailable on the selected keyboard" })
    return result
  }
  readonly property var applicationOptions: {
    var result = []
    for (var i = 0; i < applications.length; i++)
      result.push({
        value: String(applications[i].windowClass || ""),
        label: plainSharedText(applications[i].name || applications[i].windowClass || "Application"),
        description: plainSharedText(applications[i].windowClass || "")
      })
    if (ruleWindowClass && !optionExists(result, ruleWindowClass))
      result.push({ value: ruleWindowClass, label: plainSharedText(ruleApplication || ruleWindowClass), description: plainSharedText(ruleWindowClass) })
    return result
  }
  readonly property var filteredLayouts: {
    var query = layoutSearch.text.trim().toLowerCase()
    if (!query) return selectedLayouts
    var result = []
    for (var i = 0; i < selectedLayouts.length; i++) {
      var item = selectedLayouts[i]
      if ((String(item.name || "") + " " + String(item.brief || "")).toLowerCase().indexOf(query) >= 0)
        result.push(item)
    }
    return result
  }

  function optionExists(options, value) {
    for (var i = 0; i < options.length; i++)
      if (String(options[i].value) === String(value)) return true
    return false
  }

  function plainSharedText(value) {
    return String(value || "")
      .replace(/[\u0000-\u001f\u007f]/g, " ")
      .replace(/&/g, "\uff06")
      .replace(/</g, "\u2039")
      .replace(/>/g, "\u203a")
  }

  function keyboardById(identifier) {
    for (var i = 0; i < keyboards.length; i++)
      if (String(keyboards[i].id) === String(identifier)) return keyboards[i]
    return null
  }

  function ruleById(identifier) {
    for (var i = 0; i < rules.length; i++)
      if (String(rules[i].id) === String(identifier)) return rules[i]
    return null
  }

  function applicationName(windowClass) {
    for (var i = 0; i < applications.length; i++)
      if (String(applications[i].windowClass) === String(windowClass))
        return String(applications[i].name || windowClass)
    return String(windowClass || "Application")
  }

  function shortcutRuleLabel(mode) {
    if (String(mode) === "follow") return "App layout"
    if (String(mode) === "primary") return shortcutBaseName + " keys"
    return "Main setting"
  }

  component SectionLead: Item {
    width: parent ? parent.width : 0
    height: root.sectionLeadHeight

    PanelSeparator {
      anchors.top: parent.top
      width: parent.width
      foreground: root.contentForeground
    }
  }

  component SectionHeading: Item {
    id: sectionHeading

    property string text: ""
    property Component trailingControl: null

    width: parent ? parent.width : 0
    height: root.sectionHeaderHeight

    PanelSectionHeader {
      anchors.left: parent.left
      anchors.right: sectionTrailing.left
      anchors.rightMargin: sectionHeading.trailingControl ? root.sectionGap : 0
      anchors.verticalCenter: parent.verticalCenter
      text: sectionHeading.text
      foreground: root.contentForeground
      fontFamily: root.contentFontFamily
      elide: Text.ElideRight
    }

    Loader {
      id: sectionTrailing
      anchors.right: parent.right
      anchors.verticalCenter: parent.verticalCenter
      sourceComponent: sectionHeading.trailingControl
    }
  }

  function open() {
    root.controller.show()
    refresh()
    Qt.callLater(function() { panelFocus.forceActiveFocus() })
  }

  function close() {
    root.controller.hide()
    notice = ""
    view = "home"
  }

  function refresh() {
    if (snapshotProcess.running) return
    refreshing = true
    snapshotProcess.timedOut = false
    snapshotProcess.command = [backendCommand, "snapshot"]
    snapshotWatchdog.restart()
    snapshotProcess.running = true
  }

  function parsePayload(text, exitCode) {
    var payload
    try {
      payload = JSON.parse(String(text || "{}"))
    } catch (error) {
      throw new Error("Keyboard Layout Switcher returned invalid data")
    }
    if (exitCode === 0 && payload.ok === true) return payload
    var message = payload.error ? String(payload.error.message || "Action failed") : "Action failed"
    var detail = payload.error ? String(payload.error.detail || "") : ""
    throw new Error(detail ? message + ": " + detail : message)
  }

  function runAction(command, label) {
    if (actionProcess.running) return
    pendingAction = label
    notice = ""
    noticeError = false
    busy = true
    actionProcess.timedOut = false
    actionProcess.command = command
    actionWatchdog.restart()
    actionProcess.running = true
  }

  function chooseKeyboard(identifier) {
    runAction([backendCommand, "select-keyboard", "--keyboard", identifier], "select")
  }

  function applyLayout(layout) {
    if (!selectedKeyboard || !layout || layout.current === true) return
    runAction([
      backendCommand, "switch",
      "--keyboard", selectedKeyboardId,
      "--layout", String(layout.id || "")
    ], "switch")
  }

  function editLayout(layout) {
    var path = String(layout && layout.editPath ? layout.editPath : snapshot.inputConfigPath || "")
    if (!path) {
      notice = "No editable configuration file was found"
      noticeError = true
      return
    }
    Quickshell.execDetached(["omarchy-launch-config-editor", path])
  }

  function setShortcuts(mode) {
    if (String(snapshot.shortcutMode || "follow") === mode) return
    runAction([backendCommand, "set-shortcuts", "--mode", mode], "shortcuts")
  }

  function beginRule(rule) {
    editingRuleId = rule ? String(rule.id || "") : ""
    ruleApplication = rule ? String(rule.application || "") : ""
    ruleWindowClass = rule ? String(rule.windowClass || "")
      : (applications.length > 0 ? String(applications[0].windowClass || "") : "")
    if (!ruleApplication) ruleApplication = applicationName(ruleWindowClass)
    ruleKeyboard = rule ? String(rule.keyboard || selectedKeyboardId) : selectedKeyboardId
    ruleLayout = rule ? String(rule.layout || "")
      : (selectedLayouts.length > 0 ? String(selectedLayouts[0].id || "") : "")
    ruleRestore = rule ? rule.restore !== false : true
    ruleShortcuts = rule ? String(rule.shortcuts || "normal") : "normal"
    notice = ""
    noticeError = false
    view = "rule"
  }

  function saveCurrentRule() {
    if (!ruleWindowClass || !ruleLayout || !ruleKeyboard) return
    runAction([
      backendCommand, "rule-save",
      "--id", editingRuleId,
      "--application", ruleApplication || ruleWindowClass,
      "--window-class", ruleWindowClass,
      "--layout", ruleLayout,
      "--keyboard", ruleKeyboard,
      "--restore", ruleRestore ? "yes" : "no",
      "--shortcuts", ruleShortcuts
    ], "rule-save")
  }

  function removeRule(identifier) {
    runAction([backendCommand, "rule-remove", "--id", identifier], "rule-remove")
  }

  function toggleRule(rule) {
    runAction([
      backendCommand, "rule-toggle",
      "--id", String(rule.id || ""),
      "--enabled", rule.enabled === false ? "yes" : "no"
    ], "rule-toggle")
  }

  function layoutForRule(rule) {
    var keyboard = keyboardById(String(rule.keyboard || "")) || selectedKeyboard
    var layouts = keyboard && Array.isArray(keyboard.layouts) ? keyboard.layouts : []
    for (var i = 0; i < layouts.length; i++)
      if (String(layouts[i].id) === String(rule.layout || "")) return layouts[i]
    return null
  }

  onOpenedChanged: if (opened) refresh()

  Process {
    id: snapshotProcess
    property bool timedOut: false
    stdout: StdioCollector {
      id: snapshotOutput
      waitForEnd: true
    }
    onExited: function(exitCode) {
      snapshotWatchdog.stop()
      root.refreshing = false
      if (timedOut) {
        root.notice = "Keyboard Layout Switcher timed out"
        root.noticeError = true
        return
      }
      try {
        var payload = root.parsePayload(snapshotOutput.text, exitCode)
        root.snapshot = payload
        if (root.hostWidget) {
          root.hostWidget.snapshot = payload
          root.hostWidget.backendError = ""
        }
      } catch (error) {
        root.notice = error.message
        root.noticeError = true
      }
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
    id: actionProcess
    property bool timedOut: false
    stdout: StdioCollector {
      id: actionOutput
      waitForEnd: true
    }
    onExited: function(exitCode) {
      actionWatchdog.stop()
      root.busy = false
      if (timedOut) {
        root.notice = "Keyboard Layout Switcher timed out"
        root.noticeError = true
        root.pendingAction = ""
        return
      }
      try {
        var payload = root.parsePayload(actionOutput.text, exitCode)
        root.notice = ""
        root.noticeError = false
        if (root.pendingAction === "rule-save" || root.pendingAction === "rule-remove")
          root.view = "home"
        root.confirmDeleteId = ""
        root.refresh()
      } catch (error) {
        root.notice = error.message
        root.noticeError = true
      }
      root.pendingAction = ""
    }
  }

  Timer {
    id: actionWatchdog
    interval: root.backendTimeoutMs
    onTriggered: {
      if (!actionProcess.running) return
      actionProcess.timedOut = true
      actionProcess.running = false
    }
  }

  KeyboardPanel {
    id: panel
    anchorItem: root.anchorItem
    owner: root.barIdentity
    bar: root.bar
    open: root.opened
    centerOnBar: false
    padding: Style.space(20)
    focusTarget: panelFocus
    contentWidth: panel.fittedContentWidth(Style.space(420))
    contentHeight: panel.fittedContentHeight(contentColumn.implicitHeight, Style.space(720))

    FocusScope {
      id: panelFocus
      anchors.fill: parent
      focus: true
      Keys.onEscapePressed: {
        if (root.view !== "home") root.view = "home"
        else root.close()
      }

      Flickable {
        id: panelScroll
        anchors.fill: parent
        contentWidth: width
        contentHeight: contentColumn.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        interactive: contentHeight > height

        Column {
          id: contentColumn
          width: panelScroll.width
          spacing: Style.space(16)

          RowLayout {
            visible: root.view !== "home"
            width: parent.width

            Button {
              iconText: "\uf060"
              text: "BACK"
              fontSize: Style.font.caption
              horizontalPadding: Style.space(8)
              verticalPadding: Style.space(5)
              onClicked: {
                root.view = "home"
                root.notice = ""
              }
            }
            Item { Layout.fillWidth: true }
          }

          PanelHero {
            width: parent.width
            title: root.plainSharedText(root.view === "rule"
              ? (root.editingRuleId ? "Edit app rule" : "New app rule")
              : root.currentLayout ? String(root.currentLayout.name || "Unknown layout") : "No keyboard")
            meta: root.plainSharedText(root.view === "rule" ? "Focused windows only"
              : root.selectedKeyboard ? String(root.selectedKeyboard.name || root.selectedKeyboard.id) : "Connect a keyboard")
            detail: ""
            foreground: root.contentForeground
            fontFamily: root.contentFontFamily
            iconComponent: Component {
              Text {
                textFormat: Text.PlainText
                text: "\uf11c"
                color: root.contentForeground
                font.family: root.contentFontFamily
                font.pixelSize: Style.font.display
              }
            }
            trailingControl: Component {
              BorderSurface {
                visible: root.view === "home" && root.currentLayout
                implicitWidth: badgeText.implicitWidth + Style.space(10)
                implicitHeight: badgeText.implicitHeight + Style.space(4)
                color: "transparent"
                borderSpec: Border.controlSpec("normal", root.contentForeground, Color.accent)
                radius: Style.cornerRadius

                Text {
                  id: badgeText
                  textFormat: Text.PlainText
                  anchors.centerIn: parent
                  text: root.currentLayout ? String(root.currentLayout.brief || "KB") : ""
                  color: root.contentDim
                  font.family: root.contentFontFamily
                  font.pixelSize: Style.font.body
                  font.bold: true
                }
              }
            }
          }

          Rectangle {
            visible: root.view === "home" && String(root.snapshot.activeRuleId || "") !== ""
            width: parent.width
            height: visible ? Style.space(30) : 0
            color: Style.selectedFillFor(root.contentForeground, Color.accent)

            Text {
              textFormat: Text.PlainText
              anchors.fill: parent
              anchors.leftMargin: Style.space(10)
              verticalAlignment: Text.AlignVCenter
              text: root.snapshot.rulePaused === true
                ? "APPLICATION RULE PAUSED UNTIL FOCUS CHANGES"
                : "APPLICATION RULE ACTIVE WHILE FOCUSED"
              color: Color.accent
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.caption
              font.bold: true
            }
          }

          Column {
            visible: root.view === "home"
            width: parent.width
            spacing: root.sectionGap

            Column {
              visible: root.keyboards.length > 1
              width: parent.width
              spacing: root.sectionContentGap

              SectionHeading {
                text: "KEYBOARD TO CHANGE"
              }

              SearchableDropdown {
                width: parent.width
                showLabel: false
                value: root.selectedKeyboardId
                options: root.keyboardOptions
                placeholderText: "Choose a keyboard..."
                emptyText: "No keyboards"
                foreground: root.contentForeground
                onChanged: function(value) { root.chooseKeyboard(value) }
              }
            }

            Text {
              textFormat: Text.PlainText
              visible: root.keyboards.length === 0
              width: parent.width
              text: "Keyboard Layout Switcher could not find a physical keyboard."
              color: root.contentDim
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.body
              wrapMode: Text.WordWrap
            }

            Column {
              visible: root.selectedKeyboard
              width: parent.width
              spacing: root.sectionContentGap

              SectionLead {}

              SectionHeading {
                text: "LAYOUTS"
                trailingControl: Component {
                  Button {
                    iconText: "\uf067"
                    text: "ADD"
                    enabled: !root.busy && String(root.snapshot.inputConfigPath || "") !== ""
                    fontSize: Style.font.caption
                    horizontalPadding: Style.space(7)
                    verticalPadding: Style.space(4)
                    onClicked: root.editLayout(null)
                  }
                }
              }

              TextField {
                id: layoutSearch
                visible: root.selectedLayouts.length > 6
                width: parent.width
                placeholderText: "Find a layout"
                foreground: root.contentForeground
              }

              Column {
                id: layoutList
                width: parent.width
                spacing: 0

                Repeater {
                  model: root.filteredLayouts

                  delegate: Column {
                    id: layoutRow
                    required property var modelData
                    required property int index
                    width: layoutList.width
                    spacing: 0

                    Rectangle {
                      id: layoutSurface
                      width: parent.width
                      height: Style.space(58)
                      radius: Style.cornerRadius
                      color: layoutRow.modelData.current === true
                        ? Style.selectedFillFor(root.contentForeground, Color.accent)
                        : layoutClickArea.containsMouse
                          ? Style.hoverFillFor(root.contentForeground, Color.accent)
                        : "transparent"

                      readonly property bool canSwitch: !root.busy
                        && layoutRow.modelData.current !== true

                      Behavior on color { ColorAnimation { duration: 120 } }

                      MouseArea {
                        id: layoutClickArea
                        anchors.fill: parent
                        enabled: layoutSurface.canSwitch
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: root.applyLayout(layoutRow.modelData)
                      }

                      RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: Style.space(11)
                        anchors.rightMargin: Style.space(7)
                        spacing: Style.space(8)

                        Text {
                          textFormat: Text.PlainText
                          text: String(layoutRow.modelData.brief || "KB")
                          color: layoutRow.modelData.current === true ? Color.accent : root.contentDim
                          font.family: root.contentFontFamily
                          font.pixelSize: Style.font.caption
                          font.bold: true
                          Layout.preferredWidth: Style.space(30)
                        }

                        Column {
                          Layout.fillWidth: true
                          spacing: root.supportingTextGap
                          Text {
                            textFormat: Text.PlainText
                            width: parent.width
                            text: String(layoutRow.modelData.name || "Unknown layout")
                            color: root.contentForeground
                            font.family: root.contentFontFamily
                            font.pixelSize: Style.font.body
                            font.bold: layoutRow.modelData.current === true
                            elide: Text.ElideRight
                          }
                          Text {
                            textFormat: Text.PlainText
                            width: parent.width
                            text: layoutRow.modelData.editKind === "mapping"
                              ? "Custom XKB symbols" : "Configured in Hyprland"
                            color: root.contentDim
                            font.family: root.contentFontFamily
                            font.pixelSize: Style.font.caption
                            elide: Text.ElideRight
                          }
                        }

                        Button {
                          iconText: "\uf044"
                          tooltipText: layoutRow.modelData.editKind === "mapping"
                            ? "Edit layout mapping" : "Edit keyboard configuration"
                          enabled: !root.busy
                          Layout.preferredWidth: Style.space(34)
                          Layout.minimumWidth: Style.space(34)
                          Layout.maximumWidth: Style.space(34)
                          Layout.alignment: Qt.AlignVCenter
                          horizontalPadding: Style.space(7)
                          verticalPadding: Style.space(5)
                          onClicked: root.editLayout(layoutRow.modelData)
                        }
                      }
                    }
                    PanelSeparator {
                      visible: layoutRow.index < root.filteredLayouts.length - 1
                      width: parent.width
                      height: root.interItemGap
                      foreground: root.contentForeground
                      strength: 0.07
                    }
                  }
                }
              }
            }

            Column {
              width: parent.width
              spacing: root.sectionContentGap

              SectionLead {}

              SectionHeading {
                text: "APPLICATION RULES"
                trailingControl: Component {
                  Button {
                    iconText: "\uf067"
                    text: "ADD"
                    enabled: !root.busy && root.keyboards.length > 0
                    fontSize: Style.font.caption
                    horizontalPadding: Style.space(7)
                    verticalPadding: Style.space(4)
                    onClicked: root.beginRule(null)
                  }
                }
              }

              Text {
                textFormat: Text.PlainText
                visible: root.rules.length === 0
                width: parent.width
                text: "Switch layouts when an app has focus."
                color: root.contentDim
                font.family: root.contentFontFamily
                font.pixelSize: Style.font.caption
                wrapMode: Text.WordWrap
              }

              Column {
                id: ruleList
                width: parent.width
                spacing: root.interItemGap

                Repeater {
                  model: root.rules

                  delegate: Column {
                    id: ruleRow
                    required property var modelData
                    required property int index
                    width: ruleList.width
                    spacing: 0

                    Rectangle {
                      width: parent.width
                      height: Style.space(56)
                      color: "transparent"

                      RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: Style.space(9)
                        anchors.rightMargin: Style.space(7)
                        spacing: Style.space(8)

                        Text {
                          textFormat: Text.PlainText
                          text: "\uf2d0"
                          color: root.contentDim
                          font.family: root.contentFontFamily
                          font.pixelSize: Style.font.body
                          Layout.preferredWidth: Style.space(30)
                        }
                        Column {
                          Layout.fillWidth: true
                          spacing: root.supportingTextGap
                          Text {
                            textFormat: Text.PlainText
                            width: parent.width
                            text: String(ruleRow.modelData.application || ruleRow.modelData.windowClass || "Application")
                            color: root.contentForeground
                            font.family: root.contentFontFamily
                            font.pixelSize: Style.font.body
                            font.bold: true
                            elide: Text.ElideRight
                          }
                          Text {
                            textFormat: Text.PlainText
                            width: parent.width
                            property var matchedLayout: root.layoutForRule(ruleRow.modelData)
                            text: String(matchedLayout ? matchedLayout.name : ruleRow.modelData.layout)
                              + " on " + (ruleRow.modelData.keyboard === "all" ? "all keyboards"
                                : (root.keyboardById(ruleRow.modelData.keyboard)
                                  ? root.keyboardById(ruleRow.modelData.keyboard).name : "disconnected keyboard"))
                            color: root.contentDim
                            font.family: root.contentFontFamily
                            font.pixelSize: Style.font.caption
                            elide: Text.ElideRight
                          }
                        }
                        Button {
                          text: ruleRow.modelData.enabled === false ? "OFF" : "ON"
                          selected: ruleRow.modelData.enabled !== false
                          enabled: !root.busy
                          fontSize: Style.font.caption
                          horizontalPadding: Style.space(7)
                          verticalPadding: Style.space(5)
                          onClicked: root.toggleRule(ruleRow.modelData)
                        }
                        Button {
                          iconText: root.expandedRuleId === String(ruleRow.modelData.id) ? "\uf077" : "\uf078"
                          tooltipText: "Rule details"
                          horizontalPadding: Style.space(7)
                          verticalPadding: Style.space(5)
                          onClicked: root.expandedRuleId = root.expandedRuleId === String(ruleRow.modelData.id)
                            ? "" : String(ruleRow.modelData.id)
                        }
                      }
                    }

                    Column {
                      visible: root.expandedRuleId === String(ruleRow.modelData.id)
                      width: parent.width
                      leftPadding: Style.space(45)
                      rightPadding: Style.space(5)
                      bottomPadding: root.sectionContentGap

                      RowLayout {
                        id: expandedRuleRow
                        width: parent.width - Style.space(50)
                        spacing: Style.space(2)

                        Text {
                          textFormat: Text.PlainText
                          Layout.fillWidth: true
                          text: "Window class: " + String(ruleRow.modelData.windowClass || "")
                            + "\nRestore on leave: " + (ruleRow.modelData.restore === false ? "No" : "Yes")
                            + "\nShortcuts: " + root.shortcutRuleLabel(ruleRow.modelData.shortcuts)
                          color: root.contentDim
                          font.family: root.contentFontFamily
                          font.pixelSize: Style.font.caption
                          wrapMode: Text.WrapAnywhere
                        }

                        Button {
                          visible: root.confirmDeleteId !== String(ruleRow.modelData.id)
                          text: "EDIT"
                          enabled: !root.busy
                          fontSize: Style.font.caption
                          horizontalPadding: Style.space(8)
                          verticalPadding: Style.space(5)
                          Layout.alignment: Qt.AlignVCenter
                          onClicked: root.beginRule(ruleRow.modelData)
                        }
                        Button {
                          visible: root.confirmDeleteId !== String(ruleRow.modelData.id)
                          text: "DELETE"
                          enabled: !root.busy
                          fontSize: Style.font.caption
                          horizontalPadding: Style.space(8)
                          verticalPadding: Style.space(5)
                          Layout.alignment: Qt.AlignVCenter
                          onClicked: root.confirmDeleteId = String(ruleRow.modelData.id)
                        }
                        Button {
                          visible: root.confirmDeleteId === String(ruleRow.modelData.id)
                          text: "CANCEL"
                          fontSize: Style.font.caption
                          horizontalPadding: Style.space(8)
                          verticalPadding: Style.space(5)
                          Layout.alignment: Qt.AlignVCenter
                          onClicked: root.confirmDeleteId = ""
                        }
                        Button {
                          visible: root.confirmDeleteId === String(ruleRow.modelData.id)
                          text: "CONFIRM DELETE"
                          enabled: !root.busy
                          fontSize: Style.font.caption
                          horizontalPadding: Style.space(8)
                          verticalPadding: Style.space(5)
                          Layout.alignment: Qt.AlignVCenter
                          onClicked: root.removeRule(String(ruleRow.modelData.id))
                        }
                      }
                    }

                  }
                }
              }
            }

            Column {
              width: parent.width
              spacing: root.sectionContentGap

              SectionLead {}
              SectionHeading {
                text: "SUPER SHORTCUTS"
              }

              Rectangle {
                id: shortcutPreference
                width: parent.width
                height: Math.max(shortcutText.implicitHeight, shortcutSwitch.implicitHeight) + Style.space(6)
                color: shortcutClickArea.containsMouse || activeFocus
                  ? Style.hoverFillFor(root.contentForeground, Color.accent)
                  : "transparent"
                radius: Style.cornerRadius
                activeFocusOnTab: true
                enabled: !root.busy

                function toggleShortcutMode() {
                  root.setShortcuts(root.snapshot.shortcutMode === "primary" ? "follow" : "primary")
                }

                Keys.onReturnPressed: toggleShortcutMode()
                Keys.onEnterPressed: toggleShortcutMode()
                Keys.onSpacePressed: toggleShortcutMode()

                RowLayout {
                  anchors.fill: parent
                  anchors.leftMargin: Style.space(5)
                  anchors.rightMargin: Style.space(5)
                  spacing: Style.space(14)

                  Column {
                    id: shortcutText
                    Layout.fillWidth: true
                    spacing: root.supportingTextGap

                    Text {
                      textFormat: Text.PlainText
                      width: parent.width
                      text: "Keep " + root.shortcutBaseName + " positions"
                      color: root.contentForeground
                      font.family: root.contentFontFamily
                      font.pixelSize: Style.font.body
                      font.bold: true
                      wrapMode: Text.WordWrap
                    }
                    Text {
                      textFormat: Text.PlainText
                      width: parent.width
                      text: root.snapshot.shortcutMode === "primary"
                        ? "Super+S stays where S is in " + root.shortcutBaseName + "."
                        : "Super+S follows the S key in the typing layout."
                      color: root.contentDim
                      font.family: root.contentFontFamily
                      font.pixelSize: Style.font.caption
                      wrapMode: Text.WordWrap
                    }
                  }

                  ToggleSwitch {
                    id: shortcutSwitch
                    checked: root.snapshot.shortcutMode === "primary"
                    interactive: false
                    foreground: root.contentForeground
                    Layout.alignment: Qt.AlignVCenter
                  }
                }

                MouseArea {
                  id: shortcutClickArea
                  anchors.fill: parent
                  enabled: shortcutPreference.enabled
                  hoverEnabled: true
                  cursorShape: Qt.PointingHandCursor
                  onClicked: {
                    shortcutPreference.forceActiveFocus()
                    shortcutPreference.toggleShortcutMode()
                  }
                }
              }
            }
          }

          Column {
            visible: root.view === "rule"
            width: parent.width
            spacing: root.sectionGap

            Text {
              textFormat: Text.PlainText
              width: parent.width
              text: "Choose a running application and what should happen only while one of its windows has focus."
              color: root.contentDim
              font.family: root.contentFontFamily
              font.pixelSize: Style.font.caption
              wrapMode: Text.WordWrap
            }

            Column {
              width: parent.width
              spacing: root.sectionContentGap

              PanelSectionHeader { text: "APPLICATION"; foreground: root.contentForeground; fontFamily: root.contentFontFamily }
              SearchableDropdown {
                width: parent.width
                showLabel: false
                value: root.ruleWindowClass
                options: root.applicationOptions
                placeholderText: "Choose a running application..."
                emptyText: "No running applications"
                foreground: root.contentForeground
                onChanged: function(value) {
                  root.ruleWindowClass = value
                  root.ruleApplication = root.applicationName(value)
                }
              }
              Text {
                textFormat: Text.PlainText
                width: parent.width
                text: root.ruleWindowClass ? "Window class: " + root.ruleWindowClass : "Focus an application, then reopen this form."
                color: root.contentDim
                font.family: root.contentFontFamily
                font.pixelSize: Style.font.caption
                wrapMode: Text.WrapAnywhere
              }
            }

            Column {
              width: parent.width
              spacing: root.sectionContentGap

              PanelSectionHeader { text: "WHILE FOCUSED"; foreground: root.contentForeground; fontFamily: root.contentFontFamily }
              SearchableDropdown {
                width: parent.width
                showLabel: false
                value: root.ruleLayout
                options: root.ruleLayoutOptions
                placeholderText: "Choose a layout..."
                emptyText: "No layouts for this keyboard"
                foreground: root.contentForeground
                onChanged: function(value) { root.ruleLayout = value }
              }
            }

            Column {
              width: parent.width
              spacing: root.sectionContentGap

              PanelSectionHeader { text: "KEYBOARDS"; foreground: root.contentForeground; fontFamily: root.contentFontFamily }
              SearchableDropdown {
                width: parent.width
                showLabel: false
                value: root.ruleKeyboard
                options: root.ruleKeyboardOptions
                placeholderText: "Choose a keyboard..."
                emptyText: "No keyboards"
                foreground: root.contentForeground
                onChanged: function(value) {
                  root.ruleKeyboard = value
                  var options = root.ruleLayoutOptions
                  if (options.length > 0 && !root.optionExists(options, root.ruleLayout))
                    root.ruleLayout = String(options[0].value || "")
                }
              }
            }

            Column {
              width: parent.width
              spacing: root.sectionContentGap

              PanelSectionHeader { text: "WHEN FOCUS LEAVES"; foreground: root.contentForeground; fontFamily: root.contentFontFamily }
              Row {
                spacing: Style.space(2)
                Button {
                  text: "RESTORE PREVIOUS"
                  selected: root.ruleRestore
                  fontSize: Style.font.caption
                  horizontalPadding: Style.space(8)
                  verticalPadding: Style.space(5)
                  onClicked: root.ruleRestore = true
                }
                Button {
                  text: "KEEP APP LAYOUT"
                  selected: !root.ruleRestore
                  fontSize: Style.font.caption
                  horizontalPadding: Style.space(8)
                  verticalPadding: Style.space(5)
                  onClicked: root.ruleRestore = false
                }
              }
            }

            Column {
              width: parent.width
              spacing: root.sectionContentGap

              PanelSectionHeader { text: "SUPER SHORTCUTS"; foreground: root.contentForeground; fontFamily: root.contentFontFamily }
              Dropdown {
                width: parent.width
                showLabel: false
                value: root.ruleShortcuts
                options: root.ruleShortcutOptions
                foreground: root.contentForeground
                onChanged: function(value) { root.ruleShortcuts = value }
              }
              Text {
                textFormat: Text.PlainText
                width: parent.width
                text: root.ruleShortcuts === "follow"
                  ? "While focused, Super+S follows the S key in the app typing layout."
                  : root.ruleShortcuts === "primary"
                    ? "While focused, Super+S stays where S is in " + root.shortcutBaseName + "."
                    : "While focused, use the Super shortcut setting from the main panel."
                color: root.contentDim
                font.family: root.contentFontFamily
                font.pixelSize: Style.font.caption
                wrapMode: Text.WordWrap
              }
            }

            RowLayout {
              width: parent.width
              Item { Layout.fillWidth: true }
              Button {
                text: "CANCEL"
                fontSize: Style.font.caption
                horizontalPadding: Style.space(9)
                verticalPadding: Style.space(6)
                onClicked: root.view = "home"
              }
              Button {
                text: root.busy && root.pendingAction === "rule-save" ? "SAVING..." : "SAVE RULE"
                selected: true
                enabled: !root.busy && root.ruleWindowClass !== ""
                  && root.ruleLayout !== "" && root.ruleKeyboard !== ""
                fontSize: Style.font.caption
                horizontalPadding: Style.space(9)
                verticalPadding: Style.space(6)
                onClicked: root.saveCurrentRule()
              }
            }
          }

          Text {
            textFormat: Text.PlainText
            visible: root.noticeError && root.notice !== ""
            width: parent.width
            text: root.notice
            color: root.contentUrgent
            font.family: root.contentFontFamily
            font.pixelSize: Style.font.body
            font.bold: true
            wrapMode: Text.WordWrap
          }
        }
      }
    }
  }
}
