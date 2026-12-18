"""Decide when a reading calls for a notification.

Bands: a notification goes out when pH or ORP leaves its healthy band, when it
comes back, and as a reminder every ALERT_REPEAT_HOURS while it stays out.

Heartbeat: jobs.py notices when readings stop arriving; the first fresh
reading afterwards announces that they are back.

Values are compared as they are displayed (pH to one decimal, ORP to a whole
millivolt), so a reading shown as 7.8 is never reported as above 7.8.
"""

from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal

METRICS = {
    "ph": {"label": "pH", "unit": "", "decimals": 1},
    "orp_mv": {"label": "ORP", "unit": " mV", "decimals": 0},
}

# A reading delivered late (the poller had no connection) updates the state
# but is too old to be worth a push notification.
FRESH_FOR = timedelta(minutes=60)

TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
HEARTBEAT = "heartbeat"


def parse_time(text: str) -> datetime:
    return datetime.strptime(text, TIME_FORMAT).replace(tzinfo=timezone.utc)


def shown(value: float, decimals: int) -> Decimal:
    """Round the way the dashboard's JavaScript does (halves go up), so both always agree.

    Python's own round() and "%.0f" send 758.5 to 758; the dashboard shows 759.
    """
    return Decimal(value).quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)


def band_state(metric: str, value: float, band: dict) -> str:
    displayed = shown(value, METRICS[metric]["decimals"])
    if displayed < Decimal(str(band["min"])):
        return "low"
    if displayed > Decimal(str(band["max"])):
        return "high"
    return "ok"


def format_value(metric: str, value: float) -> str:
    spec = METRICS[metric]
    return "%s%s" % (shown(value, spec["decimals"]), spec["unit"])


def band_text(metric: str, band: dict) -> str:
    """'7.2 to 7.8' or '550 to 800 mV'."""
    decimals = METRICS[metric]["decimals"]
    return "%.*f to %s" % (decimals, band["min"], format_value(metric, band["max"]))


def _band_message(metric: str, state: str, reminder: bool, value: float, band: dict, pool: str) -> dict:
    label = METRICS[metric]["label"]
    body = "%s is %s (healthy range %s)." % (label, format_value(metric, value), band_text(metric, band))
    if state == "ok":
        return {"title": "%s: %s back in range" % (pool, label), "body": body,
                "priority": "default", "tags": "white_check_mark"}
    again = " still" if reminder else ""
    return {"title": "%s: %s%s %s" % (pool, label, again, "too low" if state == "low" else "too high"),
            "body": body, "priority": "high", "tags": "warning"}


def evaluate(store, settings, reading: dict, now: datetime, deliver) -> int:
    """Update the alert state for one newly stored reading and send what it calls for.

    `deliver(notification)` returns True once the notification is out. When it returns
    False the stored state is left as it was, so the next reading calls for the same
    notification and it is tried again. Returns how many were delivered.
    """
    if reading.get("simulated"):
        return 0
    device = reading["device_id"]
    fresh = now - parse_time(reading["measured_at"]) <= FRESH_FOR
    delivered = 0

    for metric in METRICS:
        band = settings.bands[metric]
        state = band_state(metric, reading[metric], band)
        current = store.get_state(device, metric)
        if current and current["reading_at"] >= reading["measured_at"]:
            continue  # an older reading arriving late

        previous = current["state"] if current else None
        last_notified = current["last_notified"] if current else None

        if state == "ok":
            # Only announce a recovery if the problem itself was announced.
            should_notify = fresh and previous in ("low", "high") and last_notified is not None
            next_notified = None
        else:
            if previous != state:
                should_notify = fresh  # a new problem, or low flipped to high
            elif last_notified is None:
                should_notify = fresh  # known but never announced (it arrived late)
            else:
                since = now - parse_time(last_notified)
                should_notify = fresh and since >= timedelta(hours=settings.alert_repeat_hours)
            if should_notify:
                next_notified = now.strftime(TIME_FORMAT)
            else:
                next_notified = last_notified if previous == state else None

        if should_notify:
            # "still" only when the problem has already been announced once.
            reminder = previous == state and last_notified is not None
            if not deliver(_band_message(metric, state, reminder, reading[metric], band, settings.pool_name)):
                continue  # not delivered: keep the old state so the next reading tries again
            delivered += 1
        store.set_state(device, metric, state, reading["measured_at"], next_notified)

    if fresh:
        heartbeat = store.get_state(device, HEARTBEAT)
        if heartbeat and heartbeat["state"] == "stale":
            back = {
                "title": "%s: readings are back" % settings.pool_name,
                "body": "The sensor is reporting again. pH %s, ORP %s." % (
                    format_value("ph", reading["ph"]), format_value("orp_mv", reading["orp_mv"])),
                "priority": "default", "tags": "white_check_mark",
            }
            if deliver(back):
                delivered += 1
                store.set_state(device, HEARTBEAT, "ok", reading["measured_at"], None)

    return delivered
