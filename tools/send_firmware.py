#!/usr/bin/env python3
"""
send_firmware.py - send an application .bin to the STM32F411 UART bootloader.

NOTE: written to match the protocol in Core/Src/main.c, but NOT tested on
hardware yet.

Protocol (see README.md):
  1. After reset the bootloader sends "BOOT\\r\\n".
  2. Within 5 s, send the single byte 'U'.
  3. Send the firmware size as 4 raw bytes, little-endian.
  4. Wait while the bootloader unlocks and erases flash (about 4-5 s,
     the LED changes state once per step).
  5. Send the firmware bytes. The bootloader writes them to 0x08008000
     and then jumps to the application.

Usage:
  pip install pyserial
  python send_firmware.py COM5 app.bin
  python send_firmware.py /dev/ttyUSB0 app.bin --erase-wait 6
"""

import argparse
import struct
import sys
import time

import serial  # pyserial

APP_MAX_SIZE = 16 * 1024  # the bootloader only erases sector 2 (16 KB)


def wait_for_boot(port, timeout_s):
    """Wait until the bootloader prints BOOT after a reset."""
    print("Press RESET on the board now...")
    buf = b""
    end = time.time() + timeout_s
    while time.time() < end:
        chunk = port.read(64)
        if chunk:
            buf += chunk
            if b"BOOT" in buf:
                return True
    return False


def main():
    parser = argparse.ArgumentParser(description="Send a .bin to the STM32F411 UART bootloader")
    parser.add_argument("port", help="serial port, e.g. COM5 or /dev/ttyUSB0")
    parser.add_argument("binfile", help="application binary linked at 0x08008000")
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--reset-timeout", type=float, default=30.0,
                        help="seconds to wait for BOOT after you press reset")
    parser.add_argument("--erase-wait", type=float, default=6.0,
                        help="seconds to wait after sending the size, before sending data")
    parser.add_argument("--chunk", type=int, default=64,
                        help="bytes sent per write")
    parser.add_argument("--chunk-delay", type=float, default=0.005,
                        help="pause in seconds between chunks")
    args = parser.parse_args()

    with open(args.binfile, "rb") as f:
        data = f.read()

    size = len(data)
    print(f"Firmware: {args.binfile}, {size} bytes")
    if size == 0:
        sys.exit("File is empty.")
    if size > APP_MAX_SIZE:
        print(f"WARNING: {size} bytes is more than {APP_MAX_SIZE} bytes. "
              "The bootloader only erases sector 2 (16 KB), so the part "
              "above 0x0800C000 may not be written correctly.")

    with serial.Serial(args.port, args.baud, timeout=0.1) as port:
        port.reset_input_buffer()

        if not wait_for_boot(port, args.reset_timeout):
            sys.exit("Did not see BOOT from the board.")
        print("Bootloader found, starting update.")

        port.write(b"U")
        port.flush()
        time.sleep(0.05)

        port.write(struct.pack("<I", size))
        port.flush()

        print(f"Waiting {args.erase_wait:.1f} s for unlock and erase...")
        time.sleep(args.erase_wait)

        sent = 0
        while sent < size:
            part = data[sent:sent + args.chunk]
            port.write(part)
            port.flush()
            sent += len(part)
            if args.chunk_delay:
                time.sleep(args.chunk_delay)
            print(f"\rSent {sent}/{size} bytes", end="", flush=True)
        print()

        print("Done. The bootloader now checks, locks flash and jumps to the app "
              "(about 3 s of LED steps).")

        # Show anything the application prints for a few seconds.
        end = time.time() + 5
        while time.time() < end:
            out = port.read(256)
            if out:
                sys.stdout.write(out.decode(errors="replace"))
                sys.stdout.flush()


if __name__ == "__main__":
    main()
