# Phone Pad

Use your iPhone as a Nintendo Switch controller. A Mac or Linux computer acts as
the bridge: the phone sends your touches over Wi-Fi, and the computer's
Bluetooth passes them to the Switch as a Pro Controller.

```
iPhone ──Wi-Fi──▶ Mac / Linux (bridge) ──Bluetooth──▶ Switch
```

**You need:** a Switch (original, Lite or OLED), an iPhone, and a Mac or a Linux
machine with Bluetooth, all on the same Wi-Fi.

## Mac

```bash
git clone https://github.com/slowanimals/switch-phone-pad.git phone-pad
cd phone-pad
./start.sh
```

- The first run installs Python packages (no password) and builds the
  **Connect Anything** app in `~/Applications`. After that, just open the app.
- Allow Bluetooth access when macOS asks.
- Keep **System Settings → Bluetooth** open while pairing.

Mac support is experimental. If the Switch won't pair, try renaming the Mac to
`Pro Controller` (System Settings → General → About) during pairing.

## Linux (Raspberry Pi, Debian, Ubuntu)

Needs Python 3.11 or newer (Pi OS Bookworm, Debian 12 and Ubuntu 24.04 have it).

```bash
git clone https://github.com/slowanimals/switch-phone-pad.git phone-pad
cd phone-pad
./start.sh
```

- The first run installs everything (a few minutes, asks for sudo once).
- Later runs ask for your password, since Bluetooth needs it.
- To start automatically at boot: `./start.sh --service`

## Pair and play

1. On the Switch, open **Controllers → Change Grip/Order**.
2. Run `./start.sh`. The dashboard opens and turns green when the Switch connects.
3. On the iPhone, scan the dashboard's QR code, then tap **Share → Add to Home
   Screen**.
4. Open it from the Home Screen and turn the phone sideways.

After the first time, it reconnects by itself.

## Connect anything

Other gamepads, remotes and Bluetooth gadgets can play too. Pair one with the computer (or
plug it in), pick it on the dashboard's **Connect anything** card, click **Set up**, and press
each button when it asks. PS5, PS4 and Xbox controllers on a Mac need no setup.

## Handy options

| Command | What it does |
|---|---|
| `./start.sh --dry-run` | Test mode, no Switch needed |
| `./start.sh --pair` | Forget saved Switches and pair again |
| `./start.sh --type left` | Act as a single Joy-Con (`left` or `right`) |
| `./start.sh --browser` | Mac: show the dashboard in a browser instead of the app |

## More

Full guide (dashboard, PS5/Xbox controllers, limits, troubleshooting):
[docs/guide.md](docs/guide.md). No Bluetooth? Use a Pico W board instead:
[firmware/README.md](firmware/README.md).
