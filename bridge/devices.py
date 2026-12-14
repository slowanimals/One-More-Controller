"""Connect Anything: any Bluetooth or USB input device as a Switch controller.

Pads that Apple's GameController framework knows (PS5, PS4, Xbox) play with no
setup (gamepads.py). Everything else goes through here: an 8BitDo in a mode the
Mac doesn't know, a cheap Bluetooth gamepad, a TV remote, a selfie shutter, a
keyboard on Linux.

  Readers   macOS: hidapi (raw HID input reports).  Linux: evdev.
            Either way a device becomes a dict of controls -> numbers
            (a byte of a report, or an evdev key or axis).
  Setup     a short wizard learns the mapping by watching what changes:
            "push the left stick left", "press what should be A". Any step can
            be skipped. It works on raw values, so it needs no table of devices.
  Profiles  saved per device model in devices.json, so a device is remembered.
  Devices   the manager: lists devices, opens the ones in use and feeds each to
            the Relay as its own input source (dev:<id>).

See docs/connect-anything.md.

    python3 devices.py               # list the devices this computer can read
    python3 devices.py --raw ID      # print a device's raw controls as they change
"""
import hashlib
import json
import logging
import os
import select
import sys
import threading
import time

from gamepads import stick as radial

log = logging.getLogger("bridge")

HERE = os.path.dirname(os.path.abspath(__file__))
PROFILES_FILE = os.path.join(HERE, "devices.json")

SCAN_EVERY = 2.0     # look for new or removed devices this often (seconds)
HEARTBEAT = 0.2      # resend a device's state this often (< the Relay's 0.5 s)
TICK = 1 / 60        # the manager's clock (wizard, heartbeats)
ACTIVE_FOR = 0.25    # dashboard shows a device as "in use" this long after input
STILL_FOR = 1.0      # the wizard samples resting values this long before step one
STUCK_FOR = 4.0      # a control held at one value this long becomes its new rest
RAW_ROWS = 10        # raw controls shown live in the dashboard

# The wizard, in order. kind "stick": push one way and let go; the step's sign
# says which way the value means (+1 = right / up on the Switch).
STEPS = [
    ("lx", "stick", -1, "Push the left stick all the way left, then let go"),
    ("ly", "stick", +1, "Push the left stick all the way up, then let go"),
    ("A", "button", 0, "Press what should be A"),
    ("B", "button", 0, "Press what should be B"),
    ("X", "button", 0, "Press what should be X"),
    ("Y", "button", 0, "Press what should be Y"),
    ("DPAD_UP", "button", 0, "Press what should be D-pad up"),
    ("DPAD_DOWN", "button", 0, "Press what should be D-pad down"),
    ("DPAD_LEFT", "button", 0, "Press what should be D-pad left"),
    ("DPAD_RIGHT", "button", 0, "Press what should be D-pad right"),
    ("L", "button", 0, "Press what should be L"),
    ("R", "button", 0, "Press what should be R"),
    ("ZL", "button", 0, "Press what should be ZL"),
    ("ZR", "button", 0, "Press what should be ZR"),
    ("PLUS", "button", 0, "Press what should be + (Plus)"),
    ("MINUS", "button", 0, "Press what should be − (Minus)"),
    ("HOME", "button", 0, "Press what should be Home"),
    ("CAPTURE", "button", 0, "Press what should be Capture"),
    ("rx", "stick", -1, "Push the right stick all the way left, then let go"),
    ("ry", "stick", +1, "Push the right stick all the way up, then let go"),
    ("LS", "button", 0, "Click the left stick in (press it down)"),
    ("RS", "button", 0, "Click the right stick in (press it down)"),
]
SWITCH_BUTTONS = {t for t, k, _, _ in STEPS if k == "button"} - {"LS", "RS"}


def short_id(text):
    return hashlib.sha1(text.encode()).hexdigest()[:8]


def popcount(n):
    return bin(n).count("1")


# ------------------------------------------------------------------ mapping

def pressed(bind, values):
    """Is a button binding pressed, given a device's current values?"""
    v = values.get(bind.get("ctl"))
    if v is None:
        return False
    if "hat" in bind:
        h = int(v) & bind["mask"]
        if h > 7:
            return False
        want = bind["hat"]
        if want % 2:                      # learned on a diagonal: that one only
            return h == want
        return (h - want) % 8 in (0, 1, 7)  # a cardinal: its diagonals count too
    if "mask" in bind:
        return (int(v) & bind["mask"]) == bind["eq"]
    return (v - bind["at"]) * bind["dir"] > 0


