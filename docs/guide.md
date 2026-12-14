# Phone Pad: use your iPhone as a Nintendo Switch controller

Open a link on your iPhone, add it to your Home Screen, and the phone becomes a
full controller: two sticks, D-pad, ABXY, L/R/ZL/ZR, +/−, Home and Capture,
with multi-touch and haptic taps.

The bridge's own Bluetooth poses as the controller, on a Mac or on Linux:

```
 iPhone ──Wi-Fi──▶ Mac or Pi (bridge) ──Bluetooth──▶ Switch
                    poses as a Pro Controller
```

(If Bluetooth won't work for you, a $6 Pico W board in the Switch dock can play
the controller instead, wired: see [firmware/README.md](../firmware/README.md).)

## Why a bridge is needed

An iPhone can't talk to a Switch as a controller by itself. The Switch only
pairs with controllers over Bluetooth Classic, and iOS doesn't let apps (or web
pages) act as Bluetooth controllers. No App Store app does this, and no web
link can do it either. The Android app *JoyCon Droid* works only because
Android allows it.

So the phone runs the controller screen and sends your touches over Wi-Fi to a
bridge, which hands them to the Switch:

- **A. On a Mac (experimental).** The Mac's own Bluetooth poses as a Pro
  Controller through Apple's IOBluetooth framework, the approach of
  [joycontrol-macos](https://github.com/joeyj/joycontrol-macos), speaking the
  controller protocol from NUXBT. No extra hardware, no sudo. macOS doesn't let
  apps change how the Mac identifies itself over Bluetooth (it stays a
  "computer"), so whether a given Switch accepts it is still being tested.
- **B. On Linux.** A Raspberry Pi with Bluetooth (3B+, 4, 5,
  Zero 2 W) or a Linux PC with Bluetooth, running **Python 3.11 or newer**,
  uses [NUXBT](https://github.com/hannahbee91/nuxbt) (the maintained fork of
  NXBT, built on the earlier *joycontrol* research) to appear to the Switch as a
  real wireless controller. Raspberry Pi OS Bookworm, Debian 12 and Ubuntu 24.04
  have a new enough Python; on Ubuntu 22.04 the setup script installs `python3.11`.

The iPhone and the bridge must be on the same Wi-Fi.

## Start it

**A. On a Mac:** run `./start.sh`. The first run installs the Python packages
(no password) and builds **Connect Anything.app** into `~/Applications`. From
then on, open it like any app (Spotlight, Launchpad, or keep it in the Dock): it
runs the bridge and shows the dashboard in its own window, and quitting the app
stops the bridge. The app runs this project folder, so if you move the folder,
run `./start.sh` again to update it. (`./start.sh --browser` uses the browser
instead; the bridge's output goes to `~/Library/Logs/Connect Anything.log`.)

The first time, macOS asks to let Connect Anything use Bluetooth: allow it. Then, to pair:

1. Keep **System Settings → Bluetooth** open on the Mac (the bridge opens it). The
   Mac can only be found while it's open.
2. On the Switch: **Controllers → Change Grip/Order**.
3. If the Mac asks to connect, click **Connect**. The dashboard turns green.

After that it reconnects by itself. If pairing doesn't work, try renaming the Mac
to `Pro Controller` (System Settings → General → About → Name; rename it back after),
and send the log from the dashboard's Details panel.

**B. On a Pi (or Linux PC):**

```bash
git clone <this folder> phone-pad   # or copy the folder over
cd phone-pad
./start.sh
```

That's it. The first run installs everything (a few minutes). After that,
`./start.sh` asks for your password once (Bluetooth needs it), starts the
bridge and opens the **bridge dashboard** in a browser. On a Pi with a desktop
there's also a **Phone Pad** icon in the Games menu.

To have it start by itself every time the Pi boots:

```bash
./start.sh --service
```

**No board yet?** `./start.sh --dry-run` runs everything in test mode on any
computer: no Switch, but you can try the phone controller and the dashboard.

## The bridge dashboard

Open `http://<pi-address>:8080/bridge` from any browser on your Wi-Fi: the
Pi's own screen, a laptop, or the phone (Settings → Bridge dashboard). The
terminal prints the exact link. The dashboard shows:

- whether the Switch is connected, with pairing steps when it's waiting
- a QR code that opens the controller on your iPhone
- which phone is connected, and its latency
- a live picture of the controller that lights up as you press buttons
- the controller type (Pro Controller, Left or Right Joy-Con), a button to pair
  with a new Switch, and a restart button
- the bridge's log, under **Details**

Changing the controller type restarts the bridge (about 10 seconds); the phone
reconnects by itself and the choice is remembered.

## Pair with the Switch (first time only)

1. On the Switch: **Controllers → Change Grip/Order**, and leave that screen open.
2. Start the bridge. It shows up as a Pro Controller within ~10 seconds.
3. Later runs reconnect to that Switch automatically (the Switch just has to be
   on, not on the Change Grip/Order screen). Use `--pair` to pair from scratch.

## Get it on your iPhone

1. Scan the QR code with the Camera, or type the link into Safari.
2. Tap **Share → Add to Home Screen**. It now opens full screen like an app.
3. Turn the phone sideways. The dot in the middle turns green when the Switch
   is connected.

**Settings** (middle of the screen): the layout, haptic taps, stick dead zone,
and swapping A/B and X/Y.

**Two layouts.** *Full controller* has every button. *One Joy-Con* is bigger
and simpler: one stick that appears wherever your thumb lands, A B X Y, R and
ZR, + and Home. Pick it in Settings.

## PS5 and Xbox controllers (Mac)

A DualSense (PS5), DualShock 4 (PS4) or Xbox controller paired with the Mac
plays the Switch too, through the same connection as the phone. Pair it in
**System Settings → Bluetooth**:

- **PS5 / PS4:** hold **Create** (Share) and the **PS** button until the light flashes.
- **Xbox:** hold the small **pair** button on top until the logo flashes fast.

It shows up under **Game controllers** on the dashboard. Every connected
controller and the phone drive the same Switch controller at once (one Switch
player). By default the buttons match by position, as on a Switch Pro
Controller: the bottom button (✕ / Xbox A) is Switch B. Choose *Match
letters* on the dashboard to make Xbox A Switch A instead.

| PS / Xbox | Switch |
|---|---|
| L1 L2 R1 R2 / LB LT RB RT | L ZL R ZR |
| Options / Menu, Create / View | +, − |
| PS / Xbox button | Home |
| Touchpad click / Share (Xbox Series) | Capture |

How it works and what's still to test: [docs/gamepad-plan.md](gamepad-plan.md).

## Any other device: Connect Anything

Any other gamepad, remote or Bluetooth gadget can play too, on a Mac or on Linux. Pair it with
the computer (or plug it in by USB), then on the dashboard's **Connect anything** card:

1. Pick the device. Its raw input shows live as you press things.
2. Click **Set up** and follow the steps: "push the left stick left", "press what should be
   A", and so on. **Skip** what it doesn't have; **Save** any time.
3. It now plays alongside the phone, and it's remembered next time. **Turn off** or **Forget**
   it from the same card.

On Linux with NUXBT, Bluetooth input is off on that machine, so plug devices in by USB. On a
Mac, keyboards need Input Monitoring permission. How it works:
[connect-anything.md](connect-anything.md).

## Options

Most people never need these: the dashboard covers them. `./start.sh` passes
any of these options through to the bridge.

| Command | What it does |
|---|---|
| `server.py` | Pro Controller (recommended: works in every game) |
| `server.py --type left` / `--type right` | A single sideways Joy-Con (adds SL/SR) |
| `server.py --pair` | Ignore saved Switches and pair again |
| `server.py --port 9000` | Use another port |
| `server.py --backend macbt` | The Mac's Bluetooth (default on macOS) |
| `server.py --backend board` | Use the Pico W board (default on Linux without NUXBT) |
| `server.py --board 192.168.1.50` | The board's address, if `onemorecontroller.local` doesn't resolve |
| `server.py --dry-run` | No Switch needed: logs your presses. Works on a Mac too, for testing the phone page |

## Good to know

- **Safety:** if the phone drops off Wi-Fi or you leave the app, every button
  and stick is released within half a second, so nothing gets stuck held down.
- **Game controllers** are released the moment they disconnect or turn off.
- **One phone at a time.** If a second phone opens the link, it takes over.
- **Latency** is shown under the status dot (phone ↔ bridge round trip).
  Expect it to be playable for most games, though less precise than a real
  controller for fast action and rhythm games.
- **Not included:** motion controls (iOS only gives web pages motion data over
  HTTPS), rumble, NFC/amiibo and IR.
- **Switch 2:** NUXBT doesn't support Switch 2 yet (auto-reconnect in
  particular). Original Switch / Lite / OLED are the target.
- **Anyone on your Wi-Fi** can open the controller and the dashboard, the same
  as before: keep the bridge on a home network you trust.
- The bridge's Pi can't use Bluetooth keyboards or mice while the bridge has
  Bluetooth in controller mode. Stop the bridge and reboot to get them back (the
  bridge switches Bluetooth back to controller mode each time it starts).

## Files

- `start.sh`: one command to install (first time) and start everything
- `app/`: the macOS app (`main.m`, a native window around the dashboard), its icon, and `build.sh`
- `bridge/gamepads.py`: PS5/Xbox controllers on the Mac (Apple's GameController framework)
- `bridge/devices.py`: Connect Anything: any other input device, with the setup wizard
- `bridge/macbt.py`: the Mac Bluetooth backend; `bridge/switchproto/`: the controller protocol (from NUXBT, MIT)
- `firmware/circuitpython/`: the optional board's firmware (copy onto a Pico W)
- `web/index.html`: the phone controller (one file, no build step)
- `web/bridge.html`: the bridge dashboard
- `web/theme.css`: colors and controls shared by both pages
- `bridge/server.py`: serves the page and relays input to NUXBT
- `setup-pi.sh`: one-time install for Raspberry Pi / Debian / Ubuntu
