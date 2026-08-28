from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Sequence


POLICY_VERSION = 4
UNTYPED_KEYBOARDS = re.compile(
    r"^(hl-virtual-keyboard|power-button|sleep-button|lid-switch|video-bus)"
    r"|(^|-)extra-buttons$|(^|-)consumer-control$|(^|-)system-control$"
)

KNOWN_LAYOUTS = {
    ("us", ""): ("QWERTY (US)", "US"),
    ("colemak_dh", ""): ("Colemak-DH", "DH"),
    ("de", ""): ("German", "DE"),
    ("fr", ""): ("French", "FR"),
    ("us", "dvorak"): ("Dvorak", "DV"),
    ("us", "workman"): ("Workman", "WK"),
}


class KeyboardLayoutSwitcherError(RuntimeError):
    def __init__(self, code: str, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail

    def payload(self) -> dict[str, Any]:
        return {
            "ok": False,
            "error": {"code": self.code, "message": self.message, "detail": self.detail},
        }


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str
    stderr: str


Runner = Callable[[Sequence[str]], CommandResult]


def default_runner(command: Sequence[str]) -> CommandResult:
    result = subprocess.run(
        list(command), check=False, capture_output=True, text=True
    )
    return CommandResult(result.returncode, result.stdout, result.stderr)


def config_home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))


def policy_path() -> Path:
    override = os.environ.get("KEYBOARD_LAYOUT_SWITCHER_POLICY")
    return Path(override) if override else config_home() / "omarchy-keyboard-switcher" / "policy.json"


def legacy_policy_paths() -> tuple[Path, ...]:
    legacy_root = config_home() / "omakeyd"
    return (legacy_root / "policy.json", legacy_root / "config.json")


def input_config_path() -> Path:
    return Path(
        os.environ.get(
            "KEYBOARD_LAYOUT_SWITCHER_INPUT_CONFIG",
            config_home() / "hypr" / "input.lua",
        )
    )


def xkb_symbols_dir() -> Path:
    return Path(
        os.environ.get(
            "KEYBOARD_LAYOUT_SWITCHER_XKB_DIR",
            config_home() / "xkb" / "symbols",
        )
    )


def empty_policy() -> dict[str, Any]:
    return {
        "version": POLICY_VERSION,
        "selectedKeyboard": "",
        "lastLayouts": {},
        "shortcutMode": "follow",
        "rules": [],
        "focus": {},
    }


