from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import selectors
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Sequence


POLICY_VERSION = 4
COMMAND_TIMEOUT_SECONDS = 2.0
COMMAND_OUTPUT_LIMIT_BYTES = 256 * 1024
MAX_RESPONSE_BYTES = 256 * 1024
MAX_POLICY_BYTES = 64 * 1024
MAX_LOCAL_RECORD_BYTES = 64 * 1024
MAX_FIELD_CHARS = 256
MAX_PATH_CHARS = 4096
MAX_ERROR_DETAIL_CHARS = 512
MAX_DEVICES = 64
MAX_KEYBOARDS = 32
MAX_LAYOUTS_PER_KEYBOARD = 16
MAX_CLIENTS = 256
MAX_APPLICATIONS = 128
MAX_RULES = 64
MAX_INPUT_EVENTS = 256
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
            "error": {
                "code": self.code,
                "message": self.message,
                "detail": self.detail[:MAX_ERROR_DETAIL_CHARS],
            },
        }


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str
    stderr: str


Runner = Callable[[Sequence[str]], CommandResult]


def _terminate_process(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        try:
            process.kill()
        except ProcessLookupError:
            pass
    try:
        process.wait(timeout=0.5)
    except subprocess.TimeoutExpired:
        pass


def default_runner(command: Sequence[str]) -> CommandResult:
    argv = list(command)
    command_name = Path(argv[0]).name if argv else "command"
    try:
        process = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
    except OSError as error:
        return CommandResult(127, "", str(error)[:MAX_ERROR_DETAIL_CHARS])

    streams = selectors.DefaultSelector()
    buffers = {"stdout": bytearray(), "stderr": bytearray()}
    deadline = time.monotonic() + COMMAND_TIMEOUT_SECONDS
    try:
        assert process.stdout is not None and process.stderr is not None
        for name, stream in (("stdout", process.stdout), ("stderr", process.stderr)):
            os.set_blocking(stream.fileno(), False)
            streams.register(stream, selectors.EVENT_READ, name)

        while streams.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise KeyboardLayoutSwitcherError(
                    "command-timeout",
                    f"{command_name} did not finish in time",
                )
            events = streams.select(remaining)
            if not events:
                raise KeyboardLayoutSwitcherError(
                    "command-timeout",
                    f"{command_name} did not finish in time",
                )
            for key, _ in events:
                allowance = COMMAND_OUTPUT_LIMIT_BYTES - sum(len(value) for value in buffers.values())
                try:
                    chunk = os.read(key.fileobj.fileno(), min(65536, allowance + 1))
                except BlockingIOError:
                    continue
                if not chunk:
                    streams.unregister(key.fileobj)
                    key.fileobj.close()
                    continue
                buffers[key.data].extend(chunk)
                if sum(len(value) for value in buffers.values()) > COMMAND_OUTPUT_LIMIT_BYTES:
                    raise KeyboardLayoutSwitcherError(
                        "command-output-too-large",
                        f"{command_name} returned too much data",
                    )

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(argv, COMMAND_TIMEOUT_SECONDS)
        returncode = process.wait(timeout=remaining)
    except subprocess.TimeoutExpired as error:
        _terminate_process(process)
        raise KeyboardLayoutSwitcherError(
            "command-timeout",
            f"{command_name} did not finish in time",
        ) from error
    except KeyboardLayoutSwitcherError:
        _terminate_process(process)
        raise
    finally:
        streams.close()
        for stream in (process.stdout, process.stderr):
            if stream is not None and not stream.closed:
                stream.close()

    return CommandResult(
        returncode,
        bytes(buffers["stdout"]).decode("utf-8", errors="replace"),
        bytes(buffers["stderr"]).decode("utf-8", errors="replace"),
    )


def config_home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))


def policy_path() -> Path:
    override = os.environ.get("KEYBOARD_LAYOUT_SWITCHER_POLICY")
    return Path(override) if override else config_home() / "omarchy-keyboard-switcher" / "policy.json"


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


def _limited_text(value: Any, label: str, limit: int = MAX_FIELD_CHARS) -> str:
    text = str(value or "")
    if len(text) > limit:
        raise KeyboardLayoutSwitcherError(
            "data-limit-exceeded",
            f"{label} is too long",
        )
    return text


