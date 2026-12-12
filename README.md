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

## Start it

On the Pi (or Linux PC):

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

**Trying it on a Mac first?** `./start.sh` works there too, in test mode:
no Switch, but the whole interface runs so you can try the phone controller
and the dashboard.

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

## Options

Most people never need these: the dashboard covers them. `./start.sh` passes
any of these options through to the bridge.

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
- **Anyone on your Wi-Fi** can open the controller and the dashboard, the same
  as before: keep the bridge on a home network you trust.
- The bridge's Pi can't use Bluetooth keyboards or mice while it's set up this
  way. Undo with `sudo .venv/bin/nuxbt toggle`.

## Files

- `start.sh`: one command to install (first time) and start everything
- `web/index.html`: the phone controller (one file, no build step)
- `web/bridge.html`: the bridge dashboard
- `web/theme.css`: colors and controls shared by both pages
- `bridge/server.py`: serves the page and relays input to NUXBT
- `setup-pi.sh`: one-time install for Raspberry Pi / Debian / Ubuntu
# switch-phone-pad