def atomic_write_text(path: Path, text: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def save_policy(policy: dict[str, Any], path: Path | None = None) -> None:
    target = path or policy_path()
    atomic_write_text(target, json.dumps(policy, indent=2, sort_keys=True) + "\n")


def _migrate_policy(loaded: dict[str, Any]) -> dict[str, Any]:
    policy = empty_policy()
    version = int(loaded.get("version", 0) or 0)
    if version == POLICY_VERSION:
        policy.update(loaded)
    else:
        selected = loaded.get("selectedKeyboard") or loaded.get("selectedProfile")
        if selected:
            policy["selectedKeyboard"] = str(selected)
        profiles = loaded.get("profiles")
        if isinstance(profiles, dict):
            for device, profile in profiles.items():
                if isinstance(profile, dict) and profile.get("lastLayout"):
                    layout = str(profile["lastLayout"])
                    if layout == "colemak-dh-yoga":
                        layout = "colemak_dh"
                    elif layout == "colemak-dh":
                        layout = "colemak_dh"
                    elif layout == "qwerty":
                        layout = "us"
                    policy["lastLayouts"][str(device)] = layout

    policy["version"] = POLICY_VERSION
    if not isinstance(policy.get("lastLayouts"), dict):
        policy["lastLayouts"] = {}
    if policy.get("shortcutMode") not in ("follow", "primary"):
        policy["shortcutMode"] = "follow"
    if not isinstance(policy.get("rules"), list):
        policy["rules"] = []
    if not isinstance(policy.get("focus"), dict):
        policy["focus"] = {}
    return policy


def load_policy(path: Path | None = None) -> dict[str, Any]:
    target = path or policy_path()
    source = target
    if not source.exists() and path is None:
        candidates = (target.with_name("config.json"),) + legacy_policy_paths()
        for candidate in candidates:
            if candidate.exists():
                source = candidate
                break
    if not source.exists():
        return empty_policy()
    try:
        loaded = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise KeyboardLayoutSwitcherError(
            "invalid-policy",
            "Keyboard Layout Switcher policy could not be read",
            str(error),
        )
    if not isinstance(loaded, dict):
        raise KeyboardLayoutSwitcherError(
            "invalid-policy", "Keyboard Layout Switcher policy must be a JSON object"
        )
    migrated = _migrate_policy(loaded)
    if migrated != loaded or source != target:
        save_policy(migrated, target)
    return migrated


def _command_detail(result: CommandResult) -> str:
    return (result.stderr or result.stdout).strip()


def _run_json(command: Sequence[str], runner: Runner) -> Any:
    result = runner(command)
    if result.returncode != 0:
        raise KeyboardLayoutSwitcherError("command-failed", f"{command[0]} command failed", _command_detail(result))
    try:
        return json.loads(result.stdout or "{}")
    except json.JSONDecodeError as error:
        raise KeyboardLayoutSwitcherError("invalid-command-output", f"{command[0]} returned invalid data", str(error))


def hypr_keyboards(runner: Runner = default_runner) -> list[dict[str, Any]]:
    payload = _run_json(["hyprctl", "-j", "devices"], runner)
    keyboards = payload.get("keyboards", []) if isinstance(payload, dict) else []
    if not isinstance(keyboards, list):
        raise KeyboardLayoutSwitcherError("invalid-hyprland-state", "Hyprland returned an invalid keyboard list")
    return [item for item in keyboards if isinstance(item, dict)]


def _hyprland_device_identifier(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")


def pointer_macro_keyboard_names(
    sys_input: Path = Path("/sys/class/input"),
    udev_data: Path = Path("/run/udev/data"),
) -> set[str]:
    """Find pointer event nodes that also advertise synthetic keyboard keys."""
    result: set[str] = set()
    try:
        events = tuple(sys_input.glob("event*"))
    except OSError:
        return result

    for event in events:
        try:
            device_number = (event / "dev").read_text(encoding="utf-8").strip()
            kernel_name = (event / "device" / "name").read_text(encoding="utf-8").strip()
            record = (udev_data / f"c{device_number}").read_text(encoding="utf-8")
        except OSError:
            continue

        properties: dict[str, str] = {}
        links: list[str] = []
        for line in record.splitlines():
            if line.startswith("E:") and "=" in line:
                key, value = line[2:].split("=", 1)
                properties[key] = value
            elif line.startswith("S:"):
                links.append(line[2:])

        is_combined_pointer = (
            properties.get("ID_INPUT_MOUSE") == "1"
            and properties.get("ID_INPUT_KEYBOARD") == "1"
            and any(link.endswith("event-mouse") for link in links)
            and not any(link.endswith("event-kbd") for link in links)
        )
        if is_combined_pointer and kernel_name:
            result.add(_hyprland_device_identifier(kernel_name))

    return result


def _is_typing_keyboard(name: str) -> bool:
    return bool(name) and not UNTYPED_KEYBOARDS.search(name)


def _split_csv(value: Any, size: int) -> list[str]:
    parts = str(value or "").split(",")
    if len(parts) < size:
        parts.extend([""] * (size - len(parts)))
    return parts[:size]


def layout_key(layout: str, variant: str = "") -> str:
    return f"{layout}:{variant}" if variant else layout


def humanize_identifier(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[-_]+", " ", value)).strip().title()


def friendly_keyboard_name(name: str) -> str:
    lowered = name.lower()
    if lowered == "at-translated-set-2-keyboard":
        return "Built-in keyboard"
    if "voyager" in lowered:
        return "Voyager"
    if "moonlander" in lowered:
        return "Moonlander"
    return humanize_identifier(name.replace("-keyboard", "")) or "Keyboard"


def keyboard_kind(name: str) -> str:
    lowered = name.lower()
    if lowered == "at-translated-set-2-keyboard":
        return "Laptop"
    if "bluetooth" in lowered:
        return "Bluetooth keyboard"
    return "External keyboard"


def _layout_metadata(layout: str, variant: str, active_name: str = "") -> tuple[str, str]:
    known = KNOWN_LAYOUTS.get((layout, variant))
    if known:
        return known
    name = active_name.strip() or humanize_identifier(variant or layout)
    brief_source = variant or layout or "KB"
    return name, re.sub(r"[^A-Za-z0-9]", "", brief_source).upper()[:3] or "KB"


def _editable_path(layout: str) -> tuple[str, str]:
    candidate = xkb_symbols_dir() / layout
    if candidate.is_file():
        return str(candidate), "mapping"
    return str(input_config_path()), "configuration"


def device_layouts(keyboard: dict[str, Any]) -> list[dict[str, Any]]:
    raw_layouts = [part.strip() for part in str(keyboard.get("layout") or "").split(",")]
    raw_layouts = [part for part in raw_layouts if part]
    variants = _split_csv(keyboard.get("variant"), len(raw_layouts))
    active_index = int(keyboard.get("active_layout_index", 0) or 0)
    active_name = str(keyboard.get("active_keymap") or "")
    result = []
    for index, layout in enumerate(raw_layouts):
        variant = variants[index].strip()
        name, brief = _layout_metadata(layout, variant, active_name if index == active_index else "")
        edit_path, edit_kind = _editable_path(layout)
        result.append(
            {
                "id": layout_key(layout, variant),
                "layout": layout,
                "variant": variant,
                "index": index,
                "name": name,
                "brief": brief,
                "current": index == active_index,
                "editPath": edit_path,
                "editKind": edit_kind,
            }
        )
    return result


def discover_keyboards(runner: Runner = default_runner) -> list[dict[str, Any]]:
    result = []
    pointer_macros = pointer_macro_keyboard_names()
    for raw in hypr_keyboards(runner):
        name = str(raw.get("name") or "")
        if not _is_typing_keyboard(name) or name in pointer_macros:
            continue
        layouts = device_layouts(raw)
        active_index = int(raw.get("active_layout_index", 0) or 0)
        current = next((item for item in layouts if item["index"] == active_index), None)
        result.append(
            {
                "id": name,
                "name": friendly_keyboard_name(name),
                "kind": keyboard_kind(name),
                "main": bool(raw.get("main")),
                "connected": True,
                "layouts": layouts,
                "currentLayoutId": current["id"] if current else "",
                "currentName": current["name"] if current else str(raw.get("active_keymap") or "Unknown layout"),
                "currentBrief": current["brief"] if current else "KB",
                "activeIndex": active_index,
            }
        )
    result.sort(key=lambda item: (not item["main"], item["name"].lower(), item["id"]))
    return result


def _keyd_active(runner: Runner = default_runner) -> bool:
    result = runner(["systemctl", "is-active", "keyd.service"])
    return result.returncode == 0 and result.stdout.strip() == "active"


def _selected_keyboard(policy: dict[str, Any], keyboards: list[dict[str, Any]]) -> str:
    configured = str(policy.get("selectedKeyboard") or "")
    if any(item["id"] == configured for item in keyboards):
        return configured
    main = next((item for item in keyboards if item["main"]), None)
    return str((main or (keyboards[0] if keyboards else {})).get("id") or "")


def _shortcut_mode(runner: Runner, fallback: str) -> str:
    try:
        payload = _run_json(["hyprctl", "-j", "getoption", "input:resolve_binds_by_sym"], runner)
    except KeyboardLayoutSwitcherError:
        return fallback
    value = payload.get("int") if isinstance(payload, dict) else None
    if value is None and isinstance(payload, dict):
        value = payload.get("bool")
    return "follow" if bool(value) else "primary"


def _set_shortcut_mode_runtime(mode: str, runner: Runner) -> None:
    """Apply shortcut resolution through Hyprland's active config provider."""
    value = "true" if mode == "follow" else "false"
    lua = f"hl.config({{ input = {{ resolve_binds_by_sym = {value} }} }})"
    attempted: list[CommandResult] = []
    result = runner(["hyprctl", "eval", lua])
    attempted.append(result)
    if result.returncode == 0 and _shortcut_mode(runner, "primary" if mode == "follow" else "follow") == mode:
        return

    # Hyprland before the Lua config provider used the legacy keyword API.
    result = runner(["hyprctl", "keyword", "input:resolve_binds_by_sym", value])
    attempted.append(result)
    if result.returncode == 0 and _shortcut_mode(runner, "primary" if mode == "follow" else "follow") == mode:
        return

    details = "\n".join(filter(None, (_command_detail(item) for item in attempted)))
    if all(item.returncode != 0 for item in attempted):
        raise KeyboardLayoutSwitcherError(
            "shortcut-update-failed",
            "Shortcut behavior did not change",
            details,
        )
    raise KeyboardLayoutSwitcherError(
        "shortcut-update-unverified",
        "Hyprland did not report the requested shortcut behavior",
        details,
    )


def friendly_application_name(window_class: str) -> str:
    lowered = window_class.casefold()
    if "geforcenow" in lowered or "geforce-now" in lowered:
        return "GeForce NOW"
    candidate = window_class.rsplit(".", 1)[-1]
    name = humanize_identifier(candidate)
    return name.replace("T3Code", "T3 Code").replace("T3code", "T3 Code") or window_class


def running_applications(runner: Runner = default_runner) -> list[dict[str, str]]:
    try:
        payload = _run_json(["hyprctl", "-j", "clients"], runner)
    except KeyboardLayoutSwitcherError:
        return []
    if not isinstance(payload, list):
        return []
    applications: dict[str, dict[str, str]] = {}
    for client in payload:
        if not isinstance(client, dict):
            continue
        window_class = str(client.get("class") or client.get("initialClass") or "").strip()
        if not window_class:
            continue
        name = friendly_application_name(window_class)
        applications.setdefault(
            window_class,
            {"name": name, "windowClass": window_class},
        )
    return sorted(applications.values(), key=lambda item: (item["name"].casefold(), item["windowClass"]))


def snapshot(runner: Runner = default_runner, path: Path | None = None) -> dict[str, Any]:
    policy = load_policy(path)
    keyboards = discover_keyboards(runner)
    selected = _selected_keyboard(policy, keyboards)
    if selected != policy.get("selectedKeyboard"):
        policy["selectedKeyboard"] = selected
        save_policy(policy, path)
    shortcut = _shortcut_mode(runner, str(policy.get("shortcutMode") or "follow"))
    keyd = _keyd_active(runner)
    return {
        "ok": True,
        "version": POLICY_VERSION,
        "keyboards": keyboards,
        "selectedKeyboard": selected,
        "applications": running_applications(runner),
        "rules": policy["rules"],
        "activeRuleId": str(policy.get("focus", {}).get("ruleId") or ""),
        "rulePaused": bool(policy.get("focus", {}).get("paused")),
        "shortcutMode": shortcut,
        "keydConflict": keyd,
        "conflictMessage": "keyd is running and may intercept the physical keyboard" if keyd else "",
        "policyPath": str(path or policy_path()),
        "inputConfigPath": str(input_config_path()),
    }


def select_keyboard(identifier: str, path: Path | None = None) -> dict[str, Any]:
    policy = load_policy(path)
    policy["selectedKeyboard"] = identifier
    save_policy(policy, path)
    return {"ok": True, "selectedKeyboard": identifier, "message": "Keyboard selected"}


def _find_keyboard(keyboards: Sequence[dict[str, Any]], identifier: str) -> dict[str, Any]:
    keyboard = next((item for item in keyboards if item["id"] == identifier), None)
    if not keyboard:
        raise KeyboardLayoutSwitcherError("keyboard-disconnected", "The selected keyboard is not connected", identifier)
    return keyboard


def _find_layout(keyboard: dict[str, Any], identifier: str) -> dict[str, Any]:
    layout = next((item for item in keyboard["layouts"] if item["id"] == identifier), None)
    if not layout:
        raise KeyboardLayoutSwitcherError(
            "layout-unavailable",
            f"{keyboard['name']} is not configured for that layout",
            identifier,
        )
    return layout


def _switch_device(
    keyboard_id: str,
    layout_id: str,
    runner: Runner,
    keyboards: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    current = keyboards or discover_keyboards(runner)
    keyboard = _find_keyboard(current, keyboard_id)
    layout = _find_layout(keyboard, layout_id)
    if keyboard["currentLayoutId"] == layout_id:
        return {"keyboard": keyboard_id, "layout": layout_id, "changed": False}
    result = runner(["hyprctl", "switchxkblayout", keyboard_id, str(layout["index"])])
    if result.returncode != 0:
        raise KeyboardLayoutSwitcherError("switch-failed", "The keyboard layout did not switch", _command_detail(result))
    refreshed = _find_keyboard(discover_keyboards(runner), keyboard_id)
    if refreshed["currentLayoutId"] != layout_id:
        raise KeyboardLayoutSwitcherError(
            "switch-unverified",
            "Hyprland did not report the requested layout",
            f"Expected {layout_id}, got {refreshed['currentLayoutId'] or 'unknown'}",
        )
    return {"keyboard": keyboard_id, "layout": layout_id, "changed": True}


def switch_layout(
    keyboard_id: str,
    layout_id: str,
    runner: Runner = default_runner,
    path: Path | None = None,
) -> dict[str, Any]:
    if _keyd_active(runner):
        raise KeyboardLayoutSwitcherError("keyd-conflict", "keyd is running", "Stop keyd before switching with Hyprland")
    policy = load_policy(path)
    result = _switch_device(keyboard_id, layout_id, runner)
    focus = policy.get("focus", {})
    temporary_override = keyboard_id in focus.get("previous", {})
    if temporary_override:
        focus["paused"] = True
        policy["focus"] = focus
    else:
        policy["lastLayouts"][keyboard_id] = layout_id
    policy["selectedKeyboard"] = keyboard_id
    save_policy(policy, path)
    return {
        "ok": True,
        **result,
        "rulePaused": temporary_override,
        "message": "Layout switched" if result["changed"] else "Layout already active",
    }


def cycle_layout(
    keyboard_id: str,
    direction: int,
    runner: Runner = default_runner,
    path: Path | None = None,
) -> dict[str, Any]:
    keyboard = _find_keyboard(discover_keyboards(runner), keyboard_id)
    if len(keyboard["layouts"]) < 2:
        raise KeyboardLayoutSwitcherError("single-layout", f"{keyboard['name']} has only one configured layout")
    index = (keyboard["activeIndex"] + (1 if direction >= 0 else -1)) % len(keyboard["layouts"])
    return switch_layout(keyboard_id, keyboard["layouts"][index]["id"], runner, path)


def set_shortcut_mode(
    mode: str,
    runner: Runner = default_runner,
    path: Path | None = None,
) -> dict[str, Any]:
    if mode not in ("follow", "primary"):
        raise KeyboardLayoutSwitcherError("invalid-shortcut-mode", "Shortcut mode must be follow or primary")
    _set_shortcut_mode_runtime(mode, runner)
    policy = load_policy(path)
    policy["shortcutMode"] = mode
    save_policy(policy, path)
    return {"ok": True, "shortcutMode": mode, "message": "Shortcut behavior updated"}


def restore_state(runner: Runner = default_runner, path: Path | None = None) -> dict[str, Any]:
    policy = load_policy(path)
    keyboards = discover_keyboards(runner)
    restored: list[str] = []
    skipped: list[str] = []
    for keyboard_id, layout_id in policy["lastLayouts"].items():
        try:
            result = _switch_device(str(keyboard_id), str(layout_id), runner, keyboards)
            if result["changed"]:
                restored.append(str(keyboard_id))
            keyboards = discover_keyboards(runner)
        except KeyboardLayoutSwitcherError:
            skipped.append(str(keyboard_id))
    try:
        set_shortcut_mode(str(policy.get("shortcutMode") or "follow"), runner, path)
    except KeyboardLayoutSwitcherError:
        pass
    return {"ok": True, "restored": restored, "skipped": skipped}


def _rule_id(application: str, window_class: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", (application or window_class).lower()).strip("-")
    return base or "application"


def save_rule(
    application: str,
    window_class: str,
    layout_id: str,
    keyboard: str,
    restore: bool = True,
    shortcuts: str = "normal",
    identifier: str = "",
    runner: Runner = default_runner,
    path: Path | None = None,
) -> dict[str, Any]:
    if not application.strip() or not window_class.strip() or not layout_id.strip() or not keyboard.strip():
        raise KeyboardLayoutSwitcherError("invalid-rule", "Application, window class, layout, and keyboard are required")
    if shortcuts not in ("normal", "follow", "primary"):
        raise KeyboardLayoutSwitcherError("invalid-rule", "Rule shortcut mode must be normal, follow, or primary")
    policy = load_policy(path)
    rule_identifier = identifier.strip() or _rule_id(application, window_class)
    if policy.get("focus", {}).get("ruleId") == rule_identifier:
        _restore_focus(policy, runner)
    rule = {
        "id": rule_identifier,
        "application": application.strip(),
        "windowClass": window_class.strip(),
        "layout": layout_id.strip(),
        "keyboard": keyboard.strip(),
        "restore": bool(restore),
        "shortcuts": shortcuts,
        "enabled": True,
    }
    existing = next((index for index, item in enumerate(policy["rules"]) if item.get("id") == rule_identifier), None)
    if existing is None:
        policy["rules"].append(rule)
    else:
        policy["rules"][existing] = rule
    save_policy(policy, path)
    return {"ok": True, "rule": rule, "message": "Application rule saved"}


def remove_rule(
    identifier: str,
    runner: Runner = default_runner,
    path: Path | None = None,
) -> dict[str, Any]:
    policy = load_policy(path)
    before = len(policy["rules"])
    policy["rules"] = [item for item in policy["rules"] if item.get("id") != identifier]
    if len(policy["rules"]) == before:
        raise KeyboardLayoutSwitcherError("rule-not-found", "Application rule was not found", identifier)
    if policy.get("focus", {}).get("ruleId") == identifier:
        _restore_focus(policy, runner)
    save_policy(policy, path)
    return {"ok": True, "removed": identifier, "message": "Application rule deleted"}


def toggle_rule(
    identifier: str,
    enabled: bool,
    runner: Runner = default_runner,
    path: Path | None = None,
) -> dict[str, Any]:
    policy = load_policy(path)
    rule = next((item for item in policy["rules"] if item.get("id") == identifier), None)
    if not rule:
        raise KeyboardLayoutSwitcherError("rule-not-found", "Application rule was not found", identifier)
    if not enabled and policy.get("focus", {}).get("ruleId") == identifier:
        _restore_focus(policy, runner)
    rule["enabled"] = bool(enabled)
    save_policy(policy, path)
    return {"ok": True, "rule": rule, "message": "Application rule updated"}


def _matching_rule(rules: Sequence[dict[str, Any]], window_class: str) -> dict[str, Any] | None:
    actual = window_class.casefold()
    for rule in rules:
        pattern = str(rule.get("windowClass") or "").casefold()
        if rule.get("enabled", True) and pattern and fnmatch.fnmatchcase(actual, pattern):
            return rule
    return None


def _restore_focus(policy: dict[str, Any], runner: Runner) -> list[str]:
    focus = policy.get("focus", {})
    previous = focus.get("previous", {}) if isinstance(focus, dict) else {}
    restored = []
    if focus.get("restore", True):
        for keyboard_id, layout_id in previous.items():
            try:
                _switch_device(str(keyboard_id), str(layout_id), runner)
                restored.append(str(keyboard_id))
            except KeyboardLayoutSwitcherError:
                continue
    shortcut = focus.get("previousShortcut")
    if shortcut in ("follow", "primary"):
        _set_shortcut_mode_runtime(shortcut, runner)
    policy["focus"] = {}
    return restored


def focus_update(
    window_class: str,
    runner: Runner = default_runner,
    path: Path | None = None,
) -> dict[str, Any]:
    policy = load_policy(path)
    current_focus = policy.get("focus", {})
    matching = _matching_rule(policy["rules"], window_class)
    if (
        matching
        and current_focus.get("ruleId") == matching.get("id")
        and current_focus.get("windowClass", "").casefold() == window_class.casefold()
    ):
        return {"ok": True, "action": "unchanged", "rule": matching.get("id")}

    restored = _restore_focus(policy, runner) if current_focus else []
    if not matching:
        save_policy(policy, path)
        return {"ok": True, "action": "restored" if restored else "none", "restored": restored}

    keyboards = discover_keyboards(runner)
    target_ids = [item["id"] for item in keyboards] if matching["keyboard"] == "all" else [matching["keyboard"]]
    previous: dict[str, str] = {}
    changed: list[str] = []
    skipped: list[str] = []
    for keyboard_id in target_ids:
        try:
            keyboard = _find_keyboard(keyboards, keyboard_id)
            _find_layout(keyboard, str(matching["layout"]))
            previous[keyboard_id] = str(keyboard["currentLayoutId"])
            _switch_device(keyboard_id, str(matching["layout"]), runner)
            changed.append(keyboard_id)
            keyboards = discover_keyboards(runner)
        except KeyboardLayoutSwitcherError:
            skipped.append(keyboard_id)

    previous_shortcut = _shortcut_mode(runner, str(policy.get("shortcutMode") or "follow"))
    rule_shortcut = str(matching.get("shortcuts") or "normal")
    if rule_shortcut in ("follow", "primary"):
        _set_shortcut_mode_runtime(rule_shortcut, runner)

    policy["focus"] = {
        "ruleId": matching["id"],
        "windowClass": window_class,
        "previous": previous,
        "previousShortcut": previous_shortcut,
        "restore": bool(matching.get("restore", True)),
        "paused": False,
    }
    save_policy(policy, path)
    return {
        "ok": True,
        "action": "applied" if changed else "unavailable",
        "rule": matching["id"],
        "changed": changed,
        "skipped": skipped,
    }


def focus_current(runner: Runner = default_runner, path: Path | None = None) -> dict[str, Any]:
    payload = _run_json(["hyprctl", "-j", "activewindow"], runner)
    window_class = str(payload.get("class") or payload.get("initialClass") or "") if isinstance(payload, dict) else ""
    return focus_update(window_class, runner, path)


def doctor(runner: Runner = default_runner, path: Path | None = None) -> dict[str, Any]:
    payload = snapshot(runner, path)
    return {
        "ok": True,
        "hyprland": True,
        "keyboards": len(payload["keyboards"]),
        "keydConflict": payload["keydConflict"],
        "policyPath": payload["policyPath"],
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="keyboard-layout-switcher")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("snapshot")
    subparsers.add_parser("doctor")
    subparsers.add_parser("restore")
    subparsers.add_parser("focus-current")

    select = subparsers.add_parser("select-keyboard")
    select.add_argument("--keyboard", required=True)

    switch = subparsers.add_parser("switch")
    switch.add_argument("--keyboard", required=True)
    switch.add_argument("--layout", required=True)

    cycle = subparsers.add_parser("cycle")
    cycle.add_argument("--keyboard", required=True)
    cycle.add_argument("--direction", choices=("next", "previous"), default="next")

    shortcuts = subparsers.add_parser("set-shortcuts")
    shortcuts.add_argument("--mode", choices=("follow", "primary"), required=True)

    rule_save = subparsers.add_parser("rule-save")
    rule_save.add_argument("--id", default="")
    rule_save.add_argument("--application", required=True)
    rule_save.add_argument("--window-class", required=True)
    rule_save.add_argument("--layout", required=True)
    rule_save.add_argument("--keyboard", required=True)
    rule_save.add_argument("--restore", choices=("yes", "no"), default="yes")
    rule_save.add_argument("--shortcuts", choices=("normal", "follow", "primary"), default="normal")

    rule_remove = subparsers.add_parser("rule-remove")
    rule_remove.add_argument("--id", required=True)
    rule_toggle = subparsers.add_parser("rule-toggle")
    rule_toggle.add_argument("--id", required=True)
    rule_toggle.add_argument("--enabled", choices=("yes", "no"), required=True)

    focus = subparsers.add_parser("focus-update")
    focus.add_argument("--window-class", default="")
    return parser


def dispatch(args: argparse.Namespace, runner: Runner = default_runner) -> dict[str, Any]:
    if args.command == "snapshot":
        return snapshot(runner)
    if args.command == "doctor":
        return doctor(runner)
    if args.command == "restore":
        return restore_state(runner)
    if args.command == "focus-current":
        return focus_current(runner)
    if args.command == "select-keyboard":
        return select_keyboard(args.keyboard)
    if args.command == "switch":
        return switch_layout(args.keyboard, args.layout, runner)
    if args.command == "cycle":
        return cycle_layout(args.keyboard, 1 if args.direction == "next" else -1, runner)
    if args.command == "set-shortcuts":
        return set_shortcut_mode(args.mode, runner)
    if args.command == "rule-save":
        return save_rule(
            args.application,
            args.window_class,
            args.layout,
            args.keyboard,
            args.restore == "yes",
            args.shortcuts,
            args.id,
            runner,
        )
    if args.command == "rule-remove":
        return remove_rule(args.id, runner)
    if args.command == "rule-toggle":
        return toggle_rule(args.id, args.enabled == "yes", runner)
    if args.command == "focus-update":
        return focus_update(args.window_class, runner)
    raise KeyboardLayoutSwitcherError("unknown-command", "Unknown command")


def main(argv: Sequence[str] | None = None) -> int:
    try:
        payload = dispatch(build_parser().parse_args(argv))
        print(json.dumps(payload, separators=(",", ":")))
        return 0
    except KeyboardLayoutSwitcherError as error:
        print(json.dumps(error.payload(), separators=(",", ":")))
        return 1
    except Exception as error:  # pragma: no cover - last-resort CLI boundary
        payload = KeyboardLayoutSwitcherError(
            "unexpected-error", "Keyboard Layout Switcher failed", str(error)
        ).payload()
        print(json.dumps(payload, separators=(",", ":")))
        return 1


if __name__ == "__main__":
    sys.exit(main())
