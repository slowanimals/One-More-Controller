# Ideas (not built yet)

Notes from 2026-12-12. Nothing here is implemented; it's a record to plan from.

## 1. Rename: "Connect Anything" → "One More Controller"

Places to change when we do it: dashboard heading and `<title>` (`web/bridge.html`),
controller `<title>` and Home Screen name (`web/index.html`, `web/manifest.json`), and
probably the README, the terminal banner in `bridge/server.py`, the desktop shortcut in
`setup-pi.sh` and the systemd service name. Phones that already added the controller to the
Home Screen keep the old name until it's re-added.

## 2. Run the bridge on a Mac (and any Unix)

**Built (2026-12-12):** the Mac's own Bluetooth as the controller (`bridge/macbt.py`,
experimental, untested with a Switch). Checked on macOS 15.7: publishing the
gamepad record and listening on PSM 17/19 work; raw HCI writes (class of device,
name) are silently ignored. The Pico W board (`firmware/`) stays as a wired fallback.

The bridge has two halves:

- **Everything but Bluetooth to the Switch**: the web server, controller page, dashboard and
  input handling. This already runs on macOS (test mode) and any Unix with Python 3.
- **Pretending to be a Switch controller**: NUXBT, which needs Linux and BlueZ. This is the
  part a Mac can't do as is.

Why a Mac can't do the Bluetooth part directly: the Switch only pairs with controllers over
Bluetooth Classic HID. To pose as one, a computer has to set its Bluetooth device class to
"gamepad", publish a HID service record, and accept connections on the two HID channels
(L2CAP PSM 0x11 and 0x13). On macOS the system Bluetooth daemon owns those channels for real
keyboards and mice, and apps can't take them over. Apple's public frameworks (IOBluetooth,
CoreBluetooth) don't offer a "be a HID device" role. I know of no project that does it on a Mac.
Worth one quick experiment on your Mac, but expect a no.

Ways around it, best first:

| Option | How it works | Cost | Notes |
|---|---|---|---|
| **A. Microcontroller does the Switch part** | The Mac runs the server; a small board plugged into the Mac by USB (or on Wi-Fi) receives the input and acts as the controller. | ~$6–10 | Wireless: a **Raspberry Pi Pico W** or an original **ESP32** (both do Bluetooth Classic; ESP32-S3/C3 do not). Wired: a Pico in the Switch dock's USB port as a wired Pro Controller, which also avoids Bluetooth lag. Open-source gamepad firmware (e.g. GP2040-CE) already speaks to the Switch over USB. |
| **B. Linux VM on the Mac** | UTM or Parallels runs Linux; a USB Bluetooth dongle is passed through to it; the current bridge runs unchanged. | dongle ~$10–15 | No new code, but heavier, and USB passthrough of Bluetooth dongles can be flaky. |
| **C. Keep a Pi** | Today's setup. | – | Simplest, but not on the Mac. |

The code change either way: make the output a **pluggable backend** (`nuxbt` today, then
`usb-serial` for a board, still `dry-run` for testing), chosen in the dashboard.

What would help from you (no repo access needed; Apple's Bluetooth headers are public):
- your Mac model and macOS version;
- whether you have, or would buy, a Pico W, an ESP32 or a USB Bluetooth dongle;
- whether wired (the Switch dock) is OK, or it has to be wireless.

## 3. Use any Bluetooth device as the controller

**Built (2026-12-12), with item 4's wizard:** PS5/PS4/Xbox on a Mac with no setup
([gamepad-plan.md](gamepad-plan.md)); every other device through a dashboard wizard
([connect-anything.md](connect-anything.md)). The wizard learns from raw values, so the SDL
database isn't needed.

Idea: pair any controller with the bridge (DualSense, Xbox, 8BitDo, a keyboard, a Wii Remote,
some odd Bluetooth gadget) and the bridge turns it into a Switch controller. The phone becomes
just one more input source.

```
 inputs                         bridge                        output
 phone (Wi-Fi)   ─┐
 DualSense (BT)  ─┤──▶ mapping (known profile or ──▶ virtual Switch ──▶ NUXBT / board ──▶ Switch
 Xbox (BT)       ─┤    your calibration)            controller(s)
 anything else   ─┘
```

**Known controllers.** Most gamepads are already mapped in the community SDL controller
database (hundreds of models, matched by vendor and product ID), so DualSense, Xbox, 8BitDo
and so on would work with no setup. A DualSense's motion sensor could even feed Switch motion
controls later.

**Anything else: calibration in the dashboard.** A "Devices" page lists connected devices with
their raw input live. For an unknown device a short wizard asks: "Press what should be A",
"Move what should be the left stick left, then up", and so on. Any step can be skipped. It
measures each axis's range and center, sets dead zones, lets you test, and saves a profile per
device so it's remembered.

**How it reads devices.**
- Linux: everything shows up as an input device (`evdev`); Python reads it directly.
- Mac: Apple's GameController framework already supports DualSense, Xbox and Switch Pro
  controllers; other devices go through the HID layer (`hidapi`). SDL covers both on either OS.

**Catch on a Pi: one Bluetooth radio can't do both jobs.** NUXBT turns off the Pi's
Bluetooth input support (that's why the Pi can't use Bluetooth keyboards while set up). So
controllers would connect to a second Bluetooth adapter (a USB dongle), or by USB cable. On a
Mac with option A this goes away: the Mac's Bluetooth takes the controllers and the board talks
to the Switch.

**Several controllers at once** could become several Switch players (NUXBT can run more than
one controller), which would make this a local-multiplayer hub.

## Suggested order

1. Rename (small).
2. Pluggable output backend + the microcontroller backend: unlocks the Mac.
3. Input sources + known-controller profiles (SDL database).
4. Calibration wizard for unknown devices.
5. Several players.