def _limited_list(value: Any, label: str, limit: int) -> list[Any]:
    if not isinstance(value, list):
        raise KeyboardLayoutSwitcherError(
            "invalid-data",
            f"{label} must be a list",
        )
    if len(value) > limit:
        raise KeyboardLayoutSwitcherError(
            "data-limit-exceeded",
            f"too many {label}",
        )
    return value


def _validate_rule(rule: Any) -> dict[str, Any]:
    if not isinstance(rule, dict):
        raise KeyboardLayoutSwitcherError("invalid-policy", "Application rules must be objects")
    shortcuts = _limited_text(rule.get("shortcuts") or "normal", "rule shortcut mode")
    if shortcuts not in ("normal", "follow", "primary"):
        raise KeyboardLayoutSwitcherError("invalid-policy", "Application rule has an invalid shortcut mode")
    return {
        "id": _limited_text(rule.get("id"), "rule identifier"),
        "application": _limited_text(rule.get("application"), "application name"),
        "windowClass": _limited_text(rule.get("windowClass"), "window class"),
        "layout": _limited_text(rule.get("layout"), "layout identifier"),
        "keyboard": _limited_text(rule.get("keyboard"), "keyboard identifier"),
        "restore": bool(rule.get("restore", True)),
        "shortcuts": shortcuts,
        "enabled": bool(rule.get("enabled", True)),
    }


