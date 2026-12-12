# The board (optional): a wired fallback

You don't need this: on a Mac or Linux the bridge's own Bluetooth plays the
controller. The board is a fallback if Bluetooth pairing doesn't work for you.
It plugs into the Switch like a wired controller, and the bridge sends it your
phone's input over Wi-Fi.

```
 iPhone ──Wi-Fi──▶ Mac (bridge) ──Wi-Fi──▶ Pico W ──USB──▶ Switch dock
```

It works the same with the bridge on Linux or anything else with Python.

## What you need

- A **Raspberry Pi Pico W** or **Pico 2 W** (about $6–7). It must be a "W":
  the plain Pico has no Wi-Fi.
- A micro-USB cable.
- The Switch in its **dock** (plug the board into a dock USB port). In handheld
  mode a USB-C to USB-A adapter works too. A Switch Lite needs the adapter.
- 2.4 GHz Wi-Fi (the Pico W can't join 5 GHz networks), the same network as the Mac.

## Set up the board (once, about 5 minutes)

1. **Install CircuitPython.** Download the `.uf2` for your board (Pico W or
   Pico 2 W) from circuitpython.org, version 9 or newer. Hold the board's
   **BOOTSEL** button while plugging it into the Mac; a drive called
   `RPI-RP2` (or `RP2350`) appears. Drag the `.uf2` onto it. The board restarts
   and a drive called `CIRCUITPY` appears.
2. **Copy the files.** Copy `boot.py` and `code.py` from `firmware/circuitpython/`
   onto `CIRCUITPY`. Copy `settings.toml.example` there too, rename it
   `settings.toml`, and put in your Wi-Fi name and password.
3. **Unplug it from the Mac and plug it into the Switch dock.** That's it.

From then on the board starts by itself whenever the Switch powers its USB.

## Play

On the Mac: `./start.sh --backend board`. The dashboard shows "Looking for your board", then
"Switch connected" once the board answers. Open the controller on your phone as usual.

## Good to know

- **Getting the `CIRCUITPY` drive back:** once set up, the board only shows up
  as a controller (the Switch can refuse devices that also show a drive). To edit
  `settings.toml`, connect **GP0 (pin 1) to GND (pin 3)** with a jumper wire or
  paperclip while plugging it into the Mac.
- **If the bridge can't find the board:** make sure the Mac and board are on the
  same Wi-Fi. If your network blocks `.local` names, find the board's IP address
  in your router and start with `./start.sh --board 192.168.1.50`.
- **If the Switch ignores it:** on the Switch, turn on Settings → Controllers and
  Sensors → **Pro Controller Wired Communication**, then unplug and replug the board.
- **What works:** every button, both sticks, stick clicks, Home and Capture.
  **Not available** with the board: motion controls, rumble, and the Joy-Con
  modes (it's always a full controller).
- **Safety:** if the Mac, phone or Wi-Fi drops, the board releases every button
  within half a second.
- **Latency:** Wi-Fi to the board adds a few milliseconds; the wired link to
  the Switch is faster than Bluetooth.
