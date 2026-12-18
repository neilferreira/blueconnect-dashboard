"""Talk to the sensor through BlueZ's `gatttool`, driven on a pseudo-terminal.

Taking a measurement:
  1. connect
  2. enable notifications on characteristic f3300003
  3. write 0x01 to characteristic f3300002, which starts a measurement
  4. ten to fifteen seconds later the reading arrives as a notification on f3300003

Only the standard library is used, and the code runs on Python 3.7+.
"""

import collections
import os
import pty
import re
import select
import signal
import time

UUID_COMMAND = "f3300002-f0a2-9b06-0c59-1bc4763b5c00"
UUID_NOTIFY = "f3300003-f0a2-9b06-0c59-1bc4763b5c00"

START_MEASUREMENT = "01"
ENABLE_NOTIFICATIONS = "0100"

Handles = collections.namedtuple("Handles", ["command", "notify", "notify_config"])

# Seen on the units this was developed against; used when discovery fails.
DEFAULT_HANDLES = Handles(command=0x0012, notify=0x0014, notify_config=0x0015)

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_FAILURE = re.compile(
    r"Disconnected|connect error|Connection refused|Host is down|"
    r"Invalid file descriptor|Device or resource busy|Error: [^\n]*"
)
_CHARACTERISTIC = re.compile(
    r"char value handle[:=]\s*0x([0-9a-f]{4}),\s*uuid[:=]\s*([0-9a-f-]{36})", re.I
)


class GattError(Exception):
    """The conversation with the sensor failed."""


class Session(object):
    """One `gatttool -I` process."""

    def __init__(self, address, verbose=None):
        self.address = address
        self.verbose = verbose
        self.buf = ""
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            try:
                os.execvp("gatttool", ["gatttool", "-b", address, "-I"])
            finally:
                os._exit(127)

    def send(self, command):
        if self.verbose:
            self.verbose("> %s\n" % command)
        os.write(self.fd, (command + "\n").encode())

    def _read(self, timeout):
        ready, _, _ = select.select([self.fd], [], [], timeout)
        if not ready:
            return False
        try:
            chunk = os.read(self.fd, 4096)
        except OSError:
            raise GattError("gatttool exited (is BlueZ installed?)")
        if not chunk:
            raise GattError("gatttool exited (is BlueZ installed?)")
        text = _ANSI.sub("", chunk.decode(errors="replace")).replace("\r", "\n")
        if self.verbose:
            self.verbose(text)
        self.buf += text
        return True

    def mark(self):
        return len(self.buf)

    def wait_for(self, pattern, timeout, start):
        """Wait until `pattern` shows up at or after position `start`."""
        regex = re.compile(pattern)
        deadline = time.time() + timeout
        while True:
            match = regex.search(self.buf, start)
            if match:
                return match
            failure = _FAILURE.search(self.buf, start)
            if failure:
                raise GattError(failure.group(0).strip())
            remaining = deadline - time.time()
            if remaining <= 0:
                raise GattError("timed out waiting for %r" % pattern)
            self._read(min(remaining, 1.0))

    def collect(self, start, quiet=1.5, timeout=12.0):
        """Return the output from `start` once nothing new arrived for `quiet` seconds."""
        deadline = time.time() + timeout
        last = time.time()
        while time.time() < deadline and time.time() - last < quiet:
            if self._read(0.25):
                last = time.time()
        return self.buf[start:]

    def close(self):
        for command in ("disconnect", "exit"):
            try:
                self.send(command)
                time.sleep(0.3)
            except OSError:
                break
        try:
            os.close(self.fd)
        except OSError:
            pass
        for _ in range(10):
            try:
                pid, _status = os.waitpid(self.pid, os.WNOHANG)
            except OSError:
                return
            if pid:
                return
            time.sleep(0.1)
        try:
            os.kill(self.pid, signal.SIGKILL)
            os.waitpid(self.pid, 0)
        except OSError:
            pass


def discover_handles(address, connect_timeout=25.0, verbose=None):
    """Connect just to look up the command and notify handles by UUID.

    Kept apart from measure(): on a weak link the extra traffic costs readings,
    so the poller does this once at start-up and reuses the answer.
    """
    session = Session(address, verbose)
    try:
        time.sleep(0.5)
        start = session.mark()
        session.send("connect")
        session.wait_for(r"Connection successful", connect_timeout, start)
        start = session.mark()
        session.send("characteristics")
        # The first answer can take several seconds; the rest follow quickly.
        session.wait_for(_CHARACTERISTIC.pattern, 25.0, start)
        output = session.collect(start)
    finally:
        session.close()
    found = {uuid.lower(): int(handle, 16) for handle, uuid in _CHARACTERISTIC.findall(output)}
    if UUID_COMMAND not in found or UUID_NOTIFY not in found:
        raise GattError("this device does not expose the Blue Connect measurement characteristics")
    notify = found[UUID_NOTIFY]
    # The client configuration descriptor follows the characteristic value.
    return Handles(command=found[UUID_COMMAND], notify=notify, notify_config=notify + 1)


def set_supervision_timeout(milliseconds, adapter="hci0"):
    """Raise the link supervision timeout BlueZ uses for new connections.

    The kernel default is 420 ms, so a sensor at the edge of range drops the
    connection on the briefest fade. The sensor itself asks for 10 s. Needs
    root and debugfs; returns True when the value was applied.
    """
    path = "/sys/kernel/debug/bluetooth/%s/supervision_timeout" % adapter
    try:
        with open(path, "w") as handle:
            handle.write("%d" % (milliseconds // 10))
        return True
    except (IOError, OSError):
        return False


def measure(address, handles=None, connect_timeout=25.0, measure_timeout=45.0, verbose=None):
    """Trigger one measurement. Returns (frame bytes, seconds the sensor took to answer)."""
    handles = handles or DEFAULT_HANDLES
    session = Session(address, verbose)
    try:
        time.sleep(0.5)
        start = session.mark()
        session.send("connect")
        session.wait_for(r"Connection successful", connect_timeout, start)

        start = session.mark()
        session.send("char-write-req 0x%04x %s" % (handles.notify_config, ENABLE_NOTIFICATIONS))
        session.wait_for(r"written successfully", 10.0, start)

        start = session.mark()
        session.send("char-write-req 0x%04x %s" % (handles.command, START_MEASUREMENT))
        asked = time.time()
        session.wait_for(r"written successfully", 10.0, start)
        match = session.wait_for(
            r"Notification handle = 0x%04x value: ((?:[0-9a-f]{2} ?)+)" % handles.notify,
            measure_timeout,
            start,
        )
        elapsed = time.time() - asked
        return bytes(bytearray.fromhex(match.group(1).replace(" ", ""))), elapsed
    finally:
        session.close()
