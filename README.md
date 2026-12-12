# Phone Pad: use your iPhone as a Nintendo Switch controller

Open a link on your iPhone, add it to your Home Screen, and the phone becomes a
full controller: two sticks, D-pad, ABXY, L/R/ZL/ZR, +/−, Home, Capture and
stick clicks, with multi-touch and haptic taps.

```
 iPhone (web app) ──Wi-Fi──▶ bridge (Raspberry Pi / Linux PC) ──Bluetooth──▶ Switch
                                 pretends to be a Pro Controller or Joy-Con
```

## Why a bridge is needed

An iPhone can't talk to a Switch as a controller by itself. The Switch only
pairs with controllers over Bluetooth Classic, and iOS doesn't let apps (or web
pages) act as Bluetooth controllers. No App Store app does this, and no web
link can do it either. The Android app *JoyCon Droid* works only because
Android allows it.

So the phone runs the controller screen and sends your touches over Wi-Fi to a
small Linux machine. That machine uses [NUXBT](https://github.com/hannahbee91/nuxbt)
(the maintained fork of NXBT, built on the earlier *joycontrol* research) to
appear to the Switch as a real wireless controller.

**What you need:** any Raspberry Pi with Bluetooth (3B+, 4, 5, Zero 2 W) or a
Linux PC/laptop with Bluetooth, running **Python 3.11 or newer** (NUXBT
requires it: Raspberry Pi OS Bookworm, Debian 12 and Ubuntu 24.04 have it;
on Ubuntu 22.04 the setup script installs `python3.11` for you). The iPhone
and bridge must be on the same Wi-Fi.

## Setup (once)

On the Pi:

```bash
git clone <this folder> phone-pad   # or copy the folder over
cd phone-pad
./setup-pi.sh --service             # --service = start automatically at boot
```

Without `--service`, start it yourself:

```bash
sudo .venv/bin/python bridge/server.py
```

The bridge prints a link and a QR code like `http://192.168.1.42:8080`.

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

**Settings** (middle of the screen): haptic taps (iOS 18+), stick dead zone, and
swapping A/B and X/Y.

## Options

| Command | What it does |
|---|---|
| `server.py` | Pro Controller (recommended: works in every game) |
| `server.py --type left` / `--type right` | A single sideways Joy-Con (adds SL/SR) |
| `server.py --pair` | Ignore saved Switches and pair again |
| `server.py --port 9000` | Use another port |
| `server.py --dry-run` | No Switch needed: logs your presses. Works on a Mac too, for testing the phone page |

## Good to know

- **Safety:** if the phone drops off Wi-Fi or you leave the app, every button
  and stick is released within half a second, so nothing gets stuck held down.
- **One phone at a time.** If a second phone opens the link, it takes over.
- **Latency** is shown under the status dot (phone ↔ bridge round trip).
  Expect it to be playable for most games, though less precise than a real
  controller for fast action and rhythm games.
- **Not included:** motion controls (iOS only gives web pages motion data over
  HTTPS), rumble, NFC/amiibo and IR.
- **Switch 2:** NUXBT doesn't support Switch 2 yet (auto-reconnect in
  particular). Original Switch / Lite / OLED are the target.
- The bridge's Pi can't use Bluetooth keyboards or mice while it's set up this
  way. Undo with `sudo .venv/bin/nuxbt toggle`.

## Files

- `web/index.html`: the phone controller (one file, no build step)
- `bridge/server.py`: serves the page and relays input to NUXBT
- `setup-pi.sh`: one-time install for Raspberry Pi / Debian / Ubuntu
# switch-phone-pad
