# "One Joy-Con" layout: plan

Status: **built** from v2 (v1 → self-review → v2). The revision log is at the bottom.

## Goal

A second, simpler layout for the phone controller, for players who find the full
two-stick gamepad hard to use: **one stick, A B X Y, R and ZR, + and Home**, all big.
The full layout stays the default; you switch in Settings.

## What the research says

| Finding | Source | What we do |
|---|---|---|
| A thumbstick that appears **where the thumb lands** is better on touch than a fixed one | Apple HIG, Game controls | Floating stick: touch anywhere in the left half and the stick centers under your thumb |
| Put the most-used controls where thumbs rest comfortably | Xbox Touch Adaptation Kit designer's guide | Stick in the left thumb zone; A B X Y in the right thumb zone; triggers top right, where a finger reaches up |
| Touch targets about **15 mm** on phones, well spaced | Xbox Accessibility Guideline 107 (via Unity) and Game Accessibility Guidelines | A B X Y about 15–16 mm (~96 px on iPhone); triggers at least as tall; gaps between buttons |
| Frequently used controls at least 44 pt, less important ones 28 pt | Apple HIG | + and Home are 64 px; Settings stays small |
| Offer a simpler control scheme with fewer inputs | Game Accessibility Guidelines, XAG 107 | This layout: 8 inputs instead of 20 |
| Offer presets, let players adjust | XAG 107 | Two presets (Full, One Joy-Con) in Settings; the dead zone and A/B swap settings apply to both |

## Layout (phone in landscape)

```
┌────────────────────────────────────────────────────────────┐
│                                   ┌───────┐ ┌──────────┐   │
│                                   │   R   │ │    ZR    │   │
│      touch anywhere here          └───────┘ └──────────┘   │
│                            ( + )        ( X )              │
│          ◯  stick                    ( Y )   ( A )         │
│     (shows where it rests) ( ⌂ )        ( B )              │
│                                                            │
│                        ● Switch connected   [Settings]     │
└────────────────────────────────────────────────────────────┘
   left ~45%: stick zone    middle: + Home     right: triggers + A B X Y
```

- **Stick:** the whole left zone is touchable. On touch, the stick's base jumps to the thumb
  (kept inside the zone) so the first touch always reads as centered. On release it glides back
  to its resting spot. A faint caption, "Touch anywhere to move", shows when idle.
- **A B X Y:** a diamond sized from its slot (container units, as in the full layout), capped so
  each button is about 15 mm. Letters are bigger.
- **R and ZR:** two wide buttons across the top right. ZR sits on the outside edge, like the
  full layout.
- **+ and Home:** big round buttons in the middle column. Home keeps its blue icon.
- **Status pill and Settings:** at the bottom of the middle column, the same elements as the full
  layout (moved between layouts, not duplicated).

## What each button sends

The layout works with whatever controller type the bridge emulates:

| Bridge type | Stick | A B X Y | R / ZR | + | Home |
|---|---|---|---|---|---|
| Pro Controller (default) | left stick | A B X Y | R / ZR | + | Home |
| Right Joy-Con | right stick | A B X Y | R / ZR | + | Home |
| Left Joy-Con | left stick | D-pad → / ↓ / ↑ / ← | L / ZL | − | Capture |

"Swap A/B and X/Y" applies here too.

## Build

1. Markup: a `#simple` section next to `#pad`; `body.simple` shows one and hides the other.
2. Settings: a "Layout" choice (Full / One Joy-Con) at the top of the sheet, saved with the other
   settings in `localStorage`.
3. Input: the same pointer engine (multi-touch, sliding between buttons, minimum hold time,
   release on blur). Listeners attach to both layouts. The stick zone gets a `data-float` flag
   that moves the base to the thumb.
4. Mapping: `data-b` and the stick are set from the table above when the bridge reports its type;
   the A/B swap runs on top.
5. Haptics: iPhone tap overlays on every button in both layouts; Android vibrates on press as now.
6. Switching layouts releases everything first, so nothing is left held.

## Checks

- Screenshots at 844×390 (iPhone 14/15/16) and 667×375 (iPhone SE), and with 80 px taken away to
  stand in for Safari's toolbars.
- Simulated presses: A, ZR and Home light up and send; the stick centers under the touch and reads
  0,0 on first touch; dragging right gives +x.
- Switching layouts mid-press releases everything.
- A/B swap and the Left Joy-Con mapping change the sent names.

## Revision log

- **v1 → v2:**
  - v1 duplicated the status pill and Settings button in the new layout, which would have meant
    two sets of IDs and handlers. They now move between layouts instead.
  - v1 had a fixed stick. The research (Apple HIG) favors a floating one, which also removes the
    need to aim, so the stick now floats.
  - v1 ignored the bridge's Joy-Con modes; the mapping table above covers them.
  - v1 put ZR inside R; it now matches the full layout (ZR outside).
  - Added the "touch anywhere" caption so the floating stick can be discovered.
