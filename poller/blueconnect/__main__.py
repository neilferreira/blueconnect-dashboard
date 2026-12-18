"""Command line: `python -m blueconnect scan | read | run`."""

import argparse
import json
import logging
import os
import re
import sys

try:
    from urllib.parse import urlsplit
except ImportError:  # pragma: no cover
    from urlparse import urlsplit

from . import __version__, gatt, poller, protocol, scan

_ADDRESS = re.compile(r"^[0-9A-F]{2}(:[0-9A-F]{2}){5}$")
_LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


def _sensor_address(value):
    """The address in upper case. Exits with a message when it is not a Bluetooth address."""
    address = (value or "").strip().upper()
    if not _ADDRESS.match(address):
        sys.stderr.write("%r is not a Bluetooth address. It looks like 00:A0:50:12:34:56; "
                         "find yours with `python3 -m blueconnect scan`.\n" % value)
        sys.exit(2)
    return address


def _env_flag(name):
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def cmd_scan(args):
    print("Scanning for %d seconds..." % args.seconds)
    devices = scan.scan(args.seconds)
    rows = sorted(devices.items(), key=lambda item: -(item[1]["rssi"] or -999))
    likely = [(a, d) for a, d in rows if scan.is_likely_blue_connect(d["name"])]

    def describe(address, device):
        signal = "  %4d dBm" % device["rssi"] if device["rssi"] is not None else ""
        return "  %s%s  %s" % (address, signal, device["name"] or "(no name)")

    if args.all:
        print("\nEvery device seen:")
        for address, device in rows:
            print(describe(address, device))

    if not likely:
        print("\nNo Blue Connect found. Move closer to the pool, close the phone app "
              "(the sensor accepts one connection at a time), then scan again. "
              "Use --all to list every device seen.")
        return 1

    print("\nLikely Blue Connect sensors:")
    for address, device in likely:
        print(describe(address, device))
    print("\nThe address on the left is the device ID: set BLUECONNECT_ADDRESS to it.")
    if any((device["name"] or "").upper().startswith("BC3") for _address, device in likely):
        print("Note: names starting BC3 are the 2026 Zodiac generation, which this poller cannot read yet.")
    return 0


def cmd_read(args):
    address = args.address or os.environ.get("BLUECONNECT_ADDRESS")
    if not address:
        sys.stderr.write("Give the sensor address, or set BLUECONNECT_ADDRESS (find it with `scan`).\n")
        return 2
    address = _sensor_address(address)
    verbose = sys.stderr.write if args.verbose else None
    try:
        frame, seconds = None, None
        error = None
        for attempt in range(1, args.attempts + 1):
            try:
                frame, seconds = gatt.measure(address, measure_timeout=args.timeout, verbose=verbose)
                break
            except gatt.GattError as exc:
                error = exc
                sys.stderr.write("attempt %d failed: %s\n" % (attempt, exc))
        if frame is None:
            sys.stderr.write("No reading: %s\n" % error)
            return 1
        reading = poller.build_reading(address, frame, seconds)
    except protocol.FrameError as exc:
        sys.stderr.write("%s\n" % exc)
        return 1

    if args.json:
        print(json.dumps(reading, indent=2, sort_keys=True))
        return 0
    print("Blue Connect %s at %s (answered in %.1f s)" % (address, reading["measured_at"], seconds))
    print("  Temperature : %.2f C" % reading["temperature_c"])
    print("  pH          : %.2f" % reading["ph"])
    print("  ORP         : %.1f mV" % reading["orp_mv"])
    if reading["conductivity_us_cm"] is None:
        print("  Conductivity: no reading")
    else:
        print("  Conductivity: %.1f uS/cm (salinity %.2f g/L)" % (
            reading["conductivity_us_cm"], reading["salinity_g_l"]))
    print("  Battery     : %d mV (%d%%)" % (reading["battery_mv"], reading["battery_percent"]))
    print("  Raw frame   : %s" % reading["raw_frame"])
    return 0


def cmd_run(args):
    simulate = args.simulate or _env_flag("BLUECONNECT_SIMULATE")
    address = args.address or os.environ.get("BLUECONNECT_ADDRESS")
    api = args.api_url or os.environ.get("API_URL")
    if not address and not simulate:
        sys.stderr.write("Set BLUECONNECT_ADDRESS (find it with `python -m blueconnect scan`).\n")
        return 2
    if not api:
        sys.stderr.write("Set API_URL, for example http://localhost:8000\n")
        return 2
    if not simulate:
        address = _sensor_address(address)
    api_urls = [url.strip() for url in api.split(",") if url.strip()]
    token = os.environ.get("API_TOKEN") or None
    for url in api_urls:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            sys.stderr.write("API_URL must be an http:// or https:// address, not %r\n" % url)
            return 2
        if parts.scheme == "http" and token and parts.hostname not in _LOCAL_HOSTS:
            logging.getLogger("blueconnect").warning(
                "%s is plain HTTP: the API token and the readings cross the network unencrypted", url)
    interval = args.interval_minutes or float(os.environ.get("POLL_INTERVAL_MINUTES", "30"))
    poller.run(
        address=address,
        api_urls=api_urls,
        token=token,
        interval=int(interval * 60),
        spool_dir=args.spool_dir or os.environ.get("SPOOL_DIR", "spool"),
        name=os.environ.get("BLUECONNECT_NAME") or None,
        simulate=simulate,
    )
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="blueconnect", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command")

    p_scan = commands.add_parser("scan", help="find Blue Connect sensors in Bluetooth range")
    p_scan.add_argument("--seconds", type=int, default=20, help="how long to scan (default 20)")
    p_scan.add_argument("--all", action="store_true", help="list every Bluetooth device seen")
    p_scan.set_defaults(func=cmd_scan)

    p_read = commands.add_parser("read", help="take one reading now and print it")
    p_read.add_argument("address", nargs="?", help="sensor address (default: $BLUECONNECT_ADDRESS)")
    p_read.add_argument("--json", action="store_true", help="print JSON")
    p_read.add_argument("--attempts", type=int, default=3)
    p_read.add_argument("--timeout", type=float, default=45.0, help="seconds to wait for the reading")
    p_read.add_argument("--verbose", action="store_true", help="show the gatttool conversation")
    p_read.set_defaults(func=cmd_read)

    p_run = commands.add_parser("run", help="poll on a schedule and deliver readings to the API")
    p_run.add_argument("--address", help="sensor address (default: $BLUECONNECT_ADDRESS)")
    p_run.add_argument("--api-url", help="API base URL, or several separated by commas (default: $API_URL)")
    p_run.add_argument("--interval-minutes", type=float, help="default: $POLL_INTERVAL_MINUTES or 30")
    p_run.add_argument("--spool-dir", help="default: $SPOOL_DIR or ./spool")
    p_run.add_argument("--simulate", action="store_true", help="invent readings instead of using Bluetooth")
    p_run.set_defaults(func=cmd_run)

    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 2
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        datefmt="%Y-%m-%d %H:%M:%S", stream=sys.stdout)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
