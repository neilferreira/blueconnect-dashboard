"""Run the cloud API and the dashboard on this computer, with no AWS account.

The Lambda code runs unchanged against an in-memory DynamoDB (moto), so
everything is lost when the server stops. Useful for trying changes:

    uv run --with boto3 --with "moto[dynamodb]" cloud/dev_server.py --demo

--demo fills it with two weeks of invented readings, which is the quickest way
to see the dashboard without a sensor.

then open http://127.0.0.1:8010. Settings come from the same environment
variables the Lambda functions use (see lambda/blueconnect_cloud/config.py).

There is no sign-in here. This server stands in for API Gateway, and tells the
API code that every reader is signed in, which is safe only because it answers
nobody but this computer.
"""

import argparse
import json
import math
import os
import random
import sys
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD = ROOT / "dashboard"
sys.path.insert(0, str(ROOT / "cloud" / "lambda"))

TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css", ".js": "text/javascript"}
STATIC = {"/": "index.html", "/static/dashboard.css": "dashboard.css", "/static/dashboard.js": "dashboard.js",
          "/static/auth.js": "auth.js", "/static/config.js": "config.js"}
# The same policy the deployed dashboard is served with, so a change that breaks it shows up here.
CONTENT_SECURITY_POLICY = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                           "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
CLIENT_ID = "local"


def make_handler(api, settings, store):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, status, content_type, body):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", CONTENT_SECURITY_POLICY)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _api(self, method):
            parts = urlsplit(self.path)
            length = int(self.headers.get("Content-Length") or 0)
            event = {
                "rawPath": parts.path,
                "queryStringParameters": dict(parse_qsl(parts.query)) or None,
                "headers": {key.lower(): value for key, value in self.headers.items()},
                "requestContext": {
                    "http": {"method": method, "path": parts.path, "sourceIp": self.client_address[0]},
                    # what API Gateway adds once it has checked a signed-in user's token
                    "authorizer": {"jwt": {"claims": {"token_use": "access", "client_id": CLIENT_ID}}},
                },
                "body": self.rfile.read(length).decode() if length else None,
                "isBase64Encoded": False,
            }
            try:
                status, body = api.route(event, settings, store, datetime.now(timezone.utc))
            except api.HttpError as error:
                status, body = error.status, {"detail": error.detail}
            self._send(status, "application/json", json.dumps(body).encode())

        def _local(self):
            """Refuse a request addressed to any other name, so no web page can reach this server."""
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
            if host in ("127.0.0.1", "localhost", "[::1]"):
                return True
            self._send(403, "text/plain", b"this server answers only to localhost\n")
            return False

        def do_GET(self):
            if not self._local():
                return
            path = urlsplit(self.path).path
            if path in STATIC:
                file = DASHBOARD / STATIC[path]
                self._send(200, TYPES[file.suffix], file.read_bytes())
            else:
                self._api("GET")

        def do_POST(self):
            if self._local():
                self._api("POST")

        def log_message(self, format, *args):
            sys.stderr.write("%s %s\n" % (self.address_string(), format % args))

    return Handler


def demo(api, settings, store, days):
    """Fill the in-memory table with invented readings, one every half hour, ending now.

    The shapes are the ones a real pool shows: water warmest in the late afternoon, pH creeping
    up until the next dose of acid, ORP moving against pH and sagging in the midday sun.
    """
    rng = random.Random(7)
    now = datetime.now(timezone.utc)
    last = now.replace(minute=now.minute // 30 * 30, second=14, microsecond=0)
    count = int(days * 48)
    ph = 7.34
    for index in range(count, -1, -1):
        at = last - timedelta(minutes=30 * index)
        local = at + timedelta(hours=settings.utc_offset_hours)
        hour = local.hour + local.minute / 60
        afternoon = math.cos((hour - 16.5) / 24 * 2 * math.pi)       # +1 at 16:30, -1 at 04:30
        sun = max(0.0, math.cos((hour - 12.5) / 24 * 2 * math.pi))   # 0 at night, 1 at midday
        spell = math.sin((count - index) / 48 / 6.5 * 2 * math.pi)   # a warm and a cool spell

        ph += 0.0021 + rng.uniform(-0.003, 0.003)
        if ph > 7.66:
            ph -= 0.3                                                  # acid dose
        orp = 742 - (ph - 7.4) * 150 - 24 * sun + rng.uniform(-3, 3)
        battery = 3604 + 26 * index / max(1, count) + rng.uniform(-1, 1)
        reading = {
            "device_id": "00:A0:50:00:00:01",
            "device_name": "Demo",
            "measured_at": at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "temperature_c": round(25.6 + 1.1 * afternoon + 0.9 * spell + rng.uniform(-0.04, 0.04), 2),
            "ph": round(ph, 2),
            "orp_mv": round(orp * 4) / 4,
            "battery_mv": int(battery),
            "battery_percent": max(0, min(100, round((battery - 3400) / 2.4))),
            "response_seconds": round(rng.uniform(10.2, 12.9), 1),
            "simulated": True,
        }
        store.add_reading(api.parse_reading(reading, now))
    print("invented %d readings covering the last %g days" % (count + 1, days))


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument("--demo", nargs="?", type=float, const=14, metavar="DAYS",
                        help="fill the table with invented readings (default: the last 14 days)")
    args = parser.parse_args()

    os.environ.setdefault("AWS_ACCESS_KEY_ID", "local")
    os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "local")
    os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
    os.environ.pop("AWS_PROFILE", None)
    os.environ.setdefault("TABLE_NAME", "blueconnect-local")
    os.environ.setdefault("API_TOKEN", "local")
    os.environ["COGNITO_CLIENT_ID"] = CLIENT_ID
    if args.demo:
        os.environ.setdefault("POOL_VOLUME_LITRES", "45000")  # so the demo shows the dosage guides

    import boto3
    from moto import mock_aws

    try:  # a standalone Python on macOS has no certificate bundle of its own
        import certifi
        os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    except ImportError:
        pass

    from blueconnect_cloud import api, config
    from blueconnect_cloud.store import Store

    with mock_aws():
        settings = config.load()
        resource = boto3.resource("dynamodb")
        resource.create_table(
            TableName=settings.table_name, BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"},
                                  {"AttributeName": "sk", "AttributeType": "S"}],
        )
        store = Store(settings.table_name, resource)
        if args.demo:
            demo(api, settings, store, args.demo)
        server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(api, settings, store))
        print("dashboard and API on http://127.0.0.1:%d (Ctrl-C to stop)" % args.port)
        print("to upload readings to it, a poller needs API_TOKEN=%s" % os.environ["API_TOKEN"])
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
