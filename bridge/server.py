#!/usr/bin/env python3
"""
Switch Phone Pad bridge.

Serves the phone controller page and relays touches from the phone (over
WebSocket, on your Wi-Fi) to a Nintendo Switch, through one of two backends:

  macbt   macOS: the Mac's own Bluetooth poses as a Pro Controller
          (experimental; macbt.py). No extra hardware, no root.
  nuxbt   Linux: this machine's Bluetooth poses as a Pro Controller or
          Joy-Con, via NUXBT (BlueZ, needs root).
  board   Any OS: a Raspberry Pi Pico W plugged into the Switch dock acts as a
          wired controller and gets input over Wi-Fi. See firmware/.

    python3 server.py                       # auto: macbt on macOS, nuxbt on Linux, else board
    python3 server.py --backend board       # force the board
    sudo python3 server.py --type left      # nuxbt: single left Joy-Con
    python3 server.py --dry-run             # no Switch: just log input

The phone controller is served at /, the bridge dashboard at /bridge.
"""
import argparse
import asyncio
import atexit
import collections
import json
import logging
import os
import signal
import socket
import struct
import sys
import threading
import time

from aiohttp import WSMsgType, web

import devices
import gamepads

log = logging.getLogger("bridge")

HERE = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.abspath(os.path.join(HERE, "..", "web"))
# Choices made in the dashboard (controller type) survive restarts and reboots.
SETTINGS_FILE = os.path.join(HERE, "settings.json")
TYPES = ("pro", "left", "right")

BUTTONS = (
    "A", "B", "X", "Y", "L", "R", "ZL", "ZR", "PLUS", "MINUS", "HOME", "CAPTURE",
    "DPAD_UP", "DPAD_DOWN", "DPAD_LEFT", "DPAD_RIGHT",
    "JCL_SL", "JCL_SR", "JCR_SL", "JCR_SR",
)

# If the phone goes quiet for this long (Wi-Fi drop, app backgrounded) every
# input is released, so nothing gets stuck held down in-game.
STALE_AFTER = 0.5


def neutral_state():
    return {"b": [], "ls": [0, 0, 0], "rs": [0, 0, 0]}


def clamp(v):
    try:
        return max(-100, min(100, int(v)))
    except (TypeError, ValueError):
        return 0


def sanitize(msg):
    """Turn a phone message into a known-good state dict."""
    buttons = [b for b in msg.get("b", []) if b in BUTTONS]

    def stick(v):
        v = list(v) if isinstance(v, (list, tuple)) else []
        v += [0] * (3 - len(v))
        return [clamp(v[0]), clamp(v[1]), 1 if v[2] else 0]

    return {"b": buttons, "ls": stick(msg.get("ls")), "rs": stick(msg.get("rs"))}


class DryRunBackend:
    """Stands in for the Switch: prints input changes. Works on any OS."""

    kind = "dry-run"

    def __init__(self, ctype):
        self.ctype = ctype
        self._last = None

    def status(self):
        return "dry-run"

    def apply(self, state):
        if state != self._last:
            self._last = state
            log.info("input %s  L%s  R%s", ",".join(state["b"]) or "-", state["ls"], state["rs"])

    def close(self):
        pass


