"""Game controllers (PS5, PS4, Xbox, ...) paired with this Mac, as input.

Two halves, see docs/gamepad-plan.md:

  helper    `python gamepads.py --helper`, a child process. Its main thread runs
            the Cocoa run loop that Apple's GameController framework needs, and it
            prints one JSON line per change with the pad's raw, positional state.
  Gamepads  in the bridge. Starts the helper, reads its lines, maps them to the
            Switch (layout, trigger threshold, dead zone) and feeds each pad to the
            Relay as its own input source.

    python3 gamepads.py --helper     # print raw pad input as JSON lines (Ctrl+D stops)
"""
import importlib.util
import json
import logging
import math
import os
import platform
import subprocess
import sys
import threading
import time

log = logging.getLogger("bridge")

LAYOUTS = ("position", "letter")
TRIGGER_ON = 0.35     # analog trigger travel that counts as ZL/ZR pressed
DEAD_ZONE = 0.10      # radial stick dead zone; travel beyond it is rescaled to 0..1
HEARTBEAT = 0.2       # helper resends an unchanged state this often (< the Relay's 0.5 s)
ACTIVE_FOR = 0.25     # dashboard shows a pad as "in use" this long after its last input

# Raw button names (positional, as GameController names them) to Switch buttons.
COMMON = {
    "lb": "L", "rb": "R", "menu": "PLUS", "view": "MINUS", "home": "HOME", "share": "CAPTURE",
    "up": "DPAD_UP", "down": "DPAD_DOWN", "left": "DPAD_LEFT", "right": "DPAD_RIGHT",
}
FACE = {
    # Bottom button is Switch B, as on a Switch Pro Controller and 8BitDo's adapters.
    "position": {"south": "B", "east": "A", "west": "Y", "north": "X"},
    # Xbox A is Switch A, whatever its position.
    "letter": {"south": "A", "east": "B", "west": "X", "north": "Y"},
}


def supported():
    """None if pads can be read here, else the reason they can't."""
    if sys.platform != "darwin":
        return "game controllers are read on macOS only for now"
    if importlib.util.find_spec("GameController") is None:
        return "missing pyobjc-framework-GameController (pip install -r requirements.txt)"
    return None


def stick(x, y):
    """GameController stick (-1..1, y up) to the bridge's (-100..100, y up), with a
    radial dead zone so a resting stick reads exactly zero."""
    m = math.hypot(x, y)
    if m <= DEAD_ZONE:
        return 0, 0
    scale = min(1.0, (m - DEAD_ZONE) / (1 - DEAD_ZONE)) / m
    return round(x * scale * 100), round(y * scale * 100)


def to_switch(raw, layout="position"):
    """Raw helper state to the bridge's state dict ({"b": [...], "ls": [x, y, click], ...})."""
    face = FACE.get(layout, FACE["position"])
    pressed = set(raw.get("b", ()))
    buttons = [face.get(b) or COMMON.get(b) for b in pressed]
    if raw.get("lt", 0) > TRIGGER_ON:
        buttons.append("ZL")
    if raw.get("rt", 0) > TRIGGER_ON:
        buttons.append("ZR")
    lx, ly = stick(*raw.get("ls", (0, 0)))
    rx, ry = stick(*raw.get("rs", (0, 0)))
    return {"b": sorted(b for b in buttons if b),
            "ls": [lx, ly, 1 if "l3" in pressed else 0],
            "rs": [rx, ry, 1 if "r3" in pressed else 0]}


def kind_of(category, name):
    """A short, friendly kind for the dashboard."""
    text = f"{category} {name}".lower()
    for key, kind in (("dualsense", "PS5"), ("dualshock", "PS4"), ("xbox", "Xbox"),
                      ("pro controller", "Switch Pro"), ("joy-con", "Joy-Con")):
        if key in text:
            return kind
    return "Controller"