def axis(bind, values):
    """An axis binding as -1..1 (+1 = right / up)."""
    if not bind:
        return 0.0
    v = values.get(bind["ctl"])
    if v is None:
        return 0.0
    span = bind["end"] - bind["center"]
    if not span:
        return 0.0
    t = max(-1.0, min(1.0, (v - bind["center"]) / span))
    return t * bind["sign"]


def to_state(mapping, values):
    """A profile's mapping and a device's values to the Relay's state dict."""
    btn = mapping.get("buttons", {})
    ax = mapping.get("axes", {})
    b = sorted(t for t, bind in btn.items() if t in SWITCH_BUTTONS and pressed(bind, values))
    lx, ly = radial(axis(ax.get("lx"), values), axis(ax.get("ly"), values))
    rx, ry = radial(axis(ax.get("rx"), values), axis(ax.get("ry"), values))
    return {"b": b,
            "ls": [lx, ly, 1 if "LS" in btn and pressed(btn["LS"], values) else 0],
            "rs": [rx, ry, 1 if "RS" in btn and pressed(btn["RS"], values) else 0]}


# ------------------------------------------------------------------ readers

class Source:
    """One open device. A thread reads it into `values` (control -> number)."""

    def __init__(self, info):
        self.info = info
        self.values = {}
        self.meta = {}          # control -> {"label", "kind": key|abs|byte|sbyte, "range"}
        self.changed = {}       # control -> monotonic time of its last change
        self.lock = threading.Lock()
        self.alive = True
        self.error = None
        self.last_input = 0.0
        self.on_input = None    # called (from the reader thread) after each report
        self._stop = threading.Event()

    def start(self):
        threading.Thread(target=self._run, name=f"device {self.info['id']}", daemon=True).start()

    def snapshot(self):
        with self.lock:
            return dict(self.values)

    def close(self):
        self._stop.set()

    def _set(self, ctl, v, now):
        if self.values.get(ctl) != v:
            self.values[ctl] = v
            self.changed[ctl] = now

    def _run(self):
        try:
            self.read_loop()
        except Exception as e:  # unplugged, out of range, permission
            if not self._stop.is_set():
                self.error = str(e) or type(e).__name__
                log.info("Stopped reading %s: %s", self.info["name"], self.error)
        finally:
            self.alive = False
            self.release()

    def release(self):
        pass


def _uses_report_ids(desc):
    """Does a HID report descriptor number its reports (Report ID items)?"""
    i = 0
    while i < len(desc):
        b = desc[i]
        if b == 0xFE:                       # long item
            i += 3 + (desc[i + 1] if i + 1 < len(desc) else 0)
            continue
        size = (0, 1, 2, 4)[b & 3]
        if b & 0xFC == 0x84:                # Report ID
            return True
        i += 1 + size
    return False


class HidSource(Source):
    """macOS: raw HID input reports through hidapi. Every byte is a control,
    read both unsigned and signed (one of the two is the smooth one for a stick)."""

    def read_loop(self):
        import hid
        dev = hid.device()
        dev.open_path(self.info["path"])
        self.dev = dev
        numbered = False
        try:
            numbered = _uses_report_ids(dev.get_report_descriptor())
        except Exception:
            pass
        while not self._stop.is_set():
            data = dev.read(128, 100)
            if not data:
                continue
            now = time.monotonic()
            if numbered:
                prefix, body, where = f"r{data[0]}.", data[1:], f"report {data[0]} "
            else:
                prefix, body, where = "", data, ""
            with self.lock:
                for k, b in enumerate(body):
                    ctl = f"{prefix}{k}"
                    if ctl not in self.meta:
                        self.meta[ctl] = {"label": f"{where}byte {k}", "kind": "byte", "range": (0, 255)}
                        self.meta["s" + ctl] = {"label": f"{where}byte {k} (signed)", "kind": "sbyte",
                                                "range": (-128, 127)}
                    self._set(ctl, b, now)
                    self._set("s" + ctl, b - 256 if b > 127 else b, now)
                self.last_input = now
            if self.on_input:
                self.on_input(self)

    def release(self):
        try:
            self.dev.close()
        except Exception:
            pass