class BoardBackend:
    """A Pico W running firmware/circuitpython, plugged into the Switch's USB
    (the dock, or a USB-C adapter). The Switch sees a wired controller; this
    machine sends it the input over Wi-Fi as small UDP packets.

    Packet to the board (12 bytes):  b"OMC1", seq u8, buttons u16 LE, hat u8,
                                     lx, ly, rx, ry (u8, 128 = centre, y down)
    Reply from the board (6 bytes):  b"OMCS", usb_connected u8, version u8
    """

    kind = "board"
    always_send = True  # packets double as the heartbeat the board answers
    PORT = 47810
    # Bit order of the wired controller's report (HORI-style Switch pad).
    BITS = {"Y": 0, "B": 1, "A": 2, "X": 3, "L": 4, "R": 5, "ZL": 6, "ZR": 7,
            "MINUS": 8, "PLUS": 9, "HOME": 12, "CAPTURE": 13}
    # Hat: 0 = up, clockwise to 7 = up-left, 8 = centred.
    HAT = {(0, -1): 0, (1, -1): 1, (1, 0): 2, (1, 1): 3, (0, 1): 4, (-1, 1): 5, (-1, 0): 6, (-1, -1): 7}

    def __init__(self, host):
        self.ctype = "pro"  # a wired controller is always a full pad
        self.host = host
        self.addr = None
        self.last_reply = 0.0
        self.usb = False
        self.seq = 0
        self._warned = False
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setblocking(False)
        self._stop = threading.Event()
        threading.Thread(target=self._resolve_loop, daemon=True).start()
        log.info("Looking for the board at %s", host)

    def _resolve_loop(self):
        # Name lookups (board.local) can block for seconds: keep them off the send loop.
        while not self._stop.is_set():
            if time.monotonic() - self.last_reply > 2:
                try:
                    ip = socket.gethostbyname(self.host)
                    if (ip, self.PORT) != self.addr:
                        self.addr = (ip, self.PORT)
                        log.info("Board address: %s", ip)
                except OSError:
                    pass
            self._stop.wait(3)

    def status(self):
        if time.monotonic() - self.last_reply > 2:
            return "searching"
        return "connected" if self.usb else "board-unplugged"

    def apply(self, state):
        buttons = 0
        for b in state["b"]:
            if b in self.BITS:
                buttons |= 1 << self.BITS[b]
        if state["ls"][2]:
            buttons |= 1 << 10
        if state["rs"][2]:
            buttons |= 1 << 11
        dx = ("DPAD_RIGHT" in state["b"]) - ("DPAD_LEFT" in state["b"])
        dy = ("DPAD_DOWN" in state["b"]) - ("DPAD_UP" in state["b"])
        hat = self.HAT.get((dx, dy), 8)

        def axis(v, invert=False):
            v = -v if invert else v
            return max(0, min(255, 128 + round(v * 127 / 100)))

        lx, ly = axis(state["ls"][0]), axis(state["ls"][1], invert=True)
        rx, ry = axis(state["rs"][0]), axis(state["rs"][1], invert=True)
        self.seq = (self.seq + 1) & 0xFF
        if self.addr:
            try:
                self.sock.sendto(struct.pack("<4sBHB4B", b"OMC1", self.seq, buttons, hat, lx, ly, rx, ry), self.addr)
            except OSError:
                pass
        self._read_replies()

    def _read_replies(self):
        while True:
            try:
                data, _ = self.sock.recvfrom(64)
            except (BlockingIOError, OSError):
                return
            if len(data) >= 5 and data[:4] == b"OMCS":
                if time.monotonic() - self.last_reply > 2 or bool(data[4]) != self.usb:
                    log.info("Board %s", "connected to the Switch" if data[4] else "found, not plugged into a Switch")
                self.usb = bool(data[4])
                self.last_reply = time.monotonic()

    def close(self):
        self._stop.set()
        self.sock.close()


def auto_backend():
    if sys.platform == "darwin":
        return "macbt"
    return "nuxbt" if nuxbt_available() else "board"


def nuxbt_available():
    if not sys.platform.startswith("linux"):
        return False
    import importlib.util
    return any(importlib.util.find_spec(m) for m in ("nuxbt", "nxbt"))


