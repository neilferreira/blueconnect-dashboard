"""Take a reading on a schedule and deliver each one to the API.

Readings are written to a spool directory first and removed only once the API
has accepted them, so an unreachable API costs nothing but a delay.
"""

import json
import logging
import os
import random
import signal
import time
import urllib.error
import urllib.request

from . import __version__, gatt, protocol

log = logging.getLogger("blueconnect")

# When a reading fails, try again every few minutes until the next scheduled one. A floating
# sensor drifts in and out of range, so a later try often works where the first did not.
RETRY_AFTER_FAILED_SLOT = 300  # seconds
MAX_SLOT_RETRIES = 4
SUPERVISION_TIMEOUT_MS = 10000  # what the sensor asks for; the kernel default is 420
FLUSH_INTERVAL = 60  # seconds between delivery attempts while readings are waiting

SENT, KEEP, REJECTED = "sent", "keep", "rejected"


def utc_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def build_reading(device_id, frame, response_seconds, name=None, simulated=False):
    reading = protocol.decode_frame(frame)
    reading["device_id"] = device_id
    reading["measured_at"] = utc_now()
    reading["response_seconds"] = round(response_seconds, 1)
    if name:
        reading["device_name"] = name
    if simulated:
        reading["simulated"] = True
    return reading


class Simulator(object):
    """Invents plausible frames so the rest of the pipeline can be tried without a sensor."""

    DEVICE_ID = "simulated"

    def __init__(self):
        self.temperature = 28.0
        self.ph = 7.5
        self.orp = 700.0
        self.battery = 3620

    def frame(self):
        self.temperature = min(34.0, max(18.0, self.temperature + random.uniform(-0.3, 0.3)))
        self.ph = min(8.2, max(6.8, self.ph + random.uniform(-0.05, 0.05)))
        self.orp = min(850.0, max(500.0, self.orp + random.uniform(-12, 12)))
        values = (
            int(round(self.temperature * 100)),
            int(round(protocol.PH_NEUTRAL_RAW - (self.ph - 7.0) * protocol.PH_COUNTS_PER_UNIT)),
            int(round(self.orp * protocol.ORP_COUNTS_PER_MV)),
            0,
            self.battery,
        )
        frame = bytearray([0x33])
        for value in values:
            frame += bytearray([value & 0xFF, (value >> 8) & 0xFF])
        frame.append(0x00)
        return bytes(frame)


class Spool(object):
    """Readings waiting to be delivered, one JSON file each."""

    def __init__(self, directory):
        self.directory = directory
        self.rejected = os.path.join(directory, "rejected")
        os.makedirs(self.rejected, exist_ok=True)

    def add(self, reading):
        name = "%d.json" % int(time.time() * 1000)
        path = os.path.join(self.directory, name)
        temporary = path + ".tmp"
        with open(temporary, "w") as handle:
            json.dump(reading, handle)
        os.rename(temporary, path)
        with open(os.path.join(self.directory, "history.jsonl"), "a") as handle:
            handle.write(json.dumps(reading, sort_keys=True) + "\n")
        return path

    def pending(self):
        names = sorted(n for n in os.listdir(self.directory) if n.endswith(".json"))
        return [os.path.join(self.directory, n) for n in names]

    def done(self, path):
        os.remove(path)

    def reject(self, path):
        os.rename(path, os.path.join(self.rejected, os.path.basename(path)))


def post_reading(api_url, reading, token=None, timeout=10.0):
    """POST one reading. Returns SENT, KEEP (try again later) or REJECTED."""
    url = api_url.rstrip("/") + "/api/readings"
    request = urllib.request.Request(
        url,
        data=json.dumps(reading).encode(),
        method="POST",
        headers={"Content-Type": "application/json", "User-Agent": "blueconnect-poller/" + __version__},
    )
    if token:
        request.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            response.read()
            return SENT
    except urllib.error.HTTPError as error:
        if error.code == 409:
            return SENT
        if error.code in (400, 422):
            log.error("%s rejected the reading (HTTP %d): %s", url, error.code, error.read()[:300])
            return REJECTED
        if error.code in (401, 403):
            log.error("%s refused the API token (HTTP %d)", url, error.code)
        else:
            log.warning("%s answered HTTP %d", url, error.code)
        return KEEP
    except (urllib.error.URLError, OSError) as error:
        log.warning("%s unreachable: %s", url, getattr(error, "reason", error))
        return KEEP


