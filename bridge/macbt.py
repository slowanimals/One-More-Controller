"""Mac Bluetooth backend: the Mac itself poses as a Pro Controller.

Experimental. It uses Apple's IOBluetooth framework (through PyObjC) the way
joycontrol-macos did: publish a gamepad HID service record, accept the
Switch's connections on the HID channels (L2CAP PSM 17 and 19), and speak the
Switch controller protocol (switchproto, from NUXBT) on them. Once paired, it
reconnects by itself, opening the channels from the Mac's side.

What macOS doesn't allow (checked on macOS 15): changing the Bluetooth class
of device. The Mac stays a "computer" to the Switch; whether the Switch minds
can only be found out with a Switch.

All IOBluetooth work happens on one thread that runs its own run loop.
"""
import collections
import ctypes
import logging
import subprocess
import threading
import time

from switchproto import ControllerProtocol, ControllerTypes

log = logging.getLogger("bridge")

PSM_CONTROL, PSM_INTERRUPT = 17, 19
LOOP_HZ = 132          # NUXBT's controller loop rate
PAIRING_HZ = 15        # the Switch answers best at this rate while pairing
KEEPALIVE = 1.0        # resend an unchanged report this often

# Pro Controller HID report descriptor (from NUXBT's SDP record).
HID_DESCRIPTOR = bytes.fromhex(
    "05010905a1010601ff8521092175089530810285300930750895308102853109317508966901"
    "810285320932750896690181028533093375089669018102853f05091901291015002501750195"
    "108102050109391500250775049501814205097504950181010501093009310933093416000027"
    "ffff00007510950481020601ff850109017508953091028510091075089530910285110911750895"
    "30910285120912750895309102c0")

# Button bits in the three button bytes of a standard input report.
UPPER = {"Y": 0, "X": 1, "B": 2, "A": 3, "JCR_SR": 4, "JCR_SL": 5, "R": 6, "ZR": 7}
SHARED = {"MINUS": 0, "PLUS": 1, "HOME": 4, "CAPTURE": 5}
LOWER = {"DPAD_DOWN": 0, "DPAD_UP": 1, "DPAD_RIGHT": 2, "DPAD_LEFT": 3,
         "JCL_SR": 4, "JCL_SL": 5, "L": 6, "ZL": 7}
# Stick calibration the protocol reports to the Switch (NUXBT's values).
CAL = {
    "ls": dict(cx=2159, cy=1916, nx=1466, px=1517, ny=1583, py=1465),
    "rs": dict(cx=2070, cy=2013, nx=1522, px=1414, ny=1531, py=1510),
}


def stick_bytes(which, x, y):
    """Phone stick (-100..100, y up) to the 3 packed 12-bit bytes."""
    c = CAL[which]
    fx, fy = x / 100, y / 100
    vx = round(c["cx"] + fx * (c["px"] if fx >= 0 else c["nx"]))
    vy = round(c["cy"] + fy * (c["py"] if fy >= 0 else c["ny"]))
    return [vx & 0xFF, ((vy & 0xF) << 4) | (vx >> 8), vy >> 4]


def button_bytes(state):
    upper = shared = lower = 0
    for b in state["b"]:
        if b in UPPER:
            upper |= 1 << UPPER[b]
        elif b in SHARED:
            shared |= 1 << SHARED[b]
        elif b in LOWER:
            lower |= 1 << LOWER[b]
    if state["rs"][2]:
        shared |= 1 << 2
    if state["ls"][2]:
        shared |= 1 << 3
    return upper, shared, lower


def read_pointer(data, length):
    """PyObjC passes the void* from IOBluetooth as a plain address (int)."""
    if isinstance(data, int):
        return ctypes.string_at(data, length)
    if hasattr(data, "as_buffer"):
        return bytes(data.as_buffer(length))
    return bytes(data[:length])


def available():
    try:
        import IOBluetooth  # noqa: F401  (pip install pyobjc-framework-IOBluetooth)
        return True
    except ImportError:
        return False