def ensure_clean_bluez():
    """NUXBT needs BlueZ restarted without its plugins (no input plugin, compat
    mode) so this machine can pose as a controller. NUXBT 3.x keeps that
    override in /run, which is wiped at every reboot, so apply it on each start
    (we run as root here). Older NUXBT/NXBT versions handle it themselves."""
    try:
        from nuxbt.bluez import is_nuxbt_plugin_enabled, toggle_clean_bluez
    except ImportError:
        return
    try:
        if not is_nuxbt_plugin_enabled():
            log.info("Restarting Bluetooth in controller mode (BlueZ plugins off)")
            toggle_clean_bluez(True)
            time.sleep(1.5)  # let bluetoothd come back before NUXBT uses it
    except Exception as e:
        log.warning("Couldn't switch BlueZ to controller mode (%s); pairing may fail. "
                    "Try: sudo .venv/bin/nuxbt toggle", e)


class NuxbtBackend:
    """Real Switch connection through NUXBT / NXBT (Linux + BlueZ)."""

    kind = "nuxbt"

    def __init__(self, ctype, reconnect):
        ensure_clean_bluez()
        try:
            import nuxbt as lib
            self.nx = lib.Nuxbt()
        except ImportError:
            import nxbt as lib  # original project, same API
            self.nx = lib.Nxbt()
        self.lib = lib
        self.ctype = ctype
        kind = {"pro": lib.PRO_CONTROLLER, "left": lib.JOYCON_L, "right": lib.JOYCON_R}[ctype]

        addresses = self._switch_addresses() if reconnect else None
        if addresses:
            log.info("Reconnecting to paired Switch %s", ", ".join(addresses))
        else:
            log.info("Pairing: open Controllers > Change Grip/Order on the Switch")
        self.idx = self.nx.create_controller(kind, reconnect_address=addresses or None)

    def _switch_addresses(self):
        """Paired Switch addresses. nuxbt's get_switch_addresses() reads the
        'Bonded' property, which only exists on BlueZ >= 5.66; fall back to
        'Paired' on older BlueZ (e.g. 5.64 on Ubuntu 22.04)."""
        try:
            return self.nx.get_switch_addresses()
        except Exception as e:
            if "Bonded" not in str(e):
                raise
        import dbus
        bus = dbus.SystemBus()
        try:
            objs = dbus.Interface(bus.get_object("org.bluez", "/"),
                                  "org.freedesktop.DBus.ObjectManager").GetManagedObjects()
            return [str(p["Address"]).upper()
                    for p in (ifaces.get("org.bluez.Device1") for ifaces in objs.values())
                    if p and str(p.get("Alias", "")).upper() == "NINTENDO SWITCH"
                    and (p.get("Bonded", p.get("Paired", False)))]
        finally:
            bus.close()

    def status(self):
        try:
            st = self.nx.state[self.idx]
            state = st["state"]
        except Exception:  # manager not ready yet
            return "initializing"
        if state == "crashed" and not getattr(self, "_crash_logged", False):
            self._crash_logged = True
            log.error("Controller crashed:\n%s", st.get("errors"))
        return state

    def apply(self, state):
        pkt = self.nx.create_input_packet()
        for b in state["b"]:
            pkt[b] = True
        for key, (x, y, pressed) in (("L_STICK", state["ls"]), ("R_STICK", state["rs"])):
            pkt[key]["X_VALUE"] = x
            pkt[key]["Y_VALUE"] = y
            pkt[key]["PRESSED"] = bool(pressed)
        self.nx.set_controller_input(self.idx, pkt)

    def close(self):
        try:
            self.nx.remove_controller(self.idx)
        except Exception:
            pass


