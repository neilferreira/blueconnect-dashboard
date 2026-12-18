"""Scheduled jobs, started by EventBridge with {"job": "<name>"}.

    heartbeat      notify once when no reading has arrived for STALE_ALERT_HOURS
    daily_summary  the morning message: last reading time, pH and ORP

Each job is given `deliver(notification)`, which returns True once the
notification is out, and returns the notifications it tried to send.
"""

import logging
from datetime import datetime, timedelta, timezone

from . import alerts, config, notify
from .store import Store

log = logging.getLogger("blueconnect.jobs")
logging.getLogger().setLevel(logging.INFO)

TIME_FORMAT = alerts.TIME_FORMAT


def local_time_text(when: datetime, now: datetime, zone) -> str:
    """'06:30 today', '21:00 yesterday' or '21:00 on Fri 18 Dec', in the pool's own time."""
    when, now = when.astimezone(zone), now.astimezone(zone)
    clock = when.strftime("%H:%M")
    days = (now.date() - when.date()).days
    if days == 0:
        return clock + " today"
    if days == 1:
        return clock + " yesterday"
    return "%s on %s %d %s" % (clock, when.strftime("%a"), when.day, when.strftime("%b"))


def age_text(age: timedelta) -> str:
    minutes = age.total_seconds() / 60
    if minutes < 90:
        return "%d min" % round(minutes)
    if minutes < 48 * 60:
        return "%d h" % round(minutes / 60)
    return "%d days" % round(minutes / 1440)


def _real_device(store: Store) -> dict | None:
    for device in store.devices():
        if not device["simulated"] and device["last_measured_at"]:
            return device
    return None


def heartbeat(settings, store: Store, now: datetime, deliver) -> list[dict]:
    device = _real_device(store)
    if not device:
        return []
    last = alerts.parse_time(device["last_measured_at"])
    if now - last < timedelta(hours=settings.stale_alert_hours):
        return []
    state = store.get_state(device["device_id"], alerts.HEARTBEAT)
    if state and state["state"] == "stale":
        return []  # already announced; alerts.evaluate announces the recovery
    notification = {
        "title": "%s: no readings for %s" % (settings.pool_name, age_text(now - last)),
        "body": ("The last reading arrived at %s. Check that the poller is powered, online "
                 "and within Bluetooth range of the sensor." % local_time_text(last, now, settings.local_zone)),
        "priority": "high",
        "tags": "warning",
    }
    # Recorded as announced only once it is out; otherwise the next run tries again.
    if deliver(notification):
        store.set_state(device["device_id"], alerts.HEARTBEAT, "stale", device["last_measured_at"],
                        now.strftime(TIME_FORMAT))
    return [notification]


def daily_summary(settings, store: Store, now: datetime, deliver) -> list[dict]:
    notification = _summary(settings, store, now)
    deliver(notification)
    return [notification]


def _summary(settings, store: Store, now: datetime) -> dict:
    title = "%s: morning summary" % settings.pool_name
    device = _real_device(store)
    latest = store.latest_reading(device["device_id"]) if device else None
    if not latest:
        return {"title": title, "body": "No readings have been received yet.", "priority": "default",
                "tags": "droplet"}

    measured = alerts.parse_time(latest["measured_at"])
    age = now - measured
    stale = age >= timedelta(hours=settings.stale_alert_hours)
    values, problems = [], False
    for metric, spec in alerts.METRICS.items():
        band = settings.bands[metric]
        state = alerts.band_state(metric, latest[metric], band)
        text = "%s %s" % (spec["label"], alerts.format_value(metric, latest[metric]))
        if state != "ok":
            problems = True
            text += " (too %s, healthy %s)" % (state, alerts.band_text(metric, band))
        values.append(text)

    when = local_time_text(measured, now, settings.local_zone)
    if stale:
        lines = ["Last reading %s, %s ago. The sensor is not reporting." % (when, age_text(age)),
                 "At that time: %s." % ", ".join(values)]
    else:
        lines = ["Last reading %s." % when,
                 "%s.%s" % (", ".join(values), "" if problems else " Both in range.")]
    return {
        "title": title,
        "body": "\n".join(lines),
        "priority": "high" if (problems or stale) else "default",
        "tags": "warning" if (problems or stale) else "droplet",
    }


JOBS = {"heartbeat": heartbeat, "daily_summary": daily_summary}


def handler(event, context):
    name = (event or {}).get("job")
    if name not in JOBS:
        raise ValueError("unknown job: %r" % name)
    settings = config.load()
    outcomes = []

    def deliver(notification: dict) -> bool:
        outcomes.append(notify.send(settings, notification))
        return outcomes[-1]

    notifications = JOBS[name](settings, Store(settings.table_name), datetime.now(timezone.utc), deliver)
    log.info("job %s: %d notification(s), %d sent", name, len(notifications), sum(outcomes))
    return {"job": name, "notifications": len(notifications), "sent": sum(outcomes)}
