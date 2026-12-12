# Plan: PS5 and Xbox controllers as input (Mac)

Goal: a DualSense (PS5), DualShock 4 (PS4) or Xbox controller paired with the Mac plays the
Switch, through the same output the phone uses (Mac Bluetooth, NUXBT or the board).

```
 DualSense / Xbox ──Bluetooth or USB──▶ Mac ──(macbt / board)──▶ Switch
 iPhone ──────────────Wi-Fi──────────▶ Mac ─┘   same output, inputs merged
```

Item 3 of [ideas.md](ideas.md), for the two controllers people actually own. Several
players (item 5) is out of scope here, but the design keeps one input stream per controller so
it can be added later.

## Research: how to read controllers on a Mac

| Option | What it is | Verdict |
|---|---|---|
| **Apple GameController framework** (via `pyobjc-framework-GameController`) | Apple's own driver layer. Supports DualSense, DualShock 4, Xbox One/Series (Bluetooth and, since macOS 15, wired), Switch Pro, MFi. Apple handles pairing, and every pad shows the same `GCExtendedGamepad` profile. | **Chosen.** First-class support for exactly these pads, no compiled dependency, and the bridge already uses PyObjC. |
| SDL2/SDL3 (pygame-ce, PySDL3) | Cross-platform. On macOS it reads these same pads *through* GameController (its "MFi" driver), plus its own HIDAPI drivers. | It adds a large dependency and still sits on GameController, with one more layer of threading rules on top. PySDL3 is still beta and downloads its binaries on first run. Worth it later for generic pads and Linux. |
| hidapi / raw IOHIDManager | Parse each pad's HID reports yourself. | Every pad needs its own parser (DualSense Bluetooth reports differ from USB ones), and macOS 14's HID emulation layer creates duplicate synthetic devices. Too much code for no gain. |

Findings that shape the design:

1. **Background input is off by default.** Since macOS 11.3, GameController only delivers
   input to the frontmost app unless `GCController.shouldMonitorBackgroundEvents` is set. The
   bridge is never frontmost (the user is looking at the TV), so it must set this. SDL does the
   same through `SDL_HINT_JOYSTICK_ALLOW_BACKGROUND_EVENTS`.
2. **macOS 15.4 broke background input** (it reported `false` right after being set to `true`).
   Apple fixed it in 15.5. The helper logs a warning on 15.4.x.
3. **Connect and disconnect notifications and value updates arrive on the main thread's run
   loop.** The bridge's main thread is busy with asyncio (aiohttp), so the reader can't share the
   bridge process's main thread.
4. **The Home (PS/Xbox) button and Share/Create are system gestures on macOS** (Home opens
   Launchpad, Share takes a screenshot). Each button's `preferredSystemGestureState` can be set to
   disabled so the press reaches us instead.
5. **The button letters don't match the Switch.** GameController names the buttons by
   position: `buttonA` is always the bottom one (Cross on PlayStation). Adapters such as
   8BitDo's map by position by default (bottom → Switch B), and Switch players expect that.
   Mapping by letter (Xbox A → Switch A) is the other common option.

## Design (v3, what is built)

**`bridge/gamepads.py` has two halves.**

- **Helper process** (`python gamepads.py --helper`, macOS only). Its main thread runs the
  Cocoa run loop. It turns on background monitoring, listens for connect and disconnect, sets the
  pad's player light, disables system gestures on Home/Share/Options, and on each value change
  prints one JSON line with the raw positional state:
  `{"pad": 1, "s": {"b": ["south", "lb", …], "lt": 0.0, "rt": 0.9, "ls": [x, y], "rs": [x, y]}}`.
  A 5 Hz heartbeat resends unchanged states. It exits when stdin closes, so it can never outlive
  the bridge.
- **`Gamepads` class in the bridge.** It starts the helper, reads its lines on a thread, and maps
  raw → Switch state (layout, trigger threshold, radial dead zone, scaling to −100…100). It
  feeds each pad to the Relay as its own source (`pad1`, `pad2`, …) and restarts the helper with
  backoff if it dies.

**Relay: one state per source, merged.** The phone and each pad are separate sources, each
with its own staleness timer (released after 0.5 s of silence, as now). The output is the union
of buttons, and each stick comes from whichever source pushes it furthest. Everyone in the room
controls the one Switch controller, and nothing gets stuck when one source drops.

**Mapping (default: by position)**

| GameController | Switch, by position (default) | Switch, by letter |
|---|---|---|
| south (A / ✕) | B | A |
| east (B / ○) | A | B |
| west (X / □) | Y | X |
| north (Y / △) | X | Y |
| LB / L1, RB / R1 | L, R | L, R |
| LT / L2, RT / R2 (> 0.35) | ZL, ZR | ZL, ZR |
| L3, R3 | left/right stick click | same |
| Menu / Options | + | + |
| View / Create | − | − |
| Xbox / PS | Home | Home |
| Share (Xbox Series), touchpad click (DualSense, DS4) | Capture | Capture |
| D-pad, sticks | D-pad, sticks (10 % radial dead zone) | same |

**Dashboard.** A "Game controllers" card lists connected pads by name, lights up while a pad is
sending, and has a Position / Letters layout switch (saved to `settings.json`, applied
immediately without a restart). With no pad connected it shows how to pair a DualSense or Xbox
controller.

## Iterations

- **v1:** read GameController in a thread inside the bridge. Rejected because of finding 3:
  the notifications need the main run loop, which asyncio owns. Moving aiohttp off the main
  thread would touch every backend.
- **v1 → v2:** moved the reader into a child process. Its main thread is free for the run loop,
  a crash in Apple's framework can't take the Switch link down, and it inherits the app's
  Bluetooth permission (the app is the responsible process). The cost is a pipe hop, about 0.1 ms.
- **v2 → v3:**
  - Moved the mapping from the helper to the bridge, so changing the layout needs no helper
    restart and the helper stays a dumb sensor.
  - Changed one active input to merged sources. "Last touched wins" made a resting phone fight a
    pad, and per-source staleness keeps releases correct.
  - Added gesture suppression (finding 4). Without it, pressing Home opened Launchpad on the Mac.
  - Added the 15.4 warning (finding 2).

## Risks and what to test with real pads

- **GameController in a process that isn't an app.** Background monitoring should make focus
  irrelevant. If presses don't arrive, fall back to reading pads in `app/main.m`, which is a real
  app, and sending them to the bridge over the same WebSocket the phone uses.
- **Latency of an Xbox pad on the Mac's Bluetooth while the Mac's Bluetooth is also the Switch
  link (macbt).** Measure it. If it's bad, use a wired pad or the board backend.
- **Gesture suppression may only apply to a foreground app.** If Home still opens Launchpad,
  turn off the system shortcut in System Settings → Game Controllers.

## Later

Rumble passthrough (the Switch sends vibration; GameController has `haptics`), Linux via
`evdev`, generic pads via SDL's mapping database, and one Switch player per pad (ideas.md
item 5).