class Relay:
    """Holds the latest input and feeds it to the backend at a steady rate.

    Every input (the phone, each game controller) is its own source with its
    own state. The backend gets them merged: any source's buttons count, and
    each stick comes from whichever source pushes it furthest.

    NUXBT wants packets at roughly the controller's own rate (~120 Hz for a
    Pro Controller, ~60 Hz for a Joy-Con), so a thread pushes the current
    state on a fixed clock instead of only when something changes.
    """

    def __init__(self, backend):
        self.backend = backend
        self.sources = {}  # name -> [state, time of last message]
        self.state = neutral_state()
        self.lock = threading.Lock()
        self.hz = 120 if backend.ctype == "pro" else 60
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def update(self, state, source="phone"):
        with self.lock:
            self.sources[source] = [state, time.monotonic()]
            self.state = merge(s for s, _ in self.sources.values())

    def release(self, source="phone"):
        with self.lock:
            self.sources.pop(source, None)
            self.state = merge(s for s, _ in self.sources.values())

    def snapshot(self):
        with self.lock:
            return {"b": list(self.state["b"]), "ls": list(self.state["ls"]), "rs": list(self.state["rs"])}

    def _run(self):
        period = 1.0 / self.hz
        while not self._stop.is_set():
            t0 = time.monotonic()
            stale = []
            with self.lock:
                for name, entry in self.sources.items():
                    if entry[0] != neutral_state() and t0 - entry[1] > STALE_AFTER:
                        entry[0] = neutral_state()
                        stale.append(name)
                if stale:
                    self.state = merge(s for s, _ in self.sources.values())
                state = self.state
            for name in stale:
                who = ("Phone" if name == "phone" else "Device " + name[4:] if name.startswith("dev:")
                       else "Game controller " + name[3:])
                log.warning("%s went quiet; released its inputs", who)
            if getattr(self.backend, "always_send", False) or self.backend.status() in ("connected", "dry-run"):
                try:
                    self.backend.apply(state)
                except Exception as e:  # keep the loop alive
                    log.error("send failed: %s", e)
            self._stop.wait(max(0.0, period - (time.monotonic() - t0)))

    def stop(self):
        self._stop.set()
        self.thread.join(timeout=1)


def merge(states):
    """Several sources' states as one: buttons from any, sticks from the furthest."""
    states = list(states)
    if not states:
        return neutral_state()
    if len(states) == 1:
        s = states[0]
        return {"b": list(s["b"]), "ls": list(s["ls"]), "rs": list(s["rs"])}
    pressed = set().union(*(s["b"] for s in states))
    out = {"b": [b for b in BUTTONS if b in pressed]}
    for k in ("ls", "rs"):
        x, y, _ = max((s[k] for s in states), key=lambda v: v[0] * v[0] + v[1] * v[1])
        out[k] = [x, y, 1 if any(s[k][2] for s in states) else 0]
    return out


async def ws_handler(request):
    app = request.app
    ws = web.WebSocketResponse(heartbeat=5)
    await ws.prepare(request)

    # One phone drives the controller at a time; a newer phone takes over.
    old = app["conn"]["ws"]
    app["conn"]["ws"] = ws
    if old is not None and not old.closed:
        await old.send_json({"kicked": True})
        await old.close()
    app["phone"] = {"addr": request.remote, "since": time.time(), "latency": None,
                    "device": device_name(request.headers.get("User-Agent", ""))}
    log.info("%s connected from %s", app["phone"]["device"], request.remote)

    async def push_status():
        while not ws.closed:
            await ws.send_json({"status": app["backend"].status(), "type": app["backend"].ctype})
            await asyncio.sleep(1)

    pusher = asyncio.create_task(push_status())
    try:
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                data = json.loads(msg.data)
            except ValueError:
                continue
            if "ping" in data:
                await ws.send_json({"pong": data["ping"]})
                if app["conn"]["ws"] is ws and isinstance(data.get("lat"), (int, float)):
                    app["phone"]["latency"] = round(data["lat"])
                continue
            if app["conn"]["ws"] is ws:
                app["relay"].update(sanitize(data))
    finally:
        pusher.cancel()
        if app["conn"]["ws"] is ws:
            app["conn"]["ws"] = None
            app["phone"] = None
            app["relay"].release()
        log.info("Phone disconnected")
    return ws


def device_name(ua):
    for key, name in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android phone")):
        if key in ua:
            return name
    return "Phone"


