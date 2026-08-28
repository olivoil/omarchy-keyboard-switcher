from __future__ import annotations

import json
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent


class PluginContractTests(unittest.TestCase):
    def test_manifest_declares_service_and_bar_widget(self) -> None:
        manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["id"], "io.github.olivoil.omarchy-keyboard-switcher")
        self.assertEqual(manifest["name"], "Keyboard Layout Switcher")
        self.assertEqual(manifest["version"], "0.0.9")
        self.assertEqual(manifest["schemaVersion"], 1)
        self.assertEqual(set(manifest["kinds"]), {"service", "bar-widget"})
        self.assertEqual(manifest["barWidget"]["defaultSection"], "right")
        for entrypoint in manifest["entryPoints"].values():
            self.assertTrue((ROOT / entrypoint).is_file())

    def test_qml_uses_the_hyprland_keyboard_backend(self) -> None:
        widget = (ROOT / "KeyboardLayoutSwitcher.qml").read_text(encoding="utf-8")
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn('Qt.resolvedUrl("bin/keyboard-layout-switcher")', widget)
        self.assertIn('"--keyboard", selectedKeyboardId', panel)
        self.assertIn('"--layout", String(layout.id || "")', panel)
        self.assertIn('"rule-save"', panel)
        self.assertIn('"set-shortcuts"', panel)
        self.assertIn('\\uf11c', widget)
        self.assertNotIn("NEW LAYOUT", panel)
        self.assertNotIn("Visual positional editor", panel)

    def test_layout_rows_switch_directly_and_keep_edit_separate(self) -> None:
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn("onClicked: root.applyLayout(layoutRow.modelData)", panel)
        self.assertIn("onClicked: root.editLayout(layoutRow.modelData)", panel)
        self.assertNotIn('text: layoutRow.modelData.current === true ? "CURRENT" : "SWITCH"', panel)

    def test_layout_header_opens_the_input_configuration(self) -> None:
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        self.assertEqual(panel.count('text: "ADD"'), 2)
        self.assertIn("onClicked: root.editLayout(null)", panel)
        self.assertNotIn('text: root.selectedKeyboard ? String(root.selectedKeyboard.name || "") : ""', panel)

    def test_empty_rules_explain_the_feature_concisely(self) -> None:
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn("Switch layouts when an app has focus.", panel)
        self.assertIn('visible: root.rules.length === 0', panel)
        self.assertNotIn("No application rules", panel)

    def test_expanded_rule_actions_share_the_details_row(self) -> None:
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn("id: expandedRuleRow", panel)
        self.assertIn("Layout.fillWidth: true", panel)
        self.assertNotIn("id: expandedRuleActions", panel)

    def test_shortcut_behavior_uses_concrete_user_language(self) -> None:
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn('text: "Keep " + root.shortcutBaseName + " positions"', panel)
        self.assertIn("Super+S follows the S key in the typing layout.", panel)
        self.assertIn("While focused, Super+S follows the S key in the app typing layout.", panel)
        self.assertIn('{ value: "normal", label: "Use main shortcut setting" }', panel)
        self.assertIn('{ value: "follow", label: "Follow app typing layout" }', panel)
        self.assertIn('label: plainSharedText("Keep " + shortcutBaseName + " positions")', panel)
        self.assertNotIn('text: "FIXED KEYS"', panel)

    def test_shortcut_preference_uses_lightweight_inline_chrome(self) -> None:
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn("id: shortcutPreference", panel)
        self.assertIn("ToggleSwitch {", panel)
        self.assertIn('color: shortcutClickArea.containsMouse || activeFocus', panel)
        self.assertNotIn('Toggle {\n                width: parent.width\n                label: "Keep "', panel)

    def test_panel_has_no_passive_configuration_chrome(self) -> None:
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn('visible: root.noticeError && root.notice !== ""', panel)
        self.assertNotIn("CONFIGURATION VALID", panel)
        self.assertNotIn('tooltipText: "Configuration"', panel)
        self.assertNotIn('root.view = "details"', panel)
        self.assertNotIn('text: root.busy ? "Applying change..." : "Reading keyboards..."', panel)
        self.assertNotIn('root.notice = String(payload.message || "")', panel)

    def test_panel_uses_compact_native_proportions(self) -> None:
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn("contentWidth: panel.fittedContentWidth(Style.space(420))", panel)
        self.assertIn("padding: Style.space(20)", panel)
        self.assertIn("component SectionLead: Item", panel)

    def test_home_sections_share_one_header_geometry(self) -> None:
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn("component SectionHeading: Item", panel)
        self.assertIn("readonly property int sectionHeaderHeight", panel)
        self.assertEqual(panel.count("\n              SectionHeading {"), 4)

    def test_spacing_groups_lists_more_tightly_than_sections(self) -> None:
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn("readonly property int sectionGap: Style.space(12)", panel)
        self.assertIn("readonly property int sectionContentGap: Style.space(6)", panel)
        self.assertIn("readonly property int supportingTextGap: Style.space(2)", panel)
        self.assertIn("readonly property int interItemGap: Style.space(1)", panel)
        self.assertIn("id: layoutList", panel)
        self.assertIn("id: ruleList", panel)
        self.assertIn("height: root.interItemGap", panel)
        self.assertIn("spacing: root.interItemGap", panel)
        self.assertNotIn("visible: ruleRow.index < root.rules.length - 1", panel)

    def test_layout_badge_is_centered_as_the_hero_trailing_control(self) -> None:
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn("trailingControl: Component", panel)
        self.assertIn('text: root.currentLayout ? String(root.currentLayout.brief || "KB") : ""', panel)
        self.assertIn('detail: ""', panel)

    def test_panel_uses_the_bar_widget_as_its_popout_identity(self) -> None:
        widget = (ROOT / "KeyboardLayoutSwitcher.qml").read_text(encoding="utf-8")
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn("readonly property var barIdentity: hostWidget || root", panel)
        self.assertIn("owner: root.barIdentity", panel)
        self.assertIn("anchorItem: root.anchorItem", panel)
        self.assertIn("centerOnBar: false", panel)
        self.assertIn("readonly property bool popoutSwitchClosing:", widget)
        self.assertIn("function closeForPopoutSwitch()", widget)

    def test_service_reconciles_focus_rules_without_resetting_keyboard_configuration(self) -> None:
        service = (ROOT / "Service.qml").read_text(encoding="utf-8")
        self.assertIn('"focus-current"', service)
        self.assertIn('"focus-update", "--window-class", ""', service)
        self.assertNotIn('"reset"', service)

    def test_backend_is_executable(self) -> None:
        backend = ROOT / "bin" / "keyboard-layout-switcher"
        self.assertTrue(backend.stat().st_mode & 0o111)

    def test_repository_contains_no_obsolete_backend_artifacts(self) -> None:
        blocked = (
            re.compile(r"\b" + "key" + r"d\b", re.IGNORECASE),
            re.compile("oma" + "key" + "d", re.IGNORECASE),
            re.compile("policy" + "kit", re.IGNORECASE),
            re.compile("pk" + "exec", re.IGNORECASE),
            re.compile(r"\bsu" + r"do\b", re.IGNORECASE),
            re.compile("system" + "ctl", re.IGNORECASE),
            re.compile("lib" + "exec", re.IGNORECASE),
            re.compile("allow_" + "active", re.IGNORECASE),
            re.compile("privileg" + r"(?:e|ed)", re.IGNORECASE),
        )
        findings = []
        text_suffixes = {".json", ".md", ".py", ".qml", ".sh", ".html"}
        for path in ROOT.rglob("*"):
            if not path.is_file() or ".git" in path.parts:
                continue
            if path.suffix not in text_suffixes and path.name != "keyboard-layout-switcher":
                continue
            content = path.read_text(encoding="utf-8")
            for pattern in blocked:
                if pattern.search(content):
                    findings.append(f"{path.relative_to(ROOT)}: {pattern.pattern}")
        self.assertEqual(findings, [])

    def test_widget_marks_the_open_panel_as_active(self) -> None:
        widget = (ROOT / "KeyboardLayoutSwitcher.qml").read_text(encoding="utf-8")
        self.assertIn("active: root.opened || root.backendBusy", widget)

    def test_every_collected_backend_process_has_a_watchdog(self) -> None:
        widget = (ROOT / "KeyboardLayoutSwitcher.qml").read_text(encoding="utf-8")
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
        service = (ROOT / "Service.qml").read_text(encoding="utf-8")

        self.assertEqual(widget.count("StdioCollector"), 1)
        self.assertEqual(panel.count("StdioCollector"), 2)
        self.assertNotIn("StdioCollector", service)
        self.assertIn("id: snapshotWatchdog", widget)
        self.assertIn("id: snapshotWatchdog", panel)
        self.assertIn("id: actionWatchdog", panel)
        self.assertIn("id: restoreWatchdog", service)
        self.assertIn("id: focusWatchdog", service)
        self.assertIn("snapshotProcess.running = false", widget)
        self.assertIn("snapshotProcess.running = false", panel)
        self.assertIn("restoreProcess.running = false", service)

    def test_process_derived_text_has_an_explicit_plain_text_boundary(self) -> None:
        widget = (ROOT / "KeyboardLayoutSwitcher.qml").read_text(encoding="utf-8")
        panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")

        self.assertIn("function plainSharedText(value)", widget)
        self.assertIn("function plainSharedText(value)", panel)
        self.assertIn("tooltipText: root.plainSharedText(root.indicatorTooltip)", widget)
        self.assertIn("title: root.plainSharedText", panel)
        self.assertIn("label: plainSharedText", panel)
        self.assertIn('.replace(/</g, "\\u2039")', panel)
        self.assertIn('.replace(/>/g, "\\u203a")', panel)
        self.assertEqual(
            panel.count("textFormat: Text.PlainText"),
            panel.count("Text {")
        )

    def test_mockups_are_preserved_as_the_design_reference(self) -> None:
        self.assertTrue((ROOT / "docs" / "mockups" / "keyboard-policy.html").is_file())


if __name__ == "__main__":
    unittest.main()
