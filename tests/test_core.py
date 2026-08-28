from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from keyboard_layout_switcher import core


def keyboard(
    name: str = "at-translated-set-2-keyboard",
    active_keymap: str = "QWERTY (US)",
    active_layout_index: int = 0,
    layout: str = "us,colemak_dh",
    variant: str = ",",
    main: bool = True,
) -> dict:
    return {
        "name": name,
        "active_keymap": active_keymap,
        "active_layout_index": active_layout_index,
        "layout": layout,
        "variant": variant,
        "main": main,
    }


class FakeHyprRunner:
    def __init__(self, keyboards=None, keyd_active: bool = False, fail_verify: bool = False):
        self.keyboards = keyboards or [keyboard()]
        self.keyd_active = keyd_active
        self.fail_verify = fail_verify
        self.shortcut_follow = True
        self.window_class = ""
        self.commands: list[list[str]] = []

    def __call__(self, command):
        command = list(command)
        self.commands.append(command)
        if command[:3] == ["systemctl", "is-active", "keyd.service"]:
            return core.CommandResult(
                0 if self.keyd_active else 3,
                "active\n" if self.keyd_active else "inactive\n",
                "",
            )
        if command[:3] == ["hyprctl", "-j", "devices"]:
            return core.CommandResult(0, json.dumps({"keyboards": self.keyboards}), "")
        if command[:4] == ["hyprctl", "-j", "getoption", "input:resolve_binds_by_sym"]:
            return core.CommandResult(0, json.dumps({"int": int(self.shortcut_follow)}), "")
        if command[:3] == ["hyprctl", "-j", "activewindow"]:
            return core.CommandResult(0, json.dumps({"class": self.window_class}), "")
        if command[:3] == ["hyprctl", "-j", "clients"]:
            return core.CommandResult(
                0,
                json.dumps([{"class": "com.nvidia.geforcenow"}, {"class": "t3code"}]),
                "",
            )
        if command[:2] == ["hyprctl", "eval"]:
            self.shortcut_follow = "resolve_binds_by_sym = true" in command[2]
            return core.CommandResult(0, "ok\n", "")
        if command[:3] == ["hyprctl", "keyword", "input:resolve_binds_by_sym"]:
            return core.CommandResult(0, "keyword can't work with non-legacy parsers. Use eval.\n", "")
        if command[:2] == ["hyprctl", "switchxkblayout"]:
            match = next(item for item in self.keyboards if item["name"] == command[2])
            index = int(command[3])
            if not self.fail_verify:
                match["active_layout_index"] = index
                layouts = match["layout"].split(",")
                match["active_keymap"] = "Colemak-DH" if layouts[index] == "colemak_dh" else "QWERTY (US)"
            return core.CommandResult(0, "ok\n", "")
        return core.CommandResult(1, "", f"unexpected command: {command}")


class KeyboardLayoutSwitcherCoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.policy = self.root / "policy.json"
        self.xkb = self.root / "xkb" / "symbols"
        self.input_config = self.root / "hypr" / "input.lua"
        self.input_config.parent.mkdir(parents=True)
        self.input_config.write_text("-- input\n", encoding="utf-8")
        self.environment = patch.dict(
            os.environ,
            {
                "KEYBOARD_LAYOUT_SWITCHER_POLICY": str(self.policy),
                "KEYBOARD_LAYOUT_SWITCHER_XKB_DIR": str(self.xkb),
                "KEYBOARD_LAYOUT_SWITCHER_INPUT_CONFIG": str(self.input_config),
            },
        )
        self.environment.start()

    def tearDown(self) -> None:
        self.environment.stop()
        self.temporary.cleanup()

    def two_keyboards(self) -> list[dict]:
        return [
            keyboard(),
            keyboard(
                "zsa-technology-labs-voyager-keyboard",
                layout="us",
                variant="",
                main=False,
            ),
        ]

    def test_first_run_migrates_the_legacy_omakeyd_policy(self) -> None:
        legacy = self.root / "omakeyd" / "policy.json"
        legacy.parent.mkdir(parents=True)
        legacy.write_text(
            json.dumps(
                {
                    "version": core.POLICY_VERSION,
                    "selectedKeyboard": "at-translated-set-2-keyboard",
                    "lastLayouts": {"at-translated-set-2-keyboard": "colemak_dh"},
                    "shortcutMode": "primary",
                    "rules": [{"id": "obsidian"}],
                    "focus": {},
                }
            ),
            encoding="utf-8",
        )

        with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root)}, clear=True):
            migrated = core.load_policy()
            target = core.policy_path()

        self.assertEqual(migrated["shortcutMode"], "primary")
        self.assertEqual(migrated["rules"], [{"id": "obsidian"}])
        self.assertTrue(target.is_file())
        self.assertTrue(legacy.is_file())

    def test_snapshot_uses_each_devices_configured_layouts(self) -> None:
        runner = FakeHyprRunner(
            self.two_keyboards()
            + [keyboard("power-button"), keyboard("hl-virtual-keyboard-fcitx5")]
        )

        payload = core.snapshot(runner=runner, path=self.policy)

        self.assertEqual([item["name"] for item in payload["keyboards"]], ["Built-in keyboard", "Voyager"])
        self.assertEqual(
            [item["id"] for item in payload["keyboards"][0]["layouts"]],
            ["us", "colemak_dh"],
        )
        self.assertEqual(
            [item["id"] for item in payload["keyboards"][1]["layouts"]],
            ["us"],
        )
        self.assertEqual(payload["selectedKeyboard"], "at-translated-set-2-keyboard")
        self.assertEqual(
            payload["applications"],
            [
                {"name": "GeForce NOW", "windowClass": "com.nvidia.geforcenow"},
                {"name": "T3 Code", "windowClass": "t3code"},
            ],
        )

    def test_pointer_macro_interface_is_not_a_typing_keyboard(self) -> None:
        sys_input = self.root / "sys" / "class" / "input"
        event = sys_input / "event12"
        event.mkdir(parents=True)
        (event / "dev").write_text("13:76\n", encoding="utf-8")
        (event / "device").mkdir()
        (event / "device" / "name").write_text("Logitech PRO X\n", encoding="utf-8")

        udev_data = self.root / "run" / "udev" / "data"
        udev_data.mkdir(parents=True)
        (udev_data / "c13:76").write_text(
            "S:input/by-id/usb-Logitech_USB_Receiver-if02-event-mouse\n"
            "E:ID_INPUT_MOUSE=1\n"
            "E:ID_INPUT_KEYBOARD=1\n",
            encoding="utf-8",
        )

        keyboard_event = sys_input / "event13"
        keyboard_event.mkdir()
        (keyboard_event / "dev").write_text("13:77\n", encoding="utf-8")
        (keyboard_event / "device").mkdir()
        (keyboard_event / "device" / "name").write_text("Keyboard with pointer\n", encoding="utf-8")
        (udev_data / "c13:77").write_text(
            "S:input/by-id/usb-Keyboard-event-mouse\n"
            "S:input/by-id/usb-Keyboard-event-kbd\n"
            "E:ID_INPUT_MOUSE=1\n"
            "E:ID_INPUT_KEYBOARD=1\n",
            encoding="utf-8",
        )

        self.assertEqual(
            core.pointer_macro_keyboard_names(sys_input, udev_data),
            {"logitech-pro-x"},
        )

    def test_discovery_filters_pointer_macro_interfaces(self) -> None:
        runner = FakeHyprRunner(
            [keyboard(), keyboard("logitech-pro-x", main=False)]
        )

        with patch.object(
            core,
            "pointer_macro_keyboard_names",
            return_value={"logitech-pro-x"},
        ):
            discovered = core.discover_keyboards(runner)

        self.assertEqual(
            [item["id"] for item in discovered],
            ["at-translated-set-2-keyboard"],
        )

    def test_custom_layout_edits_its_user_file_and_stock_layout_edits_input_config(self) -> None:
        self.xkb.mkdir(parents=True)
        custom = self.xkb / "colemak_dh"
        custom.write_text("partial alphanumeric_keys\n", encoding="utf-8")
        layouts = core.device_layouts(keyboard())
        self.assertEqual(layouts[0]["editPath"], str(self.input_config))
        self.assertEqual(layouts[0]["editKind"], "configuration")
        self.assertEqual(layouts[1]["editPath"], str(custom))
        self.assertEqual(layouts[1]["editKind"], "mapping")

    def test_switch_changes_only_the_selected_keyboard_without_reconfiguring_it(self) -> None:
        runner = FakeHyprRunner(self.two_keyboards())

        result = core.switch_layout(
            "at-translated-set-2-keyboard", "colemak_dh", runner, self.policy
        )

        self.assertTrue(result["changed"])
        self.assertEqual(runner.keyboards[0]["active_layout_index"], 1)
        self.assertEqual(runner.keyboards[1]["active_layout_index"], 0)
        self.assertIn(
            ["hyprctl", "switchxkblayout", "at-translated-set-2-keyboard", "1"],
            runner.commands,
        )
        self.assertFalse(any(command[:2] == ["hyprctl", "eval"] for command in runner.commands))
        self.assertEqual(
            core.load_policy(self.policy)["lastLayouts"]["at-translated-set-2-keyboard"],
            "colemak_dh",
        )

    def test_switch_rejects_a_layout_not_configured_for_that_keyboard(self) -> None:
        runner = FakeHyprRunner(self.two_keyboards())
        with self.assertRaisesRegex(core.KeyboardLayoutSwitcherError, "Voyager is not configured"):
            core.switch_layout(
                "zsa-technology-labs-voyager-keyboard", "colemak_dh", runner, self.policy
            )
        self.assertFalse(any(command[:2] == ["hyprctl", "switchxkblayout"] for command in runner.commands))

    def test_unverified_switch_is_not_remembered(self) -> None:
        runner = FakeHyprRunner(fail_verify=True)
        with self.assertRaisesRegex(core.KeyboardLayoutSwitcherError, "did not report"):
            core.switch_layout(
                "at-translated-set-2-keyboard", "colemak_dh", runner, self.policy
            )
        self.assertNotIn(
            "at-translated-set-2-keyboard", core.load_policy(self.policy)["lastLayouts"]
        )

    def test_application_rule_switches_its_target_and_restores_on_focus_leave(self) -> None:
        runner = FakeHyprRunner(self.two_keyboards())
        core.switch_layout("at-translated-set-2-keyboard", "colemak_dh", runner, self.policy)
        core.save_rule(
            "GeForce NOW",
            "GeForceNOW",
            "us",
            "at-translated-set-2-keyboard",
            path=self.policy,
        )

        applied = core.focus_update("GeForceNOW", runner, self.policy)
        self.assertEqual(applied["changed"], ["at-translated-set-2-keyboard"])
        self.assertEqual(runner.keyboards[0]["active_layout_index"], 0)
        self.assertEqual(runner.keyboards[1]["active_layout_index"], 0)

        restored = core.focus_update("com.mitchellh.ghostty", runner, self.policy)
        self.assertEqual(restored["restored"], ["at-translated-set-2-keyboard"])
        self.assertEqual(runner.keyboards[0]["active_layout_index"], 1)

    def test_all_keyboard_rule_skips_incompatible_devices_without_retargeting(self) -> None:
        runner = FakeHyprRunner(self.two_keyboards())
        core.save_rule("Game", "game", "colemak_dh", "all", path=self.policy)
        result = core.focus_update("game", runner, self.policy)
        self.assertEqual(result["changed"], ["at-translated-set-2-keyboard"])
        self.assertEqual(result["skipped"], ["zsa-technology-labs-voyager-keyboard"])

    def test_manual_switch_pauses_an_active_rule_until_focus_changes(self) -> None:
        runner = FakeHyprRunner()
        core.switch_layout("at-translated-set-2-keyboard", "colemak_dh", runner, self.policy)
        core.save_rule("Game", "game", "us", "at-translated-set-2-keyboard", path=self.policy)
        core.focus_update("game", runner, self.policy)

        result = core.switch_layout(
            "at-translated-set-2-keyboard", "colemak_dh", runner, self.policy
        )

        self.assertTrue(result["rulePaused"])
        self.assertTrue(core.load_policy(self.policy)["focus"]["paused"])
        core.focus_update("terminal", runner, self.policy)
        self.assertEqual(runner.keyboards[0]["active_layout_index"], 1)

    def test_disabling_an_active_rule_restores_the_previous_layout(self) -> None:
        runner = FakeHyprRunner()
        core.switch_layout("at-translated-set-2-keyboard", "colemak_dh", runner, self.policy)
        saved = core.save_rule(
            "Game", "game", "us", "at-translated-set-2-keyboard", runner=runner, path=self.policy
        )
        core.focus_update("game", runner, self.policy)

        core.toggle_rule(saved["rule"]["id"], False, runner, self.policy)

        self.assertEqual(runner.keyboards[0]["active_layout_index"], 1)
        self.assertEqual(core.load_policy(self.policy)["focus"], {})

    def test_shortcut_behavior_uses_hyprlands_runtime_option(self) -> None:
        runner = FakeHyprRunner()
        result = core.set_shortcut_mode("primary", runner, self.policy)
        self.assertEqual(result["shortcutMode"], "primary")
        self.assertFalse(runner.shortcut_follow)
        self.assertEqual(core.load_policy(self.policy)["shortcutMode"], "primary")
        self.assertIn(
            ["hyprctl", "eval", "hl.config({ input = { resolve_binds_by_sym = false } })"],
            runner.commands,
        )

    def test_application_rule_temporarily_uses_base_layout_shortcuts(self) -> None:
        runner = FakeHyprRunner()
        core.switch_layout("at-translated-set-2-keyboard", "colemak_dh", runner, self.policy)
        core.save_rule(
            "Game",
            "game",
            "us",
            "at-translated-set-2-keyboard",
            shortcuts="primary",
            runner=runner,
            path=self.policy,
        )

        core.focus_update("game", runner, self.policy)
        self.assertFalse(runner.shortcut_follow)

        core.focus_update("terminal", runner, self.policy)
        self.assertTrue(runner.shortcut_follow)

    def test_keyd_conflict_is_visible_and_blocks_switching(self) -> None:
        runner = FakeHyprRunner(keyd_active=True)
        self.assertTrue(core.snapshot(runner, self.policy)["keydConflict"])
        with self.assertRaisesRegex(core.KeyboardLayoutSwitcherError, "keyd is running"):
            core.switch_layout("at-translated-set-2-keyboard", "colemak_dh", runner, self.policy)


if __name__ == "__main__":
    unittest.main()
