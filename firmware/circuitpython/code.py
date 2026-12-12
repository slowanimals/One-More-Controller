"""One More Controller board: a Pico W that is a wired Switch controller.

Plugged into the Switch (dock USB port, or a USB-C adapter), it receives the
controller state from the bridge over Wi-Fi and passes it to the Switch.

Packet from the bridge (UDP port 47810, 12 bytes):
    b"OMC1", seq, buttons lo, buttons hi, hat, lx, ly, rx, ry
Reply to the bridge (twice a second, to whoever sent the last packet):
    b"OMCS", usb_connected (0/1), firmware version
If packets stop for half a second, every input is released.
"""
import os
import time

import mdns
import socketpool
import supervisor
import usb_hid
import wifi

VERSION = 1
PORT = 47810
TIMEOUT = 0.5
NEUTRAL = bytes((0, 0, 8, 128, 128, 128, 128, 0))
HOSTNAME = os.getenv("OMC_HOSTNAME") or "onemorecontroller"

gamepad = None
for device in usb_hid.devices:
    if device.usage_page == 0x01 and device.usage == 0x05:
        gamepad = device


def connect_wifi():
    ssid = os.getenv("CIRCUITPY_WIFI_SSID")
    password = os.getenv("CIRCUITPY_WIFI_PASSWORD")
    while not wifi.radio.connected:
        try:
            wifi.radio.connect(ssid, password)
        except Exception as e:  # wrong password, out of range: keep trying
            print("Wi-Fi:", e)
            time.sleep(3)
    try:  # power saving adds tens of ms of latency on the Pico W
        wifi.radio.power_management = wifi.PowerManagement.NONE
    except Exception:
        pass
    print("Wi-Fi connected:", wifi.radio.ipv4_address)


connect_wifi()
mdns_server = mdns.Server(wifi.radio)
mdns_server.hostname = HOSTNAME  # the bridge finds us as onemorecontroller.local
mdns_server.advertise_service(service_type="_onemorecontroller", protocol="_udp", port=PORT)

pool = socketpool.SocketPool(wifi.radio)
sock = pool.socket(pool.AF_INET, pool.SOCK_DGRAM)
sock.bind(("0.0.0.0", PORT))
sock.setblocking(False)

buf = bytearray(64)
report = bytearray(NEUTRAL)
peer = None
last_packet = 0.0
last_reply = 0.0
released = True


def send(r):
    if gamepad is not None and supervisor.runtime.usb_connected:
        try:
            gamepad.send_report(r)
        except Exception:
            pass


while True:
    fresh = False
    while True:  # read everything waiting; only the newest state matters
        try:
            n, addr = sock.recvfrom_into(buf)
        except OSError:
            break
        if n >= 12 and buf[0:4] == b"OMC1":
            report[0] = buf[5]
            report[1] = buf[6]
            report[2] = buf[7] if buf[7] <= 8 else 8
            report[3:7] = buf[8:12]
            peer = addr
            fresh = True

    now = time.monotonic()
    if fresh:
        last_packet = now
        released = False
        send(report)
    elif not released and now - last_packet > TIMEOUT:
        send(NEUTRAL)  # bridge or Wi-Fi went quiet: let go of everything
        released = True

    if peer is not None and now - last_reply > 0.5:
        last_reply = now
        try:
            sock.sendto(b"OMCS" + bytes((1 if supervisor.runtime.usb_connected else 0, VERSION)), peer)
        except OSError:
            pass

    if not wifi.radio.connected:
        send(NEUTRAL)
        released = True
        connect_wifi()