# ---------------------------------------------------------------- dashboard

class LogBuffer(logging.Handler):
    """Keeps the last lines of the log for the dashboard's Details panel."""

    def __init__(self, size=200):
        super().__init__()
        self.lines = collections.deque(maxlen=size)
        self.seq = 0
        self._lock = threading.Lock()

    def emit(self, record):
        try:
            msg = record.getMessage()
        except Exception:
            msg = str(record.msg)
        with self._lock:
            self.seq += 1
            self.lines.append([self.seq, record.created, record.levelname, msg])

    def since(self, seq):
        with self._lock:
            return [l for l in self.lines if l[0] > seq], self.seq


def status_info(app):
    phone = app["phone"]
    return {"status": app["backend"].status(), "type": app["backend"].ctype,
            "phone": dict(phone, connected=True) if phone else {"connected": False},
            "pads": pads_info(app)}


def pads_info(app):
    pads = app["pads"]
    if pads is None:
        return {"supported": False, "why": app["padsWhy"]}
    return {"supported": True, "list": pads.info(), "layout": pads.layout, "note": pads.note}


async def dash_handler(request):
    """Live feed for the bridge dashboard. Any number of dashboards can watch;
    they never take the phone's place."""
    app = request.app
    ws = web.WebSocketResponse(heartbeat=10)
    await ws.prepare(request)

    async def reader():
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                data = json.loads(msg.data)
            except ValueError:
                continue
            cmd = data.get("cmd")
            if cmd == "type" and data.get("value") in TYPES:
                if data["value"] != app["backend"].ctype:
                    schedule_restart(app, ctype=data["value"], reason="Switching controller type")
            elif cmd == "pair":
                schedule_restart(app, pair=True, reason="Pairing with a new Switch")
            elif cmd == "restart":
                schedule_restart(app, reason="Restarting the bridge")
            elif cmd == "padLayout" and app["pads"] and data.get("value") in gamepads.LAYOUTS:
                app["pads"].set_layout(data["value"])
                save_settings({"padLayout": data["value"]})
                await ws.send_json(status_info(app))
            elif cmd and cmd.startswith("dev") and app["devices"]:
                await device_cmd(app, ws, cmd, data)

    task = asyncio.create_task(reader())
    try:
        await ws.send_json({"hello": app["info"]})
        seq, last_input, last_status, last_pads, last_devs, told = 0, None, 0.0, None, None, False
        while not ws.closed:
            lines, seq = app["logs"].since(seq)
            if lines:
                await ws.send_json({"log": lines})
            state = app["relay"].snapshot()
            if state != last_input:
                last_input = state
                await ws.send_json({"input": state})
            pads = pads_info(app)
            if pads != last_pads:
                last_pads = pads
                await ws.send_json({"pads": pads})
            devs = devices_info(app, ws)
            if devs != last_devs:
                last_devs = devs
                await ws.send_json({"devices": devs})
            now = time.monotonic()
            if now - last_status >= 1:
                last_status = now
                await ws.send_json(status_info(app))
            if app["restarting"] and not told:
                told = True
                await ws.send_json({"restarting": app["restarting"]})
            await asyncio.sleep(1 / 30)
    except (ConnectionResetError, RuntimeError):
        pass
    finally:
        task.cancel()
        if app["devices"]:
            app["devices"].unwatch(id(ws))
    return ws


def devices_info(app, ws):
    if app["devices"] is None:
        return {"supported": False, "why": app["devicesWhy"]}
    return app["devices"].info(watching=app["devices"].watchers.get(id(ws)))


