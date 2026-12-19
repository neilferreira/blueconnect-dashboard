"""The HTTP API, behind an API Gateway HTTP API.

    POST /api/readings   store one reading (needs the API token)
    GET  /api/readings   readings for the last ?hours=   (needs a signed-in user)
    GET  /api/summary    the latest reading against the healthy bands   (signed-in user)
    GET  /api/weather    outside air temperature for the last ?hours=   (signed-in user)

Two kinds of caller, two kinds of proof. The poller stores readings with the
API token. People read them after signing in with Amazon Cognito: API Gateway
checks their access token before this function runs, and the function refuses
any read that does not carry the result of that check.
"""

import base64
import hmac
import json
import logging
import math
import re
from datetime import datetime, timedelta, timezone

from . import alerts, config, dosing, notify, weather
from .store import Store

log = logging.getLogger("blueconnect.api")
logging.getLogger().setLevel(logging.INFO)

TIME_FORMAT = alerts.TIME_FORMAT
MAX_CLOCK_SKEW = timedelta(minutes=10)
MAX_HOURS = 24 * 366
EARLIEST_YEAR = 2020  # older than this means the poller's clock is wrong

# field: (type, minimum, maximum, required)
NUMBERS = {
    "temperature_c": (float, -10, 60, True),
    "ph": (float, 0, 14, True),
    "orp_mv": (float, -2000, 2000, True),
    "battery_mv": (int, 0, 10000, False),
    "battery_percent": (int, 0, 100, False),
    "conductivity_us_cm": (float, 0, None, False),
    "salinity_g_l": (float, 0, None, False),
    "response_seconds": (float, 0, None, False),
}


class HttpError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _finite(value) -> bool:
    try:
        return math.isfinite(value)
    except OverflowError:  # an integer too large to be a float
        return False


def parse_reading(payload, now: datetime) -> dict:
    """Check a submitted reading and return it in stored form. Raises HttpError(422)."""
    if not isinstance(payload, dict):
        raise HttpError(422, "the body must be a JSON object")
    reading = {}

    device = payload.get("device_id")
    if not isinstance(device, str) or not 1 <= len(device) <= 64:
        raise HttpError(422, "device_id must be 1 to 64 characters")
    reading["device_id"] = device

    try:
        measured = datetime.fromisoformat(str(payload.get("measured_at")).replace("Z", "+00:00"))
        if measured.tzinfo is None:
            raise HttpError(422, "measured_at must include a time zone")
        measured = measured.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise HttpError(422, "measured_at must be an ISO 8601 time") from None
    if measured - now > MAX_CLOCK_SKEW:
        raise HttpError(422, "measured_at is in the future; check the poller's clock")
    if measured.year < EARLIEST_YEAR:
        raise HttpError(422, "measured_at is before %d; check the poller's clock" % EARLIEST_YEAR)
    reading["measured_at"] = measured.strftime(TIME_FORMAT)
    reading["received_at"] = now.strftime(TIME_FORMAT)

    for field, (kind, minimum, maximum, required) in NUMBERS.items():
        value = payload.get(field)
        if value is None:
            if required:
                raise HttpError(422, field + " is required")
            reading[field] = None
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not _finite(value):
            raise HttpError(422, field + " must be a number")
        if kind is int and value != int(value):
            raise HttpError(422, field + " must be a whole number")
        if value < minimum or (maximum is not None and value > maximum):
            raise HttpError(422, field + " is out of range")
        reading[field] = kind(value)

    frame = payload.get("raw_frame")
    if frame is not None and (not isinstance(frame, str) or not re.fullmatch(r"[0-9a-fA-F]{0,64}", frame)):
        raise HttpError(422, "raw_frame must be up to 64 hex characters")
    reading["raw_frame"] = frame

    name = payload.get("device_name")
    if name is not None and (not isinstance(name, str) or len(name) > 64):
        raise HttpError(422, "device_name must be up to 64 characters")
    reading["device_name"] = name

    reading["simulated"] = payload.get("simulated") is True
    return reading


def _hours(query: dict) -> float:
    try:
        hours = float(query.get("hours", 24))
    except ValueError:
        raise HttpError(422, "hours must be a number") from None
    if not 0 < hours <= MAX_HOURS:
        raise HttpError(422, "hours must be between 0 and %d" % MAX_HOURS)
    return hours


def _default_device(store: Store) -> str | None:
    devices = store.devices()
    return devices[0]["device_id"] if devices else None


def _check_token(settings, headers: dict) -> None:
    if not settings.api_token:
        raise HttpError(503, "the API has no token configured, so it accepts no readings")
    supplied = (headers.get("authorization") or "").removeprefix("Bearer ").strip()
    if not hmac.compare_digest(supplied.encode(), settings.api_token.encode()):
        raise HttpError(401, "missing or wrong API token")


