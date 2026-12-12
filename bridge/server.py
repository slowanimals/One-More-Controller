#!/usr/bin/env python3
"""
Switch Phone Pad bridge.

Serves the phone controller page and relays touches from the phone (over
WebSocket, on your Wi-Fi) to a Nintendo Switch. The Bluetooth part is done by
NUXBT (or the older NXBT), which makes this machine's Bluetooth adapter look
like a Pro Controller or Joy-Con to the Switch.

    sudo python3 server.py                  # Pro Controller (recommended)
    sudo python3 server.py --type left      # single left Joy-Con
    python3 server.py --dry-run             # no Switch: just log input (any OS)
"""
import argparse
import asyncio
import json
import logging
import os
import socket
import threading
import time

from aiohttp import WSMsgType, web

log = logging.getLogger("bridge")

WEB_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web"))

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


class NuxbtBackend:
    """Real Switch connection through NUXBT / NXBT (Linux + BlueZ)."""

    kind = "nuxbt"

    def __init__(self, ctype, reconnect):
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
    """Holds the latest phone state and feeds it to the backend at a steady rate.

    NUXBT wants packets at roughly the controller's own rate (~120 Hz for a
    Pro Controller, ~60 Hz for a Joy-Con), so a thread pushes the current
    state on a fixed clock instead of only when something changes.
    """

    def __init__(self, backend):
        self.backend = backend
        self.state = neutral_state()
        self.last_msg = 0.0
        self.lock = threading.Lock()
        self.hz = 120 if backend.ctype == "pro" else 60
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def update(self, state):
        with self.lock:
            self.state = state
            self.last_msg = time.monotonic()

    def release(self):
        with self.lock:
            self.state = neutral_state()

    def _run(self):
        period = 1.0 / self.hz
        stale = False
        while not self._stop.is_set():
            t0 = time.monotonic()
            with self.lock:
                if self.state != neutral_state() and t0 - self.last_msg > STALE_AFTER:
                    self.state = neutral_state()
                    stale = True
                state = self.state
            if stale:
                log.warning("Phone went quiet; released all inputs")
                stale = False
            if self.backend.status() in ("connected", "dry-run"):
                try:
                    self.backend.apply(state)
                except Exception as e:  # keep the loop alive
                    log.error("send failed: %s", e)
            self._stop.wait(max(0.0, period - (time.monotonic() - t0)))

    def stop(self):
        self._stop.set()
        self.thread.join(timeout=1)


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
    log.info("Phone connected from %s", request.remote)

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
                continue
            if app["conn"]["ws"] is ws:
                app["relay"].update(sanitize(data))
    finally:
        pusher.cancel()
        if app["conn"]["ws"] is ws:
            app["conn"]["ws"] = None
            app["relay"].release()
        log.info("Phone disconnected")
    return ws


async def index(request):
    return web.FileResponse(os.path.join(WEB_DIR, "index.html"),
                            headers={"Cache-Control": "no-cache"})


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # no packet is sent; picks the LAN interface
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def print_link(url):
    print("\n  Open this on your iPhone (same Wi-Fi):\n\n    " + url + "\n")
    try:
        import qrcode  # optional: pip install qrcode
        qr = qrcode.QRCode(border=1)
        qr.add_data(url)
        qr.print_ascii(invert=True)
    except ImportError:
        print("  (pip install qrcode to show a scannable QR code here)\n")


def main():
    p = argparse.ArgumentParser(description="Use your iPhone as a Switch controller.")
    p.add_argument("--type", choices=("pro", "left", "right"), default="pro",
                   help="controller to emulate (default: pro, works in every game)")
    p.add_argument("--port", type=int, default=8080)
    p.add_argument("--dry-run", action="store_true",
                   help="no Switch/Bluetooth; log input instead (to test the phone page)")
    p.add_argument("--pair", action="store_true",
                   help="ignore saved Switches and pair from scratch")
    args = p.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")

    backend = DryRunBackend(args.type) if args.dry_run else NuxbtBackend(args.type, not args.pair)
    app = web.Application()
    app["backend"] = backend
    app["relay"] = Relay(backend)
    app["conn"] = {"ws": None}
    app.router.add_get("/", index)
    app.router.add_get("/ws", ws_handler)
    app.router.add_static("/", WEB_DIR)

    async def cleanup(app):
        app["relay"].stop()
        backend.close()
    app.on_cleanup.append(cleanup)

    print_link(f"http://{lan_ip()}:{args.port}")
    web.run_app(app, host="0.0.0.0", port=args.port, print=None, access_log=None)


if __name__ == "__main__":
    main()
