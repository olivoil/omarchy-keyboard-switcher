---
name: Keyboard Layout Switcher
description: A focused Omarchy panel for keyboard layouts and application rules.
---

# Design system

Keyboard Layout Switcher follows the Omarchy Quattro shell. It uses shell typography, spacing,
buttons, dividers, colors, and the standard `KeyboardPanel` popout. The approved
interaction direction lives in `docs/mockups/keyboard-policy.html`.

## Panel structure

1. Current layout and selected keyboard.
2. Keyboard picker, shown only when several typing keyboards are connected.
3. Layouts configured for the selected keyboard. Clicking a row switches to
   it; the pencil remains a separate edit action. **Add** opens Hyprland's input
   configuration in the standard Omarchy editor.
4. Focus-based application rules with explicit keyboard targets.
5. Super shortcuts: let them follow the typing layout or stay in the first
   configured layout's positions.

## Rhythm

- Panel content uses generous outer padding while keeping rows compact.
- A divider is followed by a clear section inset before its heading; headings
  then sit closer to the content they introduce.
- Use a 12/6/2 rhythm: twelve units between sections, six between a section
  heading and its control, and two between a label and supporting text.
- Treat each list as one section control. Rows and their separators stay flush
  inside that list instead of inheriting the heading-to-control gap.
- Every home section uses the same fixed-height heading row. Trailing controls
  such as **Add** must not alter the title's vertical position.
- Layout rows use separators between siblings. Application rules rely on
  spacing and alignment instead of row separators.
- Layout and application-rule lists share the same one-unit inter-item gap.
- The current-layout badge is centered against the complete hero, not its title
  line.

## Targeting

- Manual switching always affects the keyboard named by the picker.
- The hero or keyboard picker identifies the target. Do not repeat it in the
  layout heading.
- Application rules own a separate keyboard target.
- Applying to every connected keyboard is an explicit opt-in.
- A disconnected target remains visible and inactive. It is never retargeted.

## Scale

- With one keyboard, hide the picker.
- With several keyboards, use one compact picker rather than horizontal tabs.
- Search keyboard lists after five devices and layout lists after six layouts.
- Keep long lists within a bounded scrolling region.
- The bar shows the primary keyboard's brief plus the number of keyboards that
  differ, for example `DH +2`. Its tooltip names every connected keyboard.

## States

- The current layout row uses the selected fill. Other rows use the standard
  hover state to show that the whole row is clickable.
- Application-rule creation lives in the section header. The empty state is one
  quiet explanatory sentence; populated lists do not repeat the add action.
- The bar button uses its standard active underline while the panel is open.
- Busy, disconnected, invalid-rule, and command failures are shown inline.
- Successful configuration is implicit. Do not reserve a footer or hero action
  for passive configuration details; show only actionable failures.
- Successful actions and background refreshes do not add transient rows or
  resize the panel. Only actionable errors appear inline.
- Layout and policy files open through `omarchy-launch-config-editor`.

## Voice

Use short, literal labels: **Keyboard to change**, **Layouts**, **Application
rules**, **Super shortcuts**, **Typing layout**, and the actual base layout
name. Explain shortcut behavior with a concrete Super+S example. Avoid claims
about performance, intelligence, or automation.

The main Super-shortcut preference is one lightweight, borderless setting row
with a labeled toggle. It uses whitespace and type hierarchy at rest, with a
subtle hover fill only when interactive. Application rules use a dropdown
because they add a third option, inheriting the main setting.
