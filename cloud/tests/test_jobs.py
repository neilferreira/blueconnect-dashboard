from datetime import datetime, timedelta, timezone

from blueconnect_cloud import alerts, jobs

from test_api import DEVICE, NOW, call, reading


def out(notification):
    """A deliver() that always succeeds."""
    return True


def test_heartbeat_notifies_once_then_recovery(settings, store, sent):
    assert jobs.heartbeat(settings, store, NOW, out) == []  # nothing stored yet

    call(settings, store, "POST", "/api/readings", body=reading(0))
    assert jobs.heartbeat(settings, store, NOW + timedelta(hours=2, minutes=59), out) == []

    late = NOW + timedelta(hours=3, minutes=20)
    notifications = jobs.heartbeat(settings, store, late, out)
    assert [n["title"] for n in notifications] == ["Pool: no readings for 3 h"]
    assert notifications[0]["body"].startswith("The last reading arrived at 22:00 yesterday.")  # 12:00 UTC is 22:00 at +10
    assert notifications[0]["priority"] == "high"
    assert jobs.heartbeat(settings, store, late + timedelta(minutes=30), out) == []  # announced once
    assert jobs.heartbeat(settings, store, late + timedelta(hours=30), out) == []

    # A backlog delivered late does not count as recovery; a fresh reading does.
    from blueconnect_cloud import api
    from test_api import event
    back = NOW + timedelta(hours=5)
    api.route(event("POST", "/api/readings", body=reading(-90)), settings, store, back)
    assert sent == []
    api.route(event("POST", "/api/readings", body=reading(-300)), settings, store, back)
    assert [n["title"] for n in sent] == ["Pool: readings are back"]
    assert sent[0]["body"] == "The sensor is reporting again. pH 7.5, ORP 753 mV."
    assert store.get_state(DEVICE, alerts.HEARTBEAT)["state"] == "ok"

    # And the next silence is announced again.
    assert len(jobs.heartbeat(settings, store, back + timedelta(hours=4), out)) == 1


def test_heartbeat_ignores_simulated_devices(settings, store, sent):
    call(settings, store, "POST", "/api/readings", body=reading(0, device_id="simulated", simulated=True))
    assert jobs.heartbeat(settings, store, NOW + timedelta(days=2), out) == []


def test_daily_summary(settings, store, sent):
    assert jobs.daily_summary(settings, store, NOW, out)[0]["body"] == "No readings have been received yet."

    # 20:30 UTC on the 18th is 06:30 on the 19th at +10; the summary runs at 06:35.
    morning = datetime(2026, 12, 18, 20, 35, tzinfo=timezone.utc)
    measured = "2026-12-18T20:30:12Z"
    store.add_reading(dict(reading(), measured_at=measured, received_at=measured))
    [note] = jobs.daily_summary(settings, store, morning, out)
    assert note["title"] == "Pool: morning summary"
    assert note["body"] == "Last reading 06:30 today.\npH 7.5, ORP 753 mV. Both in range."
    assert note["priority"] == "default"

    measured = "2026-12-18T20:31:00Z"
    store.add_reading(dict(reading(), measured_at=measured, received_at=measured, ph=7.91, orp_mv=540.2))
    [note] = jobs.daily_summary(settings, store, morning, out)
    assert note["body"] == ("Last reading 06:31 today.\n"
                            "pH 7.9 (too high, healthy 7.2 to 7.8), ORP 540 mV (too low, healthy 550 to 800 mV).")
    assert note["priority"] == "high"

    [note] = jobs.daily_summary(settings, store, morning + timedelta(hours=9, minutes=25), out)
    assert note["body"].startswith("Last reading 06:31 today, 9 h ago. The sensor is not reporting.")
    [note] = jobs.daily_summary(settings, store, morning + timedelta(days=1), out)
    assert note["body"].startswith("Last reading 06:31 yesterday, 24 h ago.")
    [note] = jobs.daily_summary(settings, store, morning + timedelta(days=4), out)
    assert note["body"].startswith("Last reading 06:31 on Sat 19 Dec, 4 days ago.")


def test_handler_dispatch(settings, store, sent, monkeypatch):
    monkeypatch.setattr(jobs, "Store", lambda table_name: store)
    call(settings, store, "POST", "/api/readings", body=reading(0))
    result = jobs.handler({"job": "daily_summary"}, None)
    assert result == {"job": "daily_summary", "notifications": 1, "sent": 1}
    assert len(sent) == 1
    try:
        jobs.handler({"job": "nope"}, None)
    except ValueError:
        pass
    else:
        raise AssertionError("an unknown job must fail loudly")


def test_a_heartbeat_alert_that_was_not_delivered_is_sent_again(settings, store, sent):
    call(settings, store, "POST", "/api/readings", body=reading(0))
    late = NOW + timedelta(hours=3, minutes=20)
    attempts = jobs.heartbeat(settings, store, late, lambda notification: False)   # ntfy is down
    assert len(attempts) == 1 and store.get_state(DEVICE, alerts.HEARTBEAT) is None
    assert len(jobs.heartbeat(settings, store, late + timedelta(minutes=30), out)) == 1
    assert jobs.heartbeat(settings, store, late + timedelta(minutes=60), out) == []    # now it counts as announced


def test_handler_counts_what_was_delivered(settings, store, monkeypatch):
    from blueconnect_cloud import notify
    monkeypatch.setattr(jobs, "Store", lambda table_name: store)
    monkeypatch.setattr(notify, "send", lambda settings, notification: False)
    assert jobs.handler({"job": "daily_summary"}, None) == {"job": "daily_summary", "notifications": 1, "sent": 0}
