# Connect Anything: any input device as a Switch controller

Items 3 and 4 of [ideas.md](ideas.md). PS5, PS4 and Xbox pads already play with no setup
through Apple's GameController framework ([gamepad-plan.md](gamepad-plan.md)). This covers
everything else: a cheap Bluetooth gamepad, an 8BitDo in a mode macOS doesn't know, a TV
remote, a selfie shutter, or (on Linux) a keyboard.

```
 any HID device ──BT/USB──▶ bridge: reader ─▶ wizard-learned mapping ─▶ Relay (dev:<id>) ─▶ Switch
```

## How it reads devices (`bridge/devices.py`)

| | Reader | A device becomes |
|---|---|---|
| macOS | `hidapi`: raw HID input reports | one control per report byte, read both unsigned and signed (`3`, `s3`; `r1.3` when the device numbers its reports) |
| Linux | `evdev` | one control per key (`key:304`) and per axis (`abs:0`), with their real names and ranges |

Only devices in use are opened: ones with a saved mapping that's turned on, the one the
dashboard is showing, and the one being set up. The list is rescanned every 2 seconds.
On macOS the list skips vendor-specific collections and the built-in keyboard and trackpad.

## The wizard

No device table: the wizard learns from what changes. It samples the resting values for a
second, then walks 22 steps (left stick left and up, A B X Y, the D-pad, L R ZL ZR, + −, Home,
Capture, the right stick, stick clicks). Any step can be skipped, and **Save** keeps what's
learned so far.

Each step waits for everything to be let go, watches for a control to leave its resting
range, tracks how far it goes, and learns it **when it's released**. Then it picks:

- **Hat switch** (common for D-pads): a byte, or its low nibble, that rests at 8 or 15 and reads
  0–7. Diagonals press both directions.
- **Bit**: one bit flipping in a byte that sits still at rest. The first to move wins, so a
  trigger that sends both a bit and an analog value learns the bit.
- **evdev key**.
- **Threshold**, halfway between rest and the furthest point: triggers, hat axes, anything analog.
- **Stick axis**: the control that moved furthest relative to its range, with its resting
  centre and the measured end. The other side is assumed to mirror it.

A few rules keep raw bytes honest:

- A byte read the wrong way round (a signed stick read unsigned) jumps between 0 and 255 at
  rest, so that reading is ignored. When both readings are clean, the one whose resting value
  isn't at the end of the range wins, since sticks rest in the middle.
- A byte counts as analog only if it takes many values *and* moves in small steps. A byte of
  buttons plus a hat also takes many values, but in jumps.
- A control that settles away from its rest for 4 seconds (a stick that rests off-centre)
  gets a new rest, so a step never waits forever.

Mappings are saved per device model (vendor, product and name) in `bridge/devices.json`.
Mapped devices then play like the phone: as their own Relay source, merged with the others,
with a 0.2 s heartbeat so a held button isn't released by the Relay's 0.5 s staleness rule.

## Limits and what to test with real devices

- Tested with simulated devices only (unsigned and signed sticks, with and without noise, a
  hat d-pad, bit buttons, analog triggers, and an evdev pad). Needs a run with real hardware.
- **macOS keyboards** need Input Monitoring permission, and their reports may stay empty
  without it. Keyboards and mice are listed last.
- **Linux with NUXBT** turns off BlueZ's input plugin, so Bluetooth devices can't connect to
  that machine: use USB, or the board backend with the plugin turned back on. Reading
  `/dev/input` needs root or the `input` group (the bridge already runs as root with NUXBT).
- Sticks packed as 12-bit fields across bytes map at reduced precision (the byte with the top
  bits), or not at all if no single byte holds them.
- Rumble, motion and several players are out of scope, as for game controllers.