async def device_cmd(app, ws, cmd, data):
    """Connect Anything: the Devices card's buttons."""
    devs = app["devices"]
    dev_id = str(data.get("id", ""))
    loop = asyncio.get_running_loop()
    if cmd == "devWatch":           # show this device's raw input (None to stop)
        await loop.run_in_executor(None, devs.watch, id(ws), dev_id)
    elif cmd == "devSetup":
        err = await loop.run_in_executor(None, devs.begin_setup, dev_id)
        if err:
            await ws.send_json({"toast": err})
    elif cmd == "devStep" and data.get("action") in ("skip", "back", "finish", "cancel"):
        devs.setup_cmd(data["action"])
    elif cmd == "devForget":
        devs.forget(dev_id)
    elif cmd == "devEnable":
        devs.set_enabled(dev_id, bool(data.get("on")))


def schedule_restart(app, ctype=None, pair=False, reason="Restarting"):
    """Restart in place (same PID, same sudo/systemd context) with new options.

    Re-running the process is cleaner than rebuilding NUXBT's controller
    manager inside a live process. The phone and dashboards reconnect by
    themselves.
    """
    if app["restarting"]:
        return
    app["restarting"] = reason
    args = app["args"]
    ctype = ctype or app["backend"].ctype
    if ctype != app["backend"].ctype:
        save_settings({"type": ctype})
    argv = [sys.executable, os.path.abspath(__file__), "--port", str(args.port), "--type", ctype,
            "--backend", args.backend, "--board", args.board]
    if args.dry_run:
        argv.append("--dry-run")
    if pair:
        argv.append("--pair")
    log.info("%s…", reason)

    def do_exec():
        try:
            app["relay"].stop()
            if app["pads"]:
                app["pads"].close()
            if app["devices"]:
                app["devices"].close()
            app["backend"].close()
        finally:
            atexit._run_exitfuncs()  # lets NUXBT stop its helper processes
            logging.shutdown()
            os.execv(sys.executable, argv)

    asyncio.get_running_loop().call_later(0.4, do_exec)


def load_settings():
    try:
        with open(SETTINGS_FILE) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(data):
    try:
        merged = dict(load_settings(), **data)
        with open(SETTINGS_FILE, "w") as f:
            json.dump(merged, f, indent=2)
    except OSError as e:
        log.warning("Could not save settings: %s", e)