def _validate_policy(policy: dict[str, Any]) -> dict[str, Any]:
    rules = [_validate_rule(rule) for rule in _limited_list(policy.get("rules"), "application rules", MAX_RULES)]
    last_layouts = policy.get("lastLayouts")
    if not isinstance(last_layouts, dict) or len(last_layouts) > MAX_KEYBOARDS:
        raise KeyboardLayoutSwitcherError(
            "data-limit-exceeded" if isinstance(last_layouts, dict) else "invalid-policy",
            "too many remembered keyboards" if isinstance(last_layouts, dict) else "Remembered layouts must be an object",
        )
    bounded_last_layouts = {
        _limited_text(key, "remembered keyboard identifier"): _limited_text(value, "remembered layout identifier")
        for key, value in last_layouts.items()
    }
    focus = policy.get("focus")
    if not isinstance(focus, dict):
        raise KeyboardLayoutSwitcherError("invalid-policy", "Focused application state must be an object")
    previous = focus.get("previous", {})
    if not isinstance(previous, dict) or len(previous) > MAX_KEYBOARDS:
        raise KeyboardLayoutSwitcherError(
            "data-limit-exceeded" if isinstance(previous, dict) else "invalid-policy",
            "too many focused keyboards" if isinstance(previous, dict) else "Focused keyboard state must be an object",
        )
    bounded_focus = {}
    if focus:
        bounded_focus = {
            "ruleId": _limited_text(focus.get("ruleId"), "focused rule identifier"),
            "windowClass": _limited_text(focus.get("windowClass"), "focused window class"),
            "previous": {
                _limited_text(key, "focused keyboard identifier"): _limited_text(value, "focused layout identifier")
                for key, value in previous.items()
            },
            "previousShortcut": _limited_text(focus.get("previousShortcut"), "previous shortcut mode"),
            "restore": bool(focus.get("restore", True)),
            "paused": bool(focus.get("paused", False)),
        }
    shortcut_mode = _limited_text(policy.get("shortcutMode") or "follow", "shortcut mode")
    if shortcut_mode not in ("follow", "primary"):
        raise KeyboardLayoutSwitcherError("invalid-policy", "Shortcut mode must be follow or primary")
    return {
        "version": POLICY_VERSION,
        "selectedKeyboard": _limited_text(policy.get("selectedKeyboard"), "selected keyboard identifier"),
        "lastLayouts": bounded_last_layouts,
        "shortcutMode": shortcut_mode,
        "rules": rules,
        "focus": bounded_focus,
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
    validated = _validate_policy(policy)
    encoded = json.dumps(validated, indent=2, sort_keys=True) + "\n"
    if len(encoded.encode("utf-8")) > MAX_POLICY_BYTES:
        raise KeyboardLayoutSwitcherError("data-limit-exceeded", "Keyboard Layout Switcher policy file is too large")
    atomic_write_text(target, encoded)


def _normalise_policy(loaded: dict[str, Any]) -> dict[str, Any]:
    policy = empty_policy()
    policy.update(loaded)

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
    if not target.exists():
        return empty_policy()
    try:
        with target.open("rb") as stream:
            raw = stream.read(MAX_POLICY_BYTES + 1)
        if len(raw) > MAX_POLICY_BYTES:
            raise KeyboardLayoutSwitcherError(
                "data-limit-exceeded",
                "Keyboard Layout Switcher policy file is too large",
            )
        loaded = json.loads(raw.decode("utf-8"))
    except KeyboardLayoutSwitcherError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise KeyboardLayoutSwitcherError(
            "invalid-policy",
            "Keyboard Layout Switcher policy could not be read",
            str(error),
        )
    if not isinstance(loaded, dict):
        raise KeyboardLayoutSwitcherError(
            "invalid-policy", "Keyboard Layout Switcher policy must be a JSON object"
        )
    normalised = _validate_policy(_normalise_policy(loaded))
    if normalised != loaded:
        save_policy(normalised, target)
    return normalised


def _command_detail(result: CommandResult) -> str:
    return (result.stderr or result.stdout).strip()[:MAX_ERROR_DETAIL_CHARS]


def _run_json(command: Sequence[str], runner: Runner) -> Any:
    result = runner(command)
    if len(result.stdout.encode("utf-8")) + len(result.stderr.encode("utf-8")) > COMMAND_OUTPUT_LIMIT_BYTES:
        raise KeyboardLayoutSwitcherError(
            "command-output-too-large",
            f"{command[0]} returned too much data",
        )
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
    _limited_list(keyboards, "devices", MAX_DEVICES)
    return [item for item in keyboards if isinstance(item, dict)]


def _hyprland_device_identifier(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")


def _read_local_record(path: Path) -> str:
    with path.open("rb") as stream:
        raw = stream.read(MAX_LOCAL_RECORD_BYTES + 1)
    if len(raw) > MAX_LOCAL_RECORD_BYTES:
        raise KeyboardLayoutSwitcherError("data-limit-exceeded", "Local device record is too large")
    return raw.decode("utf-8")


def pointer_macro_keyboard_names(
    sys_input: Path = Path("/sys/class/input"),
    udev_data: Path = Path("/run/udev/data"),
) -> set[str]:
    """Find pointer event nodes that also advertise synthetic keyboard keys."""
    result: set[str] = set()
    try:
        events = []
        for event in sys_input.glob("event*"):
            if len(events) >= MAX_INPUT_EVENTS:
                break
            events.append(event)
    except OSError:
        return result

    for event in events:
        try:
            device_number = _read_local_record(event / "dev").strip()
            kernel_name = _read_local_record(event / "device" / "name").strip()
            record = _read_local_record(udev_data / f"c{device_number}")
        except (OSError, UnicodeDecodeError, KeyboardLayoutSwitcherError):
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
        return _limited_text(str(candidate), "layout mapping path", MAX_PATH_CHARS), "mapping"
    return _limited_text(str(input_config_path()), "input config path", MAX_PATH_CHARS), "configuration"


def device_layouts(keyboard: dict[str, Any]) -> list[dict[str, Any]]:
    layout_config = _limited_text(keyboard.get("layout"), "keyboard layout configuration", MAX_FIELD_CHARS * 4)
    variant_config = _limited_text(keyboard.get("variant"), "keyboard variant configuration", MAX_FIELD_CHARS * 4)
    raw_layouts = [part.strip() for part in layout_config.split(",")]
    raw_layouts = [part for part in raw_layouts if part]
    if len(raw_layouts) > MAX_LAYOUTS_PER_KEYBOARD:
        raise KeyboardLayoutSwitcherError("data-limit-exceeded", "too many keyboard layouts")
    variants = _split_csv(variant_config, len(raw_layouts))
    active_index = int(keyboard.get("active_layout_index", 0) or 0)
    active_name = _limited_text(keyboard.get("active_keymap"), "active layout name")
    result = []
    for index, layout in enumerate(raw_layouts):
        layout = _limited_text(layout, "layout identifier")
        variant = _limited_text(variants[index].strip(), "layout variant")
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
        name = _limited_text(raw.get("name"), "keyboard name")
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
        if len(result) > MAX_KEYBOARDS:
            raise KeyboardLayoutSwitcherError("data-limit-exceeded", "too many keyboards")
    result.sort(key=lambda item: (not item["main"], item["name"].lower(), item["id"]))
    return result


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
    payload = _run_json(["hyprctl", "-j", "clients"], runner)
    if not isinstance(payload, list):
        raise KeyboardLayoutSwitcherError("invalid-hyprland-state", "Hyprland returned an invalid client list")
    _limited_list(payload, "clients", MAX_CLIENTS)
    applications: dict[str, dict[str, str]] = {}
    for client in payload:
        if not isinstance(client, dict):
            continue
        window_class = _limited_text(
            client.get("class") or client.get("initialClass") or "",
            "window class",
        ).strip()
        if not window_class:
            continue
        name = friendly_application_name(window_class)
        applications.setdefault(
            window_class,
            {"name": name, "windowClass": window_class},
        )
        if len(applications) > MAX_APPLICATIONS:
            raise KeyboardLayoutSwitcherError("data-limit-exceeded", "too many applications")
    return sorted(applications.values(), key=lambda item: (item["name"].casefold(), item["windowClass"]))


def snapshot(runner: Runner = default_runner, path: Path | None = None) -> dict[str, Any]:
    policy = load_policy(path)
    keyboards = discover_keyboards(runner)
    selected = _selected_keyboard(policy, keyboards)
    if selected != policy.get("selectedKeyboard"):
        policy["selectedKeyboard"] = selected
        save_policy(policy, path)
    shortcut = _shortcut_mode(runner, str(policy.get("shortcutMode") or "follow"))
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
        "policyPath": _limited_text(str(path or policy_path()), "policy path", MAX_PATH_CHARS),
        "inputConfigPath": _limited_text(str(input_config_path()), "input config path", MAX_PATH_CHARS),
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
    application = _limited_text(application, "application name")
    window_class = _limited_text(window_class, "window class")
    layout_id = _limited_text(layout_id, "layout identifier")
    keyboard = _limited_text(keyboard, "keyboard identifier")
    identifier = _limited_text(identifier, "rule identifier")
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
    window_class = _limited_text(window_class, "window class")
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
    window_class = _limited_text(
        payload.get("class") or payload.get("initialClass") or "",
        "active window class",
    ) if isinstance(payload, dict) else ""
    return focus_update(window_class, runner, path)


def doctor(runner: Runner = default_runner, path: Path | None = None) -> dict[str, Any]:
    payload = snapshot(runner, path)
    return {
        "ok": True,
        "hyprland": True,
        "keyboards": len(payload["keyboards"]),
        "policyPath": payload["policyPath"],
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="keyboard-layout-switcher")
    parser.add_argument("--quiet", action="store_true")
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


def encode_response(payload: dict[str, Any], exit_code: int) -> tuple[bytes, int]:
    encoded = (json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8")
    if len(encoded) <= MAX_RESPONSE_BYTES:
        return encoded, exit_code
    fallback = KeyboardLayoutSwitcherError(
        "response-too-large",
        "Keyboard Layout Switcher produced too much data",
    ).payload()
    return (json.dumps(fallback, separators=(",", ":")) + "\n").encode("utf-8"), 1


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        payload = dispatch(args)
        encoded, exit_code = encode_response(payload, 0)
    except KeyboardLayoutSwitcherError as error:
        encoded, exit_code = encode_response(error.payload(), 1)
    except Exception as error:  # pragma: no cover - last-resort CLI boundary
        payload = KeyboardLayoutSwitcherError(
            "unexpected-error", "Keyboard Layout Switcher failed", str(error)
        ).payload()
        encoded, exit_code = encode_response(payload, 1)
    if not args.quiet:
        try:
            sys.stdout.buffer.write(encoded)
        except BrokenPipeError:
            return 1
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