class EvdevSource(Source):
    """Linux: keys and axes through evdev, with their real names and ranges."""

    def read_loop(self):
        import evdev
        from evdev import ecodes
        dev = evdev.InputDevice(self.info["path"])
        self.dev = dev
        now = time.monotonic()
        caps = dev.capabilities(absinfo=True)
        with self.lock:
            for code in caps.get(ecodes.EV_KEY, []):
                ctl = f"key:{code}"
                self.meta[ctl] = {"label": _ecode_name(ecodes.KEY, ecodes.BTN, code), "kind": "key",
                                  "range": (0, 1)}
                self._set(ctl, 0, now)
            for code in dev.active_keys():
                self._set(f"key:{code}", 1, now)
            for code, ai in caps.get(ecodes.EV_ABS, []):
                ctl = f"abs:{code}"
                self.meta[ctl] = {"label": _ecode_name(ecodes.ABS, {}, code), "kind": "abs",
                                  "range": (ai.min, ai.max)}
                self._set(ctl, ai.value, now)
        while not self._stop.is_set():
            r, _, _ = select.select([dev.fd], [], [], 0.1)
            if not r:
                continue
            now, synced = time.monotonic(), False
            with self.lock:
                for ev in dev.read():
                    if ev.type == ecodes.EV_KEY:
                        self._set(f"key:{ev.code}", 1 if ev.value else 0, now)
                    elif ev.type == ecodes.EV_ABS:
                        self._set(f"abs:{ev.code}", ev.value, now)
                    elif ev.type == ecodes.EV_SYN:
                        synced = True
                if synced:
                    self.last_input = now
            if synced and self.on_input:
                self.on_input(self)

    def release(self):
        try:
            self.dev.close()
        except Exception:
            pass


def _ecode_name(primary, secondary, code):
    name = primary.get(code) or secondary.get(code) or f"code {code}"
    if isinstance(name, (list, tuple)):
        name = name[0]
    return name


# ------------------------------------------------------------------ discovery

HID_KINDS = {(1, 5): "Gamepad", (1, 4): "Joystick", (1, 8): "Multi-axis", (0xC, 1): "Remote",
             (1, 6): "Keyboard", (1, 7): "Keypad", (1, 2): "Mouse", (1, 1): "Mouse"}
RANK = {"Gamepad": 0, "Joystick": 1, "Multi-axis": 2, "Remote": 3, "Other": 4,
        "Keypad": 5, "Keyboard": 6, "Mouse": 7}


def supported():
    """None if devices can be read here, else the reason they can't."""
    import importlib.util
    if sys.platform == "darwin":
        if importlib.util.find_spec("hid") is None:
            return "missing hidapi (pip install -r requirements.txt)"
        return None
    if sys.platform.startswith("linux"):
        if importlib.util.find_spec("evdev") is None:
            return "missing evdev (pip install -r requirements.txt)"
        return None
    return "other devices are read on macOS and Linux only"


def scan():
    """The input devices this computer can read, as a list of info dicts."""
    return _scan_hid() if sys.platform == "darwin" else _scan_evdev()


def _scan_hid():
    import hid
    by_path = {}
    for d in hid.enumerate():
        page, usage = d.get("usage_page", 0), d.get("usage", 0)
        name = (d.get("product_string") or "").strip()
        if page not in (1, 0xC) or "Apple Internal" in name:
            continue  # vendor-specific collections, sensors, the built-in keyboard
        path = d["path"]
        kind = HID_KINDS.get((page, usage), "Other")
        cur = by_path.get(path)
        if cur and RANK[cur["kind"]] <= RANK[kind]:
            continue
        vid, pid = d.get("vendor_id", 0), d.get("product_id", 0)
        by_path[path] = {
            "id": short_id(path.decode(errors="replace") if isinstance(path, bytes) else str(path)),
            "path": path, "name": name or kind, "kind": kind,
            "bus": {1: "USB", 2: "Bluetooth"}.get(d.get("bus_type"), ""),
            "model": f"hid:{vid:04x}:{pid:04x}:{name}",
        }
    return list(by_path.values())