def page(name):
    async def handler(request):
        return web.FileResponse(os.path.join(WEB_DIR, name), headers={"Cache-Control": "no-cache"})
    return handler


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # no packet is sent; picks the LAN interface
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def qr_matrix(url):
    """QR code as rows of 0/1, drawn by the dashboard. None without qrcode."""
    try:
        import qrcode
    except ImportError:
        return None
    qr = qrcode.QRCode(border=0, error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(url)
    qr.make(fit=True)
    return [[1 if c else 0 for c in row] for row in qr.get_matrix()]


def print_link(url, dash_url):
    bold, dim, off = ("\033[1m", "\033[2m", "\033[0m") if sys.stdout.isatty() else ("", "", "")
    print(f"\n  {bold}Phone Pad bridge{off}\n")
    print(f"  Phone controller   {bold}{url}{off}   {dim}(open on your iPhone, same Wi-Fi){off}")
    print(f"  Bridge dashboard   {bold}{dash_url}{off}\n")
    try:
        import qrcode  # optional: pip install qrcode
        qr = qrcode.QRCode(border=1)
        qr.add_data(url)
        qr.print_ascii(invert=True)
    except ImportError:
        print("  (pip install qrcode to show a scannable QR code here)\n")
    print(f"  {dim}Press Ctrl+C to stop.{off}\n")


def exit_with_parent():
    """Started by the Mac app: stop if the app goes away (crash, force quit)."""
    parent = os.environ.get("CONNECT_ANYTHING_PARENT")
    if not parent:
        return

    def watch():
        while True:
            time.sleep(1)
            if os.getppid() != int(parent):
                log.info("The app closed; stopping the bridge")
                os.kill(os.getpid(), signal.SIGTERM)
                return
    threading.Thread(target=watch, daemon=True).start()


def main():
    p = argparse.ArgumentParser(description="Use your iPhone as a Switch controller.")
    p.add_argument("--type", choices=TYPES, default=None,
                   help="controller to emulate (default: last one chosen in the dashboard, "
                        "else pro, which works in every game)")
    p.add_argument("--port", type=int, default=8080)
    p.add_argument("--dry-run", action="store_true",
                   help="no Switch/Bluetooth; log input instead (to test the phone page)")
    p.add_argument("--pair", action="store_true",
                   help="nuxbt: ignore saved Switches and pair from scratch")
    p.add_argument("--backend", choices=("auto", "macbt", "nuxbt", "board"), default="auto",
                   help="macbt: this Mac's Bluetooth (experimental); nuxbt: this machine's "
                        "Bluetooth (Linux); board: a Pico W in the Switch dock (any OS). "
                        "auto: macbt on macOS, nuxbt on Linux if installed, else board")
    p.add_argument("--board", default="onemorecontroller.local",
                   help="the board's address (default: onemorecontroller.local)")
    args = p.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    exit_with_parent()
    logs = LogBuffer()
    logging.getLogger().addHandler(logs)

    saved = load_settings().get("type")
    args.type = args.type or (saved if saved in TYPES else "pro")

    url = f"http://{lan_ip()}:{args.port}"
    print_link(url, url + "/bridge")

    if args.backend == "auto":
        args.backend = auto_backend()
    if args.dry_run:
        backend = DryRunBackend(args.type)
    elif args.backend == "board":
        backend = BoardBackend(args.board)
    elif args.backend == "macbt":
        import macbt
        if not macbt.available():
            sys.exit("The Mac Bluetooth backend needs PyObjC: pip install pyobjc-framework-IOBluetooth")
        if args.type != "pro":
            log.info("The Mac backend emulates a Pro Controller only; ignoring --type %s", args.type)
            args.type = "pro"
        backend = macbt.MacBluetoothBackend(
            "pro", switch_address=load_settings().get("macSwitch"), pairing=args.pair,
            on_paired=lambda addr: save_settings({"macSwitch": addr}))
    else:
        backend = NuxbtBackend(args.type, not args.pair)
    app = web.Application()
    app["args"] = args
    app["backend"] = backend
    app["relay"] = Relay(backend)
    app["padsWhy"] = gamepads.supported()
    app["pads"] = None
    if app["padsWhy"] is None:
        app["pads"] = gamepads.Gamepads(app["relay"], layout=load_settings().get("padLayout", "position"))
        app["pads"].start()
    else:
        log.info("Game controllers off: %s", app["padsWhy"])
    # Connect Anything: every other input device, mapped in the dashboard.
    app["devicesWhy"] = devices.supported()
    app["devices"] = None
    if app["devicesWhy"] is None:
        app["devices"] = devices.Devices(
            app["relay"], taken=lambda: {p["name"] for p in (app["pads"].info() if app["pads"] else [])})
        app["devices"].start()
    else:
        log.info("Other devices off: %s", app["devicesWhy"])
    app["conn"] = {"ws": None}
    app["phone"] = None
    app["logs"] = logs
    app["restarting"] = None
    app["info"] = {"url": url, "host": socket.gethostname().split(".")[0],
                   "dryRun": args.dry_run, "qr": qr_matrix(url),
                   "backend": backend.kind, "board": args.board}
    app.router.add_get("/", page("index.html"))
    app.router.add_get("/bridge", page("bridge.html"))
    app.router.add_get("/ws", ws_handler)
    app.router.add_get("/ws/dash", dash_handler)
    app.router.add_static("/", WEB_DIR)

    async def cleanup(app):
        if app["pads"]:
            app["pads"].close()
        if app["devices"]:
            app["devices"].close()
        app["relay"].stop()
        backend.close()
    app.on_cleanup.append(cleanup)

    web.run_app(app, host="0.0.0.0", port=args.port, print=None, access_log=None)


if __name__ == "__main__":
    main()