def open_bluetooth_settings():
    """The Mac is only discoverable while Bluetooth settings are open."""
    for url in ("x-apple.systempreferences:com.apple.BluetoothSettings",
                "x-apple.systempreferences:com.apple.preferences.Bluetooth"):
        if subprocess.call(["open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0:
            return


class MacBluetoothBackend:
    kind = "macbt"

    def __init__(self, ctype, switch_address=None, on_paired=None, pairing=False):
        self.ctype = ctype
        self.switch_address = None if pairing else switch_address
        self.on_paired = on_paired
        self._state = None
        self._status = "initializing"
        self._stop = threading.Event()
        self.mac_name = ""
        threading.Thread(target=self._run, name="macbt", daemon=True).start()

    # -- called from other threads --------------------------------------
    def status(self):
        return self._status

    def apply(self, state):
        self._state = state  # read by the Bluetooth thread on its next tick

    def close(self):
        self._stop.set()

    # -- Bluetooth thread -------------------------------------------------
    def _run(self):
        try:
            self._setup()
        except Exception as e:
            log.exception("Mac Bluetooth setup failed: %s", e)
            self._status = "crashed"
            return
        from Foundation import NSDate, NSDefaultRunLoopMode, NSRunLoop
        loop = NSRunLoop.currentRunLoop()
        next_tick = time.monotonic()
        while not self._stop.is_set():
            loop.runMode_beforeDate_(NSDefaultRunLoopMode, NSDate.dateWithTimeIntervalSinceNow_(0.002))
            now = time.monotonic()
            if now >= next_tick:
                next_tick = now + self._tick(now)
        self._teardown()

    def _setup(self):
        import IOBluetooth
        import objc
        from Foundation import NSObject

        self.IOB = IOBluetooth
        hc = IOBluetooth.IOBluetoothHostController.defaultController()
        if hc is None or hc.powerState() != 1:
            raise RuntimeError("Bluetooth is off: turn it on in Control Center")
        self.mac_address = hc.addressAsString().replace("-", ":").upper()
        self.mac_name = hc.nameAsString() or ""

        backend = self

        def guarded(fn):
            # An exception escaping into IOBluetooth aborts the whole process.
            def call(*a):
                try:
                    fn(*a)
                except Exception:
                    log.exception("Bluetooth callback failed")
            return call

        class Delegate(NSObject):
            def channelOpened_channel_(self, notification, channel):
                guarded(backend._incoming)(channel)
            channelOpened_channel_ = objc.selector(channelOpened_channel_, signature=b"v@:@@")

            def l2capChannelData_data_length_(self, channel, data, length):
                guarded(backend._data)(channel, data, length)
            l2capChannelData_data_length_ = objc.selector(l2capChannelData_data_length_, signature=b"v@:@^vQ")

            def l2capChannelOpenComplete_status_(self, channel, status):
                guarded(backend._open_complete)(channel, status)
            l2capChannelOpenComplete_status_ = objc.selector(l2capChannelOpenComplete_status_, signature=b"v@:@i")

            def l2capChannelClosed_(self, channel):
                guarded(backend._closed)(channel)
            l2capChannelClosed_ = objc.selector(l2capChannelClosed_, signature=b"v@:@")

        self.delegate = Delegate.alloc().init()
        self.record = IOBluetooth.IOBluetoothSDPServiceRecord.publishedServiceRecordWithDictionary_(self._sdp_record())
        if self.record is None:
            raise RuntimeError("macOS refused the gamepad service record")
        incoming = IOBluetooth.kIOBluetoothUserNotificationChannelDirectionIncoming
        self.listeners = [
            IOBluetooth.IOBluetoothL2CAPChannel.registerForChannelOpenNotifications_selector_withPSM_direction_(
                self.delegate, b"channelOpened:channel:", psm, incoming)
            for psm in (PSM_CONTROL, PSM_INTERRUPT)]
        if not all(self.listeners):
            raise RuntimeError("macOS refused to listen on the controller channels")

        self.ctrl = self.itr = None
        self.replies = collections.deque(maxlen=8)
        self.protocol = None
        self.paired = False
        self.last_sent = None
        self.last_send_time = 0.0
        self.next_reconnect = 0.0
        self.got_reply = False
        if self.switch_address:
            self._status = "reconnecting"
            log.info("Reconnecting to the paired Switch %s", self.switch_address)
        else:
            self._status = "connecting"
            log.info("Pairing: on the Switch open Controllers > Change Grip/Order. "
                     "Keep Bluetooth settings open on this Mac so the Switch can find it (%s).",
                     self.mac_name)
            open_bluetooth_settings()

    def _sdp_record(self):
        IOB = self.IOB

        def u(size, value):
            return {"DataElementType": 1, "DataElementSize": size, "DataElementValue": value}

        def boolean(v):
            return {"DataElementType": 5, "DataElementSize": 1, "DataElementValue": 1 if v else 0}

        uuid = IOB.IOBluetoothSDPUUID.uuid16_
        from Foundation import NSData
        return {
            "0001 - ServiceClassIDList": [uuid(0x1124)],
            "0004 - ProtocolDescriptorList": [[uuid(0x0100), u(2, PSM_CONTROL)], [uuid(0x0011)]],
            "0005 - BrowseGroupList*": [uuid(0x1002)],
            "0006 - LanguageBaseAttributeIDList*": [u(2, 0x656E), u(2, 0x006A), u(2, 0x0100)],
            "0009 - BluetoothProfileDescriptorList": [[uuid(0x1124), u(2, 0x0101)]],
            "000D - AdditionalProtocolDescriptorLists": [[[uuid(0x0100), u(2, PSM_INTERRUPT)], [uuid(0x0011)]]],
            "0100 - ServiceName*": "Wireless Gamepad",
            "0101 - ServiceDescription*": "Gamepad",
            "0102 - ProviderName*": "Nintendo",
            "0201 - HIDParserVersion": u(2, 0x0111),
            "0202 - HIDDeviceSubclass": u(1, 0x08),
            "0203 - HIDCountryCode": u(1, 0x21),
            "0204 - HIDVirtualCable": boolean(True),
            "0205 - HIDReconnectInitiate": boolean(True),
            # The descriptor must be an explicitly typed string element: macOS
            # rejects the whole record if it's given as bare NSData.
            "0206 - HIDDescriptorList": [[u(1, 0x22), {
                "DataElementType": 4, "DataElementSize": len(HID_DESCRIPTOR),
                "DataElementValue": NSData.dataWithBytes_length_(HID_DESCRIPTOR, len(HID_DESCRIPTOR))}]],
            "0207 - HIDLANGIDBaseList": [[u(2, 0x0409), u(2, 0x0100)]],
            "020B - HIDProfileVersion": u(2, 0x0100),
            "020C - HIDSupervisionTimeout": u(2, 0x0C80),
            "020D - HIDNormallyConnectable": boolean(False),
            "020E - HIDBootDevice": boolean(False),
        }

    def _new_connection(self):
        self.protocol = ControllerProtocol(ControllerTypes.PRO_CONTROLLER, self.mac_address)
        self.replies.clear()
        self.paired = False
        self.got_reply = False
        self.last_sent = None

    def _incoming(self, channel):
        psm = channel.PSM()
        addr = channel.device().addressString().replace("-", ":").upper()
        channel.setDelegate_(self.delegate)
        log.info("Switch %s opened channel %d", addr, psm)
        if psm == PSM_CONTROL:
            self.ctrl = channel
        elif psm == PSM_INTERRUPT:
            self.itr = channel
            self.switch_address = addr
            self._new_connection()

    def _open_complete(self, channel, status):
        if status != 0:
            log.info("Channel %d to the Switch failed (0x%x)", channel.PSM(), status & 0xFFFFFFFF)
            self._drop()
            return
        if channel.PSM() == PSM_CONTROL and self.itr is None:
            self._open_outgoing(PSM_INTERRUPT)
        elif channel.PSM() == PSM_INTERRUPT:
            log.info("Reconnected to the Switch")
            self._new_connection()

    def _data(self, channel, data, length):
        if channel is not self.itr and not (self.itr and channel.isEqual_(self.itr)):
            return
        self.replies.append(read_pointer(data, length))

    def _closed(self, channel):
        log.info("The Switch closed channel %d", channel.PSM())
        self._drop()

    def _drop(self):
        for ch in (self.itr, self.ctrl):
            try:
                if ch is not None:
                    ch.setDelegate_(None)
                    ch.closeChannel()
            except Exception:
                pass
        self.itr = self.ctrl = None
        self.protocol = None
        self._status = "reconnecting" if self.switch_address else "connecting"
        self.next_reconnect = time.monotonic() + 1.0

    def _open_outgoing(self, psm):
        dev = self.IOB.IOBluetoothDevice.deviceWithAddressString_(self.switch_address)
        if dev is None:
            return
        err, channel = dev.openL2CAPChannelAsync_withPSM_delegate_(None, psm, self.delegate)
        if err != 0 or channel is None:
            log.info("Couldn't open channel %d to the Switch (0x%x)", psm, err & 0xFFFFFFFF)
            return
        if psm == PSM_CONTROL:
            self.ctrl = channel
        else:
            self.itr = channel

    def _tick(self, now):
        """One controller cycle. Returns seconds until the next one."""
        if self.itr is None or self.protocol is None or not self.itr.isOpen():
            if self.switch_address and self.ctrl is None and now >= self.next_reconnect:
                self.next_reconnect = now + 3.0
                self._open_outgoing(PSM_CONTROL)
            return 0.05

        reply = self.replies.popleft() if self.replies else None
        if reply:
            self.got_reply = True
        p = self.protocol
        p.process_commands(reply)

        if not self.paired:
            if reply and len(reply) > 45 and p.vibration_enabled and p.player_number:
                self.paired = True
                self._status = "connected"
                log.info("Connected to the Switch as a Pro Controller (player %s)", p.player_number)
                if self.on_paired:
                    self.on_paired(self.switch_address)
            msg = p.get_report()
            self._send(msg, now)
            return 1 / PAIRING_HZ if self.got_reply else 1.0

        state = self._state
        active = False
        if state is not None:
            upper, shared, lower = button_bytes(state)
            p.set_button_inputs(upper, shared, lower)
            p.set_left_stick_inputs(stick_bytes("ls", *state["ls"][:2]))
            p.set_right_stick_inputs(stick_bytes("rs", *state["rs"][:2]))
            active = bool(state["b"] or any(state["ls"]) or any(state["rs"]))
        msg = p.get_report()
        if active or reply or msg[3:] != self.last_sent or now - self.last_send_time >= KEEPALIVE:
            self._send(msg, now)
        return 1 / LOOP_HZ

    def _send(self, msg, now):
        try:
            err = self.itr.writeAsync_length_refcon_(msg, len(msg), None)
        except Exception as e:
            err = e
        if err not in (0, None):
            log.debug("send failed: %s", err)
            return
        self.last_sent = msg[3:]
        self.last_send_time = now

    def _teardown(self):
        self._drop()
        for n in getattr(self, "listeners", []):
            try:
                n.unregister()
            except Exception:
                pass
        if getattr(self, "record", None) is not None:
            self.record.removeServiceRecord()
