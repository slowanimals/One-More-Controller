"""Runs once at power-up, before USB starts.

Makes the Pico W show up as a wired Switch controller and nothing else. The
Switch can refuse a USB device that also offers a drive or a serial port, so
those are turned off.

To get the CIRCUITPY drive back (to change Wi-Fi settings or update files):
connect GP0 (pin 1) to GND (pin 3) with a jumper wire or a paperclip while you
plug the board into your computer. Remove it afterwards.
"""
import board
import digitalio
import storage
import supervisor
import usb_cdc
import usb_hid
import usb_midi

# HID report descriptor of a HORI-style wired Switch pad: 16 buttons, a hat,
# four 8-bit axes, one vendor byte; 8-byte input reports, no report ID.
REPORT_DESCRIPTOR = bytes((
    0x05, 0x01,        # Usage Page (Generic Desktop)
    0x09, 0x05,        # Usage (Game Pad)
    0xA1, 0x01,        # Collection (Application)
    0x15, 0x00, 0x25, 0x01, 0x35, 0x00, 0x45, 0x01,
    0x75, 0x01, 0x95, 0x10,             # 16 x 1 bit
    0x05, 0x09, 0x19, 0x01, 0x29, 0x10,  # Buttons 1..16
    0x81, 0x02,                          # Input (Data, Var, Abs)
    0x05, 0x01, 0x25, 0x07, 0x46, 0x3B, 0x01,
    0x75, 0x04, 0x95, 0x01, 0x65, 0x14,
    0x09, 0x39,                          # Hat switch
    0x81, 0x42,                          # Input (Data, Var, Abs, Null)
    0x65, 0x00, 0x95, 0x01, 0x81, 0x01,  # 4-bit padding
    0x26, 0xFF, 0x00, 0x46, 0xFF, 0x00,
    0x09, 0x30, 0x09, 0x31, 0x09, 0x32, 0x09, 0x35,  # X, Y, Z, Rz
    0x75, 0x08, 0x95, 0x04, 0x81, 0x02,
    0x06, 0x00, 0xFF, 0x09, 0x20, 0x95, 0x01, 0x81, 0x02,  # vendor byte
    0x0A, 0x21, 0x26, 0x95, 0x08, 0x91, 0x02,  # 8-byte output report
    0xC0,              # End Collection
))

edit_pin = digitalio.DigitalInOut(board.GP0)
edit_pin.switch_to_input(pull=digitalio.Pull.UP)
editing = not edit_pin.value  # GP0 held to GND
edit_pin.deinit()

if not editing:
    storage.disable_usb_drive()
    usb_cdc.disable()
    usb_midi.disable()
    # The Switch recognises this vendor/product pair as a wired controller.
    supervisor.set_usb_identification("HORI CO.,LTD.", "POKKEN CONTROLLER", 0x0F0D, 0x0092)
    usb_hid.enable((usb_hid.Device(
        report_descriptor=REPORT_DESCRIPTOR,
        usage_page=0x01, usage=0x05,
        report_ids=(0,), in_report_lengths=(8,), out_report_lengths=(8,),
    ),))