class Gamepads:
    """Runs the helper and feeds every connected pad to the Relay."""

    def __init__(self, relay, layout="position"):
        self.relay = relay
        self.layout = layout if layout in LAYOUTS else "position"
        self.pads = {}          # pad id -> {"name", "kind", "last", "busy"}
        self.lock = threading.Lock()
        self.proc = None
        self.note = None        # a warning for the dashboard (e.g. macOS 15.4)
        self._stop = threading.Event()

    def start(self):
        threading.Thread(target=self._run, name="gamepads", daemon=True).start()

    def set_layout(self, layout):
        if layout in LAYOUTS and layout != self.layout:
            self.layout = layout
            log.info("Game controller buttons now match the Switch by %s", layout)

    def info(self):
        now = time.monotonic()
        with self.lock:
            return [{"id": i, "name": p["name"], "kind": p["kind"],
                     "active": p["busy"] and now - p["last"] < ACTIVE_FOR}
                    for i, p in sorted(self.pads.items())]

    def close(self):
        self._stop.set()
        proc = self.proc
        if proc and proc.poll() is None:
            try:
                proc.stdin.close()  # the helper exits when its stdin closes
                proc.wait(timeout=1)
            except Exception:
                proc.kill()

    # -- reader thread ----------------------------------------------------
    def _run(self):
        delay, quick_fails = 1.0, 0
        while not self._stop.is_set():
            started = time.monotonic()
            try:
                self.proc = subprocess.Popen(
                    [sys.executable, os.path.abspath(__file__), "--helper"],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
                for line in self.proc.stdout:
                    try:
                        self._handle(json.loads(line))
                    except (ValueError, KeyError, TypeError) as e:
                        log.debug("bad line from the controller helper: %s (%s)", line.strip(), e)
                code = self.proc.wait()
            except OSError as e:
                log.error("Couldn't start the game controller reader: %s", e)
                code = None
            self._drop_all()
            if self._stop.is_set():
                return
            if time.monotonic() - started < 5:
                quick_fails += 1
            else:
                quick_fails, delay = 0, 1.0
            if quick_fails >= 5:
                log.error("The game controller reader keeps stopping (exit %s); giving up. "
                          "Restart the bridge to try again.", code)
                return
            log.warning("The game controller reader stopped (exit %s); restarting it", code)
            self._stop.wait(delay)
            delay = min(delay * 2, 30.0)

    def _handle(self, msg):
        if "s" in msg:
            pad = int(msg["pad"])
            state = to_switch(msg["s"], self.layout)
            busy = bool(state["b"] or any(state["ls"]) or any(state["rs"]))
            with self.lock:
                p = self.pads.get(pad)
                if p is None:
                    return
                p["busy"] = busy
                if busy:
                    p["last"] = time.monotonic()
            self.relay.update(state, source=f"pad{pad}")
        elif "connect" in msg:
            pad = int(msg["connect"])
            name = msg.get("name") or "Controller"
            kind = kind_of(msg.get("category", ""), name)
            with self.lock:
                self.pads[pad] = {"name": name, "kind": kind, "last": 0.0, "busy": False}
            log.info("%s controller connected: %s", kind, name)
        elif "disconnect" in msg:
            pad = int(msg["disconnect"])
            with self.lock:
                p = self.pads.pop(pad, None)
            self.relay.release(f"pad{pad}")
            if p:
                log.info("%s controller disconnected: %s", p["kind"], p["name"])
        elif "warn" in msg:
            self.note = msg["warn"]
            log.warning("Game controllers: %s", msg["warn"])
        elif "ready" in msg:
            log.info("Listening for game controllers (pair them in System Settings → Bluetooth)")

    def _drop_all(self):
        with self.lock:
            ids = list(self.pads)
            self.pads.clear()
        for pad in ids:
            self.relay.release(f"pad{pad}")


# ------------------------------------------------------------------ helper

def helper():
    """Child process: read pads with Apple's GameController framework."""
    import GameController as GC
    from Foundation import NSDate, NSDefaultRunLoopMode, NSNotificationCenter, NSRunLoop

    out_lock = threading.Lock()

    def emit(obj):
        with out_lock:
            try:
                sys.stdout.write(json.dumps(obj, separators=(",", ":")) + "\n")
                sys.stdout.flush()
            except BrokenPipeError:
                os._exit(0)

    # The bridge closes our stdin when it stops: never outlive it.
    def watch_stdin():
        try:
            sys.stdin.read()
        finally:
            os._exit(0)
    threading.Thread(target=watch_stdin, daemon=True).start()

    # The bridge is never the frontmost app, so ask for input in the background
    # (off by default since macOS 11.3).
    GC.GCController.setShouldMonitorBackgroundEvents_(True)
    ver = platform.mac_ver()[0]
    if ver.startswith("15.4"):
        emit({"warn": "macOS 15.4 has a bug that blocks controller input to background apps; "
                      "update to 15.5 or later"})
    elif not GC.GCController.shouldMonitorBackgroundEvents():
        emit({"warn": "macOS refused background controller input"})

    pads = {}      # GCController -> pad record
    next_id = [1]

    def call(obj, name):
        """obj.name() if this OS/profile has it, else None."""
        fn = getattr(obj, name, None)
        return fn() if fn is not None else None

    def snapshot(gp, extra):
        b = []

        def press(el, name):
            if el is not None and el.isPressed():
                b.append(name)

        press(gp.buttonA(), "south")
        press(gp.buttonB(), "east")
        press(gp.buttonX(), "west")
        press(gp.buttonY(), "north")
        press(gp.leftShoulder(), "lb")
        press(gp.rightShoulder(), "rb")
        press(call(gp, "leftThumbstickButton"), "l3")
        press(call(gp, "rightThumbstickButton"), "r3")
        press(call(gp, "buttonMenu"), "menu")
        press(call(gp, "buttonOptions"), "view")
        press(call(gp, "buttonHome"), "home")
        for el in extra:
            press(el, "share")
        d = gp.dpad()
        press(d.up(), "up")
        press(d.down(), "down")
        press(d.left(), "left")
        press(d.right(), "right")
        ls, rs = gp.leftThumbstick(), gp.rightThumbstick()
        return {"b": b,
                "lt": round(gp.leftTrigger().value(), 3), "rt": round(gp.rightTrigger().value(), 3),
                "ls": [round(ls.xAxis().value(), 3), round(ls.yAxis().value(), 3)],
                "rs": [round(rs.xAxis().value(), 3), round(rs.yAxis().value(), 3)]}

    def send(rec, force=False):
        s = snapshot(rec["gp"], rec["extra"])
        if force or s != rec["last"]:
            rec["last"], rec["sent"] = s, time.monotonic()
            emit({"pad": rec["id"], "s": s})

    def connected(c):
        if c in pads:
            return
        gp = c.extendedGamepad()
        if gp is None:  # a remote or a micro gamepad: not enough buttons to play
            emit({"warn": f"{c.vendorName() or 'A controller'} isn't a full gamepad; ignoring it"})
            return
        # Capture: Share on Xbox Series pads, the touchpad click on PlayStation pads.
        extra = [e for e in (call(gp, "buttonShare"), call(gp, "touchpadButton")) if e is not None]
        # Keep Home/Share/Options presses for the Switch instead of macOS
        # (Launchpad, screenshots).
        try:
            for el in gp.allButtons():
                if el.respondsToSelector_(b"setPreferredSystemGestureState:"):
                    el.setPreferredSystemGestureState_(GC.GCSystemGestureStateDisabled)
        except Exception:
            pass
        try:
            c.setPlayerIndex_(GC.GCControllerPlayerIndex1)  # player light: they all drive player 1
        except Exception:
            pass
        rec = {"id": next_id[0], "gp": gp, "extra": extra, "last": None, "sent": 0.0}
        next_id[0] += 1
        pads[c] = rec
        emit({"connect": rec["id"], "name": c.vendorName() or "Controller",
              "category": call(c, "productCategory") or ""})

        def changed(gamepad, element):
            try:
                send(rec)
            except Exception as e:  # never let an exception escape into the framework
                emit({"warn": f"read failed: {e}"})
        rec["handler"] = changed  # keep the block alive
        gp.setValueChangedHandler_(changed)
        send(rec, force=True)

    def disconnected(c):
        rec = pads.pop(c, None)
        if rec:
            emit({"disconnect": rec["id"]})

    center = NSNotificationCenter.defaultCenter()
    observers = [
        center.addObserverForName_object_queue_usingBlock_(
            GC.GCControllerDidConnectNotification, None, None, lambda n: connected(n.object())),
        center.addObserverForName_object_queue_usingBlock_(
            GC.GCControllerDidDisconnectNotification, None, None, lambda n: disconnected(n.object())),
    ]
    for c in GC.GCController.controllers():
        connected(c)
    emit({"ready": True, "macos": ver})

    loop = NSRunLoop.currentRunLoop()
    while observers:
        loop.runMode_beforeDate_(NSDefaultRunLoopMode, NSDate.dateWithTimeIntervalSinceNow_(0.05))
        now = time.monotonic()
        for rec in list(pads.values()):
            if now - rec["sent"] >= HEARTBEAT:
                send(rec, force=True)


if __name__ == "__main__":
    if "--helper" in sys.argv:
        helper()
    else:
        print(__doc__)