def _scan_evdev():
    import evdev
    from evdev import ecodes
    out = []
    for path in evdev.list_devices():
        try:
            dev = evdev.InputDevice(path)
        except OSError:
            continue
        try:
            caps = dev.capabilities()
            keys = set(caps.get(ecodes.EV_KEY, []))
            absc = {c for c in caps.get(ecodes.EV_ABS, [])}
            if not keys and not absc:
                continue
            if keys & set(range(ecodes.BTN_GAMEPAD, ecodes.BTN_GAMEPAD + 16)):
                kind = "Gamepad"
            elif keys & set(range(ecodes.BTN_JOYSTICK, ecodes.BTN_JOYSTICK + 16)):
                kind = "Joystick"
            elif ecodes.EV_REL in caps:
                kind = "Mouse"
            elif ecodes.KEY_A in keys:
                kind = "Keyboard"
            elif keys & {ecodes.KEY_VOLUMEUP, ecodes.KEY_PLAYPAUSE, ecodes.KEY_OK, ecodes.KEY_SELECT}:
                kind = "Remote"
            else:
                kind = "Other"
            bus = {ecodes.BUS_USB: "USB", ecodes.BUS_BLUETOOTH: "Bluetooth"}.get(dev.info.bustype, "")
            if not bus and kind in ("Keyboard", "Other"):
                continue  # power button, lid switch, HDMI-CEC and friends
            out.append({"id": short_id(f"{path}|{dev.name}"), "path": path, "name": dev.name, "kind": kind,
                        "bus": bus, "model": f"evdev:{dev.info.vendor:04x}:{dev.info.product:04x}:{dev.name}"})
        finally:
            dev.close()
    return out


def scan_note():
    """Why the list might be short, for the dashboard (or None)."""
    if sys.platform.startswith("linux"):
        import glob
        nodes = glob.glob("/dev/input/event*")
        if nodes and not any(os.access(p, os.R_OK) for p in nodes):
            return ("This computer's input devices can't be read without permission: run the "
                    "bridge with sudo, or add yourself to the input group.")
        if _input_plugin_off():
            return ("Bluetooth input is turned off here so this computer can act as the controller: "
                    "plug devices in by USB.")
    return None


def _input_plugin_off():
    """BlueZ started without its input plugin (NUXBT's override, kept in /run)."""
    for path in ("/run/systemd/system/bluetooth.service.d/nuxbt.conf",
                 "/etc/systemd/system/bluetooth.service.d/nuxbt.conf",
                 "/lib/systemd/system/bluetooth.service"):
        try:
            with open(path) as f:
                if "noplugin=" in f.read():
                    return True
        except OSError:
            pass
    return False


# ------------------------------------------------------------------ wizard

