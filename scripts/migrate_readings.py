#!/usr/bin/env python3
"""Copy every reading from one Blue Connect API to another, oldest first.

    SOURCE_ACCESS_TOKEN=... TARGET_API_TOKEN=... python3 scripts/migrate_readings.py \\
        --from https://<old dashboard address> --to https://<new dashboard address>

Reading from a deployment takes a signed-in user's access token, in
SOURCE_ACCESS_TOKEN; the local dev server needs none. Storing takes the
target's API token, in TARGET_API_TOKEN.

Safe to run again: the target ignores readings it already holds. Old readings
do not trigger notifications. Standard library only.
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

AGENT = {"User-Agent": "blueconnect-migrate"}


def get(url):
    headers = dict(AGENT)
    if os.environ.get("SOURCE_ACCESS_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["SOURCE_ACCESS_TOKEN"]
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as response:
        return json.loads(response.read())


def post(url, reading, token):
    headers = dict(AGENT, **{"Content-Type": "application/json"})
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(url, data=json.dumps(reading).encode(), method="POST", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, {"detail": error.read()[:300].decode("utf-8", "replace")}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--from", dest="source", required=True, help="API to read from")
    parser.add_argument("--to", dest="target", required=True, help="API to write to")
    parser.add_argument("--hours", type=float, default=24 * 366, help="how far back to copy (default: a year)")
    args = parser.parse_args()
    token = os.environ.get("TARGET_API_TOKEN")
    source, target = args.source.rstrip("/"), args.target.rstrip("/")

    devices = [device["device_id"] for device in get(source + "/api/summary")["devices"]]
    if not devices:
        print("the source holds no readings")
        return 0

    failed = 0
    for device in devices:
        query = urllib.parse.urlencode({"hours": args.hours, "device": device})
        readings = get(source + "/api/readings?" + query)["readings"]
        stored = duplicate = 0
        for reading in readings:
            status, body = post(target + "/api/readings", reading, token)
            if status == 201:
                stored += 1
            elif status == 200:
                duplicate += 1
            else:
                failed += 1
                print("  %s refused with HTTP %d: %s" % (reading["measured_at"], status, body.get("detail")))
                if status in (401, 403):
                    print("stopping: the target will not accept this token or this network address")
                    return 1
        span = "%s to %s" % (readings[0]["measured_at"], readings[-1]["measured_at"]) if readings else "nothing"
        print("%s: %d read (%s), %d stored, %d already there" % (device, len(readings), span, stored, duplicate))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