def _require_reader(event: dict, settings) -> None:
    """Refuse a read unless API Gateway has verified a signed-in user's access token.

    The gateway checks the token's signature, issuer, expiry and client, then passes on what
    the token says. Nothing a caller sends can fill that part of the event in, so a request
    that reaches the function some other way, or a route set up without the check, gets nothing.
    """
    if not settings.cognito_client_id:
        raise HttpError(503, "sign-in is not configured, so nothing can be read")
    context = event.get("requestContext") or {}
    claims = ((context.get("authorizer") or {}).get("jwt") or {}).get("claims") or {}
    if claims.get("token_use") != "access" or claims.get("client_id") != settings.cognito_client_id:
        raise HttpError(401, "sign in to see the pool data")


def add_reading(event: dict, settings, store: Store, now: datetime) -> tuple[int, dict]:
    body = event.get("body") or ""
    if event.get("isBase64Encoded"):
        body = base64.b64decode(body).decode("utf-8", "replace")
    try:
        payload = json.loads(body)
    except (ValueError, RecursionError):
        raise HttpError(422, "the body must be JSON") from None
    reading = parse_reading(payload, now)
    stored = store.add_reading(reading)
    if stored:
        alerts.evaluate(store, settings, reading, now, lambda notification: notify.send(settings, notification))
    return (201 if stored else 200), {"stored": stored, "duplicate": not stored}


def summary(settings, store: Store, now: datetime, device: str | None) -> dict:
    devices = store.devices()
    device = device or (devices[0]["device_id"] if devices else None)
    latest = store.latest_reading(device) if device else None
    status = {}
    age_minutes = None
    if latest:
        age_minutes = round((now - alerts.parse_time(latest["measured_at"])).total_seconds() / 60, 1)
        for metric, band in settings.bands.items():
            status[metric] = alerts.band_state(metric, latest[metric], band)
        if latest["battery_percent"] is not None:
            status["battery"] = "low" if latest["battery_percent"] < settings.battery_low_percent else "ok"
    return {
        "pool_name": settings.pool_name,
        "server_time": now.strftime(TIME_FORMAT),
        "device_id": device,
        "devices": devices,
        "latest": latest,
        "age_minutes": age_minutes,
        "stale": age_minutes is not None and age_minutes > settings.stale_after_minutes,
        "stale_after_minutes": settings.stale_after_minutes,
        "bands": settings.bands,
        "status": status,
        "alerts_configured": bool(settings.ntfy_url),
        "dosing": dosing.guide(settings, latest),
        "weather_location": settings.location_name if settings.latitude is not None else None,
    }


def route(event: dict, settings, store: Store, now: datetime) -> tuple[int, dict]:
    http = (event.get("requestContext") or {}).get("http") or {}
    method = (http.get("method") or "GET").upper()
    path = (event.get("rawPath") or http.get("path") or "/").rstrip("/") or "/"
    query = event.get("queryStringParameters") or {}
    headers = {key.lower(): value for key, value in (event.get("headers") or {}).items()}

    if (method, path) == ("POST", "/api/readings"):
        _check_token(settings, headers)
        return add_reading(event, settings, store, now)

    if method != "GET" or path not in ("/api/readings", "/api/summary", "/api/weather"):
        raise HttpError(404, "not found")
    _require_reader(event, settings)

    if path == "/api/readings":
        hours = _hours(query)
        device = query.get("device") or _default_device(store)
        if not device:
            return 200, {"device_id": None, "hours": hours, "readings": []}
        since = (now - timedelta(hours=hours)).strftime(TIME_FORMAT)
        return 200, {"device_id": device, "hours": hours, "readings": store.readings_since(device, since)}

    if path == "/api/summary":
        return 200, summary(settings, store, now, query.get("device"))

    hours = _hours(query)
    if settings.latitude is None or settings.longitude is None:
        return 200, {"location": None, "source": None, "points": []}
    try:
        points = weather.hourly(settings.latitude, settings.longitude, hours, now)
    except Exception as error:  # the dashboard works without it
        log.error("weather lookup failed: %s", error)
        raise HttpError(502, "the weather service did not answer") from None
    return 200, {"location": settings.location_name, "source": "Open-Meteo", "points": points}


_ready = None


def _context():
    global _ready
    if _ready is None:
        settings = config.load()
        _ready = (settings, Store(settings.table_name))
    return _ready


def handler(event, context):
    settings, store = _context()
    try:
        status, body = route(event, settings, store, datetime.now(timezone.utc))
    except HttpError as error:
        status, body = error.status, {"detail": error.detail}
    except Exception:
        log.exception("unhandled error")
        status, body = 500, {"detail": "internal error"}
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json", "cache-control": "no-store"},
        "body": json.dumps(body),
    }