class Setup:
    """Learns one device's mapping, one step at a time, from raw values.

    Phases: still (sampling resting values) -> wait (for everything to be let
    go) -> ready (watching) -> held (something moved: track how far each
    control went) -> back to wait once it's let go, with the step learned.
    """

    def __init__(self, source):
        self.source = source
        self.started = None        # set by the first tick
        self.clock = 0.0
        self.phase = "still"
        self.step = 0
        self.mapping = {"buttons": {}, "axes": {}}
        self.history = []          # (step index, target, binding) for Back
        self.rest = {}             # control -> [lo, hi] resting range
        self.distinct = {}         # control -> set of values seen (up to 9)
        self.analog = set()        # controls known to be sticks or triggers
        self.prev = {}             # control -> previous value
        self.smooth = {}           # control -> how often it moved by a small step
        self.since = 0.0           # when the current phase began
        self.peak = {}             # control -> value furthest from rest while held
        self.first = []            # controls in the order they moved
        self.steady = {}           # control -> (value, since) while not at rest
        self.last = None           # what the last step learned, for the dashboard
        self.ignore = set()        # the unused twin (signed/unsigned) of a learned stick byte
        self.done = False

    # -- thresholds -----------------------------------------------------
    def _threshold(self, ctl):
        meta = self.source.meta.get(ctl, {})
        lo, hi = self.rest.get(ctl, (0, 0))
        span = hi - lo
        kind = meta.get("kind")
        rlo, rhi = meta.get("range", (0, 255))
        full = rhi - rlo
        if kind == "key":
            return 0.5
        if kind == "abs":
            return 0.5 if full <= 2 else max(2 * span + 1, 0.12 * full)
        if self._analog(ctl):
            return max(2 * span + 2, 0.12 * full)
        return 0.5 if span == 0 else 2 * span + 2

    def _analog(self, c):
        """A stick or trigger: many values, reached in small steps (a byte of
        buttons jumps between a few values instead)."""
        return c in self.analog or (len(self.distinct.get(c, ())) > 8 and self.smooth.get(c, 0) >= 6)

    def _dev(self, ctl, v):
        lo, hi = self.rest[ctl]
        return max(lo - v, v - hi, 0)

    def _reliable(self, c):
        """A byte read the wrong way round (a signed stick read unsigned, or the
        reverse) jumps between 0 and 255 at rest: that view says nothing."""
        if c in self.ignore:
            return False
        if self.source.meta.get(c, {}).get("kind") in ("byte", "sbyte"):
            lo, hi = self.rest[c]
            return hi - lo <= 64
        return True

    def _moved(self, values):
        return [c for c, v in values.items()
                if c in self.rest and self._reliable(c) and self._dev(c, v) > self._threshold(c)]

    # -- clock ----------------------------------------------------------
    def tick(self, now):
        if self.done:
            return
        if self.started is None:
            self.started = now
        self.clock = now
        values = self.source.snapshot()
        for c, v in values.items():
            if c not in self.rest:
                self.rest[c] = [v, v]
            seen = self.distinct.setdefault(c, set())
            if len(seen) <= 8:
                seen.add(v)
            p = self.prev.get(c)
            if p is not None and 0 < abs(v - p) <= 3:
                self.smooth[c] = self.smooth.get(c, 0) + 1
            self.prev[c] = v
        if self.phase == "still":
            for c, v in values.items():
                r = self.rest[c]
                r[0], r[1] = min(r[0], v), max(r[1], v)
            if now - self.started >= STILL_FOR:
                self._enter("wait", now)
            return

        moved = self._moved(values)
        self._unstick(values, moved, now)
        if self.phase == "wait":
            if not moved:
                self._enter("ready", now)
        elif self.phase == "ready":
            if moved:
                self.peak, self.first = {}, []
                self._enter("held", now)
                self._track(values, moved)
        elif self.phase == "held":
            self._track(values, moved)
            if all(self._released(c, values.get(c)) for c in self.peak):
                self._learn(now)

    def _enter(self, phase, now):
        self.phase, self.since = phase, now

    def _track(self, values, moved):
        for c in moved:
            v = values[c]
            if c not in self.peak:
                self.first.append(c)
                self.peak[c] = v
            elif self._dev(c, v) > self._dev(c, self.peak[c]):
                self.peak[c] = v

    def _released(self, c, v):
        if v is None:
            return True
        return self._dev(c, v) <= max(self._threshold(c), 0.25 * self._dev(c, self.peak[c]))

    def _unstick(self, values, moved, now):
        """A control that sits away from its rest for a long time at one value
        (a stick that settled off-centre, a toggle) gets a new rest."""
        for c in list(self.steady):
            if c not in moved:
                del self.steady[c]
        for c in moved:
            v = values[c]
            seen = self.steady.get(c)
            if not seen or seen[0] != v:
                self.steady[c] = (v, now)
            elif now - seen[1] > STUCK_FOR:
                self.rest[c] = [v, v]
                del self.steady[c]
                self.peak.pop(c, None)
                if c in self.first:
                    self.first.remove(c)
                if self.phase == "held" and not self.peak:
                    self._enter("wait", now)

    # -- learning -------------------------------------------------------
    def _learn(self, now):
        target, kind, sign, _ = STEPS[self.step]
        bind = self._stick(sign) if kind == "stick" else self._button()
        self._enter("wait", now)
        if not bind:
            return
        if kind == "stick":
            self.mapping["axes"][target] = bind
            c = bind["ctl"]
            self.analog.add(c)
            if self.source.meta.get(c, {}).get("kind") in ("byte", "sbyte"):
                self.ignore.add(c[1:] if c.startswith("s") else "s" + c)
        else:
            self.mapping["buttons"][target] = bind
        self.history.append((self.step, target, kind))
        self.last = {"target": target, "label": self.label(bind)}
        self._next()

    def _button(self):
        meta = self.source.meta
        def bitlike(c):
            # A byte that sits still at rest and flipped one bit, or a few low ones
            # (a trigger that jumps 0 -> 255 is a big multi-bit change: analog).
            base, v = self.rest[c][0], self.peak[c]
            return (meta.get(c, {}).get("kind") == "byte" and not self._analog(c)
                    and base == self.rest[c][1]
                    and (popcount(base ^ v) == 1 or abs(v - base) < 64))
        stable = [c for c in self.first if bitlike(c)]
        # A d-pad as a hat switch: a nibble (or byte) that rests at 8 or 15 and reads 0..7.
        for c in stable:
            base, v = self.rest[c][0], self.peak[c]
            mask = 0x0F if (base ^ v) & 0xF0 == 0 else 0xFF
            if base & mask in (8, 15, 0xFF) and v & mask < 8:
                return {"ctl": c, "mask": mask, "hat": v & mask}
        # A plain button: the bits that flipped in a byte that otherwise sits still.
        singles = [c for c in stable if popcount(self.rest[c][0] ^ self.peak[c]) == 1]
        for c in singles or stable:
            m = self.rest[c][0] ^ self.peak[c]
            return {"ctl": c, "mask": m, "eq": self.peak[c] & m}
        keys = [c for c in self.first if meta.get(c, {}).get("kind") == "key"]
        if keys:
            return {"ctl": keys[0], "at": 0.5, "dir": 1}
        # Anything analog (a trigger, a hat axis, a stick used as a button): halfway.
        best = self._furthest([c for c in self.peak if not c.startswith("s")]) or self._furthest(list(self.peak))
        if best is None:
            return None
        center = sum(self.rest[best]) / 2
        peak = self.peak[best]
        return {"ctl": best, "at": (center + peak) / 2, "dir": 1 if peak > center else -1}

    def _stick(self, sign):
        used = {b["ctl"] for b in self.mapping["axes"].values()}
        cands = [c for c in self.peak if c not in used
                 and self.source.meta.get(c, {}).get("kind") in ("abs", "byte", "sbyte")]
        best = self._furthest(cands, sticks=True)
        if best is None:
            return None
        return {"ctl": best, "center": sum(self.rest[best]) / 2, "end": self.peak[best], "sign": sign}

    def _furthest(self, cands, sticks=False):
        def score(c):
            lo, hi = self.source.meta.get(c, {}).get("range", (0, 255))
            s = self._dev(c, self.peak[c]) / max(1, hi - lo)
            # A stick rests near the middle of its range, never at an end: when a byte
            # reads the same both ways (no noise at rest), that picks the right one.
            centre = sum(self.rest[c]) / 2
            if sticks and min(centre - lo, hi - centre) < 0.1 * (hi - lo):
                s *= 0.5
            return s
        return max(cands, key=score) if cands else None

    def label(self, bind):
        meta = self.source.meta.get(bind["ctl"], {})
        name = meta.get("label", bind["ctl"])
        if "hat" in bind:
            return f"{name} (d-pad {bind['hat']})"
        if "mask" in bind:
            bits = [str(i) for i in range(8) if bind["mask"] >> i & 1]
            return f"{name} bit {', '.join(bits)}"
        if "sign" in bind or meta.get("kind") == "key":
            return name
        return f"{name} {'+' if bind['dir'] > 0 else '−'}"

    # -- controls from the dashboard --------------------------------------
    def _next(self):
        self.step += 1
        if self.step >= len(STEPS):
            self.done = True

    def skip(self):
        self.last = None
        self._next()
        self._enter("wait", self.clock)

    def back(self):
        if not self.history:
            if self.step > 0:
                self.step -= 1
            return
        step, target, kind = self.history.pop()
        (self.mapping["axes"] if kind == "stick" else self.mapping["buttons"]).pop(target, None)
        self.step, self.done, self.last = step, False, None
        self._enter("wait", self.clock)

    def learned(self):
        return len(self.mapping["buttons"]) + len(self.mapping["axes"])

    def info(self):
        if self.done:
            return {"step": len(STEPS), "total": len(STEPS), "done": True, "count": self.learned()}
        target, kind, _, text = STEPS[self.step]
        hint = {"still": "Don't touch anything for a moment…",
                "wait": "Let go of everything",
                "ready": "Waiting for you…",
                "held": "Got it. Now let go"}[self.phase]
        if self.phase == "wait" and self.clock - self.since < 0.6:
            hint = "Waiting for you…"
        return {"step": self.step, "total": len(STEPS), "target": target, "kind": kind,
                "text": text, "hint": hint, "phase": self.phase, "last": self.last,
                "count": self.learned(), "canBack": bool(self.history) or self.step > 0}


