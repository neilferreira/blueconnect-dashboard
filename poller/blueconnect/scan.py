"""Find Blue Connect sensors in Bluetooth range by scanning with `bluetoothctl`."""

import os
import pty
import re
import select
import signal
import time

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_DEVICE = re.compile(r"\[(?:NEW|CHG)\] Device ([0-9A-F:]{17}) ([^\n]+)")

# Blueriiot-generation sensors advertise a name starting "B20".
# The 2026 Zodiac generation ("BC3-...") uses a different protocol.
_LIKELY = re.compile(r"^(B20|BC3)|blue ?connect|blueriiot", re.I)
_ADDRESS_AS_NAME = re.compile(r"^[0-9A-F]{2}([-:][0-9A-F]{2}){5}$", re.I)
_UNPRINTABLE = re.compile(r"[^\x20-\x7e]")


def scan(seconds=20.0):
    """Scan for `seconds` and return {address: {"name": str or None, "rssi": int or None}}."""
    pid, fd = pty.fork()
    if pid == 0:
        try:
            os.execvp("bluetoothctl", ["bluetoothctl"])
        finally:
            os._exit(127)

    output = ""

    def pump(duration):
        nonlocal output
        deadline = time.time() + duration
        while time.time() < deadline:
            ready, _, _ = select.select([fd], [], [], 0.25)
            if not ready:
                continue
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                return
            if not chunk:
                return
            output += _ANSI.sub("", chunk.decode(errors="replace")).replace("\r", "\n")

    try:
        pump(1.0)
        os.write(fd, b"scan on\n")
        pump(seconds)
        os.write(fd, b"scan off\n")
        pump(0.5)
        os.write(fd, b"quit\n")
        pump(0.5)
    finally:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        try:
            os.waitpid(pid, 0)
        except OSError:
            pass

    devices = {}
    for address, rest in _DEVICE.findall(output):
        device = devices.setdefault(address, {"name": None, "rssi": None})
        # A name is whatever the other device chose to broadcast, and it ends up on a terminal.
        rest = _UNPRINTABLE.sub("?", rest.strip())[:64]
        if rest.startswith("RSSI:"):
            try:
                device["rssi"] = int(rest.split(":", 1)[1])
            except ValueError:
                pass
        elif rest.startswith(("Name:", "Alias:")):
            device["name"] = rest.split(":", 1)[1].strip()
        elif ":" not in rest.split(" ", 1)[0] and not _ADDRESS_AS_NAME.match(rest) and device["name"] is None:
            device["name"] = rest
    return devices


def is_likely_blue_connect(name):
    return bool(name and _LIKELY.search(name))
