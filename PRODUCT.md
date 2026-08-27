# Product definition

Keyboard Layout Switcher is an Omarchy keyboard-layout panel for people who use more than one
XKB layout or physical keyboard. It replaces the first-party layout badge with
a direct layout picker, explicit per-keyboard targeting, application rules, and
control over how Hyprland resolves shortcuts.

## Principles

1. Treat Hyprland and the user's XKB configuration as the source of truth.
2. Switch only the keyboard the user explicitly selected.
3. Show only layouts already configured for that keyboard.
4. Never remap a firmware-managed keyboard unless the user configured it to be
   remapped by Hyprland.
5. Keep application rules focus-based and restore the previous layout on leave.
6. Store only Keyboard Layout Switcher policy and remembered runtime state.
7. Never request authentication or install system components.
8. Make configuration files easy to open in the user's normal Omarchy editor.

## Scope

Keyboard Layout Switcher discovers connected typing keyboards, reads their configured XKB
groups, switches a selected device, applies focus-based application rules, and
controls Hyprland's shortcut-resolution preference.

Layout definitions remain in the user's Hyprland and XKB configuration. Keyboard Layout Switcher
does not provide a graphical key-mapping editor, generate XKB symbols, manage
macros or firmware, or run a privileged keyboard service.

## Register

product