def flush(spool, api_urls, token=None):
    """Deliver waiting readings, oldest first. Returns how many were delivered."""
    delivered = 0
    for path in spool.pending():
        try:
            with open(path) as handle:
                reading = json.load(handle)
        except ValueError:
            log.error("unreadable spool file %s, setting it aside", path)
            spool.reject(path)
            continue
        outcome = KEEP
        for api_url in api_urls:
            outcome = post_reading(api_url, reading, token)
            if outcome != KEEP:
                break
        if outcome == SENT:
            spool.done(path)
            delivered += 1
        elif outcome == REJECTED:
            spool.reject(path)
        else:
            break
    if delivered:
        log.info("delivered %d reading(s); %d still waiting", delivered, len(spool.pending()))
    return delivered


def next_slot(now, interval):
    """The next wall-clock multiple of `interval`, at least a third of an interval away."""
    slot = (int(now // interval) + 1) * interval
    if slot - now < interval / 3.0:
        slot += interval
    return slot


def measure_with_retries(address, handles, attempts, timeout):
    """Returns (frame, seconds); raises gatt.GattError after the last attempt."""
    error = None
    for attempt in range(1, attempts + 1):
        try:
            return gatt.measure(address, handles, measure_timeout=timeout)
        except gatt.GattError as exc:
            error = exc
            log.warning("measurement attempt %d of %d failed: %s", attempt, attempts, exc)
            if attempt < attempts:
                time.sleep(8 * attempt + random.uniform(0, 4))
    raise error


class _Stop(object):
    def __init__(self):
        self.requested = False
        signal.signal(signal.SIGTERM, self._handle)
        signal.signal(signal.SIGINT, self._handle)

    def _handle(self, _signum, _frame):
        self.requested = True


def run(address, api_urls, token=None, interval=1800, spool_dir="spool", name=None,
        attempts=3, timeout=45.0, simulate=False):
    """Poll forever: one reading immediately, then one on every interval boundary."""
    stop = _Stop()
    spool = Spool(spool_dir)
    simulator = Simulator() if simulate else None
    device_id = Simulator.DEVICE_ID if simulate else address
    handles = None
    slot_retries = 0
    next_due = time.time()

    log.info("polling %s every %d s, delivering to %s, spool %s",
             "a simulated sensor" if simulate else address, interval, ", ".join(api_urls), spool_dir)
    if spool.pending():
        log.info("%d reading(s) left over from a previous run", len(spool.pending()))

    if not simulate:
        if gatt.set_supervision_timeout(SUPERVISION_TIMEOUT_MS):
            log.info("Bluetooth link supervision timeout set to %d ms", SUPERVISION_TIMEOUT_MS)
        else:
            log.warning("could not raise the Bluetooth link supervision timeout (needs root and "
                        "debugfs); expect dropped connections if the sensor is far away")
        try:
            handles = gatt.discover_handles(address)
            log.info("sensor handles: command 0x%04x, notify 0x%04x", handles.command, handles.notify)
        except gatt.GattError as error:
            handles = gatt.DEFAULT_HANDLES
            log.warning("could not look up the sensor's handles (%s); using the usual ones", error)

    while not stop.requested:
        if time.time() >= next_due:
            try:
                if simulator:
                    frame, seconds = simulator.frame(), 0.0
                else:
                    frame, seconds = measure_with_retries(address, handles, attempts, timeout)
                reading = build_reading(device_id, frame, seconds, name, simulate)
                spool.add(reading)
                log.info("reading: %.2f C, pH %.2f, ORP %.1f mV, battery %d mV (answered in %.1f s)",
                         reading["temperature_c"], reading["ph"], reading["orp_mv"],
                         reading["battery_mv"], seconds)
                slot_retries = 0
                next_due = next_slot(time.time(), interval)
            except (gatt.GattError, protocol.FrameError) as error:
                upcoming = next_slot(time.time(), interval)
                if slot_retries < MAX_SLOT_RETRIES:
                    slot_retries += 1
                    next_due = min(time.time() + RETRY_AFTER_FAILED_SLOT, upcoming)
                    log.error("no reading (%s); trying again at %s", error,
                              time.strftime("%H:%M:%S", time.localtime(next_due)))
                else:
                    slot_retries = 0
                    next_due = upcoming
                    log.error("no reading (%s); giving up until %s", error,
                              time.strftime("%H:%M:%S", time.localtime(next_due)))

        waiting = bool(spool.pending())
        if waiting:
            flush(spool, api_urls, token)
            waiting = bool(spool.pending())

        wake = next_due
        if waiting:
            wake = min(wake, time.time() + FLUSH_INTERVAL)
        while not stop.requested and time.time() < wake:
            time.sleep(min(1.0, max(0.05, wake - time.time())))

    log.info("stopping; %d reading(s) left in the spool", len(spool.pending()))