# ------------------------------------------------------------------ manager

def load_profiles():
    try:
        with open(PROFILES_FILE) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


class Devices:
    """Lists devices, runs the wizard, and feeds mapped devices to the Relay."""

    def __init__(self, relay, taken=lambda: set()):
        self.relay = relay
        self.taken = taken          # names of pads gamepads.py already plays
        self.available = {}         # id -> info
        self.sources = {}           # id -> Source
        self.profiles = load_profiles()
        self.watchers = {}          # watcher token -> device id
        self.setup = None           # (device id, Setup)
        self.busy = {}              # id -> monotonic time of last non-neutral input
        self.sent = {}              # id -> monotonic time of last push to the Relay
        self.note = None
        self.lock = threading.RLock()
        self._stop = threading.Event()

    def start(self):
        threading.Thread(target=self._run, name="devices", daemon=True).start()

    def close(self):
        self._stop.set()
        with self.lock:
            for dev_id, src in self.sources.items():
                src.close()
                self.relay.release(f"dev:{dev_id}")
            self.sources.clear()

    # -- commands from the dashboard --------------------------------------
    def watch(self, token, dev_id):
        with self.lock:
            if dev_id in self.available:
                self.watchers[token] = dev_id
            else:
                self.watchers.pop(token, None)
            self._reconcile()

    def unwatch(self, token):
        with self.lock:
            self.watchers.pop(token, None)
            self._reconcile()

    def begin_setup(self, dev_id):
        with self.lock:
            info = self.available.get(dev_id)
            if not info:
                return "That device is gone"
            src = self._open(dev_id)
            if src is None:
                return "Couldn't open it"
            self.relay.release(f"dev:{dev_id}")   # don't play while learning
            self.setup = (dev_id, Setup(src))
            log.info("Setting up %s", info["name"])
        return None

    def setup_cmd(self, action):
        with self.lock:
            if not self.setup:
                return
            dev_id, s = self.setup
            if action == "skip":
                s.skip()
            elif action == "back":
                s.back()
            elif action == "cancel":
                self.setup = None
                self._reconcile()
            elif action == "finish":
                self._save(dev_id, s)

    def forget(self, dev_id):
        with self.lock:
            info = self.available.get(dev_id)
            if info and self.profiles.pop(info["model"], None) is not None:
                self._write_profiles()
                self.relay.release(f"dev:{dev_id}")
                log.info("Forgot the mapping for %s", info["name"])
            self._reconcile()

    def set_enabled(self, dev_id, on):
        with self.lock:
            info = self.available.get(dev_id)
            prof = info and self.profiles.get(info["model"])
            if prof:
                prof["on"] = bool(on)
                self._write_profiles()
                if not on:
                    self.relay.release(f"dev:{dev_id}")
            self._reconcile()

    # -- for the dashboard ------------------------------------------------
    def info(self, watching=None):
        now = time.monotonic()
        taken = {n.lower() for n in self.taken()}
        with self.lock:
            rows = []
            for dev_id, d in sorted(self.available.items(),
                                    key=lambda kv: (RANK.get(kv[1]["kind"], 9), kv[1]["name"])):
                prof = self.profiles.get(d["model"])
                src = self.sources.get(dev_id)
                rows.append({
                    "id": dev_id, "name": d["name"], "kind": d["kind"], "bus": d["bus"],
                    "taken": d["name"].lower() in taken,
                    "mapped": bool(prof), "on": bool(prof and prof.get("on", True)),
                    "count": len(prof["map"].get("buttons", {})) + len(prof["map"].get("axes", {}))
                    if prof else 0,
                    "active": now - self.busy.get(dev_id, 0) < ACTIVE_FOR,
                    "error": src.error if src and not src.alive else None,
                })
            out = {"supported": True, "list": rows, "note": self.note}
            if watching and watching in self.sources:
                out["raw"] = {"id": watching, "rows": self._raw(self.sources[watching])}
            if self.setup:
                dev_id, s = self.setup
                out["setup"] = dict(s.info(), id=dev_id)
            return out

    def _raw(self, src):
        """The controls that changed most recently, with a 0..1 position."""
        with src.lock:
            ctls = sorted((c for c in src.values if src.meta.get(c, {}).get("kind") != "sbyte"),
                          key=lambda c: -src.changed.get(c, 0))[:RAW_ROWS]
            now = time.monotonic()
            rows = []
            for c in ctls:
                m, v = src.meta.get(c, {}), src.values[c]
                lo, hi = m.get("range", (0, 255))
                rows.append({"label": m.get("label", c), "v": v,
                             "pos": round((v - lo) / (hi - lo), 3) if hi > lo else 0,
                             "hot": now - src.changed.get(c, 0) < 0.4})
            return rows

    # -- internals --------------------------------------------------------
    def _run(self):
        next_scan = 0.0
        while not self._stop.is_set():
            now = time.monotonic()
            if now >= next_scan:
                next_scan = now + SCAN_EVERY
                self._scan()
            with self.lock:
                if self.setup:
                    dev_id, s = self.setup
                    src = self.sources.get(dev_id)
                    if src is None or not src.alive:
                        log.info("The device went away during setup")
                        self.setup = None
                    else:
                        s.tick(now)
                        if s.done:
                            self._save(dev_id, s)
                for dev_id, src in list(self.sources.items()):
                    if src.alive and now - self.sent.get(dev_id, 0) >= HEARTBEAT:
                        self._push(src)
            self._stop.wait(TICK)

    def _scan(self):
        try:
            found = {d["id"]: d for d in scan()}
            note = scan_note()
        except Exception as e:
            log.debug("device scan failed: %s", e)
            return
        with self.lock:
            for dev_id in set(self.available) - set(found):
                log.info("Device gone: %s", self.available[dev_id]["name"])
            for dev_id in set(found) - set(self.available):
                d = found[dev_id]
                if d["model"] in self.profiles:
                    log.info("Device connected: %s (set up before)", d["name"])
            self.available, self.note = found, note
            self._reconcile()

    def _wanted(self):
        want = set(self.watchers.values())
        if self.setup:
            want.add(self.setup[0])
        for dev_id, d in self.available.items():
            prof = self.profiles.get(d["model"])
            if prof and prof.get("on", True):
                want.add(dev_id)
        return want & set(self.available)

    def _reconcile(self):
        want = self._wanted()
        for dev_id in list(self.sources):
            src = self.sources[dev_id]
            if dev_id not in want or not src.alive:
                src.close()
                del self.sources[dev_id]
                self.relay.release(f"dev:{dev_id}")
        for dev_id in want:
            if dev_id not in self.sources:
                self._open(dev_id)

    def _open(self, dev_id):
        src = self.sources.get(dev_id)
        if src and src.alive:
            return src
        info = self.available.get(dev_id)
        if not info:
            return None
        src = (HidSource if sys.platform == "darwin" else EvdevSource)(info)
        src.on_input = self._push
        self.sources[dev_id] = src
        src.start()
        return src

    def _push(self, src):
        dev_id = src.info["id"]
        if self.setup and self.setup[0] == dev_id:
            return
        prof = self.profiles.get(src.info["model"])
        if not prof or not prof.get("on", True):
            return
        state = to_state(prof["map"], src.snapshot())
        now = time.monotonic()
        self.sent[dev_id] = now
        if state["b"] or any(state["ls"]) or any(state["rs"]):
            self.busy[dev_id] = now
        self.relay.update(state, source=f"dev:{dev_id}")

    def _save(self, dev_id, s):
        info = self.available.get(dev_id) or s.source.info
        self.setup = None
        if s.learned():
            self.profiles[info["model"]] = {"name": info["name"], "map": s.mapping, "on": True,
                                            "saved": time.strftime("%Y-%m-%d %H:%M")}
            self._write_profiles()
            log.info("Saved the mapping for %s (%d controls)", info["name"], s.learned())
        self._reconcile()

    def _write_profiles(self):
        try:
            tmp = PROFILES_FILE + ".tmp"
            with open(tmp, "w") as f:
                json.dump(self.profiles, f, indent=2)
            os.replace(tmp, PROFILES_FILE)
        except OSError as e:
            log.warning("Could not save device mappings: %s", e)


# ------------------------------------------------------------------ CLI

def _cli():
    why = supported()
    if why:
        sys.exit(why)
    devs = scan()
    if "--raw" in sys.argv:
        want = sys.argv[sys.argv.index("--raw") + 1]
        info = next((d for d in devs if d["id"] == want), None)
        if not info:
            sys.exit(f"No device {want}")
        src = (HidSource if sys.platform == "darwin" else EvdevSource)(info)
        last = {}

        def show(s):
            vals = s.snapshot()
            diff = {s.meta[c]["label"]: v for c, v in vals.items()
                    if last.get(c) != v and s.meta[c]["kind"] != "sbyte"}
            last.update(vals)
            if diff:
                print(diff, flush=True)
        src.on_input = show
        src.start()
        print(f"Reading {info['name']}. Ctrl+C stops.")
        try:
            while src.alive:
                time.sleep(0.2)
        except KeyboardInterrupt:
            pass
        print(src.error or "")
        return
    for d in sorted(devs, key=lambda d: RANK.get(d["kind"], 9)):
        print(f"{d['id']}  {d['kind']:<10} {d['bus']:<9} {d['name']}")
    note = scan_note()
    if note:
        print("\n" + note)


if __name__ == "__main__":
    _cli()
