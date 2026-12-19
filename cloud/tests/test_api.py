import json
from datetime import datetime, timedelta, timezone

from blueconnect_cloud import api, config, weather

NOW = datetime(2026, 12, 18, 12, 0, 0, tzinfo=timezone.utc)
DEVICE = "AA:BB:CC:DD:EE:FF"
SIGNED_IN = {"token_use": "access", "client_id": "dashboard-client", "sub": "6f1c0b8e-1111-4222-8333-444455556666"}


def event(method, path, token="secret-token", body=None, query=None, claims=SIGNED_IN):
    """An event as API Gateway builds it. claims is what its check of a user's token passes on."""
    headers = {"content-type": "application/json"}
    if token:
        headers["authorization"] = "Bearer " + token
    context = {"http": {"method": method, "path": path, "sourceIp": "203.0.113.7"}}
    if claims is not None:
        context["authorizer"] = {"jwt": {"claims": claims, "scopes": None}}
    return {
        "rawPath": path,
        "queryStringParameters": query,
        "headers": headers,
        "requestContext": context,
        "body": json.dumps(body) if body is not None else None,
        "isBase64Encoded": False,
    }


def reading(minutes_ago=0, **changes):
    values = {
        "device_id": DEVICE,
        "measured_at": (NOW - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "temperature_c": 30.95, "ph": 7.52, "orp_mv": 752.8,
        "battery_mv": 3599, "battery_percent": 83, "conductivity_us_cm": 31.2, "salinity_g_l": 0.0,
        "raw_frame": "33580c8d07cd0b3782110e22", "response_seconds": 11.7,
    }
    values.update(changes)
    return values


def call(settings, store, *args, **kwargs):
    try:
        return api.route(event(*args, **kwargs), settings, store, NOW)
    except api.HttpError as error:
        return error.status, {"detail": error.detail}


def test_reading_needs_a_signed_in_user(settings, store, sent, monkeypatch):
    monkeypatch.setattr(weather, "hourly", lambda *args: [])   # no network in tests
    call(settings, store, "POST", "/api/readings", body=reading())
    for path in ("/api/summary", "/api/readings", "/api/weather"):
        assert call(settings, store, "GET", path)[0] == 200
        assert call(settings, store, "GET", path, claims=None)[0] == 401            # the gateway checked nothing
        assert call(settings, store, "GET", path, claims={})[0] == 401
    for claims in ({**SIGNED_IN, "token_use": "id"},                                 # the wrong kind of token
                   {**SIGNED_IN, "client_id": "some-other-app"},                     # issued to another app
                   {"token_use": "access"}):
        assert call(settings, store, "GET", "/api/summary", claims=claims)[0] == 401


def test_the_poller_token_cannot_read_and_a_user_cannot_write(settings, store, sent):
    """Each kind of caller has exactly one job."""
    assert call(settings, store, "GET", "/api/readings", token="secret-token", claims=None)[0] == 401
    assert call(settings, store, "POST", "/api/readings", token=None, body=reading())[0] == 401
    assert store.devices() == []


def test_a_caller_cannot_write_its_own_claims(settings, store, sent):
    """Only what API Gateway puts in the request context counts, never a header or the body."""
    forged = event("GET", "/api/summary", claims=None, body={"requestContext": {"authorizer": {"jwt": {"claims": SIGNED_IN}}}})
    forged["headers"].update({"x-amzn-oidc-data": json.dumps(SIGNED_IN), "x-token-use": "access",
                              "x-client-id": "dashboard-client"})
    try:
        api.route(forged, settings, store, NOW)
    except api.HttpError as error:
        assert error.status == 401
    else:
        raise AssertionError("claims sent by the caller must not open the API")


def test_without_sign_in_configured_nothing_can_be_read(settings, store, sent, monkeypatch):
    monkeypatch.delenv("COGNITO_CLIENT_ID")
    assert call(config.load(), store, "GET", "/api/summary")[0] == 503
    unset = {**SIGNED_IN, "client_id": None}   # must not match an unset setting
    assert call(config.load(), store, "GET", "/api/summary", claims=unset)[0] == 503
    assert call(config.load(), store, "POST", "/api/readings", body=reading())[0] == 201   # the poller still can store


def test_only_the_known_routes_exist(settings, store, sent):
    for method, path in (("GET", "/healthz"), ("GET", "/"), ("GET", "/api"), ("DELETE", "/api/readings"),
                         ("PUT", "/api/readings"), ("POST", "/api/summary"), ("GET", "/api/readings/1")):
        assert call(settings, store, method, path)[0] == 404, (method, path)


def test_notification_headers_are_made_safe():
    from blueconnect_cloud import notify
    assert notify._header("Pool: pH too high") == "Pool: pH too high"
    assert notify._header("Pool\r\nX-Injected: 1") == "Pool??X-Injected: 1"
    assert notify._header("Piscine d\u2019\u00e9t\u00e9") == "Piscine d??t?"


def test_without_a_token_configured_no_reading_is_accepted(settings, store, sent, monkeypatch):
    monkeypatch.delenv("API_TOKEN")
    assert call(config.load(), store, "POST", "/api/readings", token=None, body=reading())[0] == 503
    assert call(config.load(), store, "POST", "/api/readings", token="", body=reading())[0] == 503
    assert store.devices() == []


def test_an_alert_that_was_not_delivered_is_sent_again(settings, store, monkeypatch):
    from blueconnect_cloud import notify
    outcomes = iter([False, True, False, True])
    attempts = []

    def flaky(settings, notification):
        attempts.append(notification["title"])
        return next(outcomes)
    monkeypatch.setattr(notify, "send", flaky)

    def post(minutes_ago, **values):
        api.route(event("POST", "/api/readings", body=reading(minutes_ago, **values)), settings, store,
                  NOW - timedelta(minutes=minutes_ago))

    post(90, ph=8.2)                                       # ntfy is down
    assert store.get_state(DEVICE, "ph") is None           # so it is not recorded as announced
    post(60, ph=8.2)                                       # the next reading tries again and gets through
    assert store.get_state(DEVICE, "ph")["last_notified"] == "2026-12-18T11:00:00Z"
    post(30, ph=7.5)                                       # the recovery message fails...
    assert store.get_state(DEVICE, "ph")["state"] == "high"
    post(0, ph=7.5)                                        # ...and is sent with the next reading
    assert store.get_state(DEVICE, "ph")["state"] == "ok"
    assert attempts == ["Pool: pH too high", "Pool: pH too high", "Pool: pH back in range", "Pool: pH back in range"]


def test_posting_needs_the_token(settings, store, sent):
    assert call(settings, store, "POST", "/api/readings", token=None, body=reading())[0] == 401
    assert call(settings, store, "POST", "/api/readings", token="wrong", body=reading())[0] == 401
    assert call(settings, store, "POST", "/api/readings", claims=None, body=reading())[0] == 201  # no sign-in needed


def test_store_then_read_back(settings, store, sent):
    for minutes in (90, 60, 30, 0):
        status, body = call(settings, store, "POST", "/api/readings", body=reading(minutes))
        assert (status, body) == (201, {"stored": True, "duplicate": False})
    assert call(settings, store, "POST", "/api/readings", body=reading(30)) == (200, {"stored": False, "duplicate": True})

    status, body = call(settings, store, "GET", "/api/readings", query={"hours": "1.2"})
    assert status == 200 and body["device_id"] == DEVICE
    assert [r["measured_at"] for r in body["readings"]] == [
        "2026-12-18T11:00:00Z", "2026-12-18T11:30:00Z", "2026-12-18T12:00:00Z"]
    first = body["readings"][0]
    assert first["ph"] == 7.52 and first["orp_mv"] == 752.8 and first["temperature_c"] == 30.95
    assert first["battery_percent"] == 83 and isinstance(first["battery_percent"], int)
    assert first["simulated"] is False and first["device_name"] is None
    json.dumps(body)  # nothing DynamoDB-specific leaks into the response

    status, body = call(settings, store, "GET", "/api/summary")
    assert body["latest"]["measured_at"] == "2026-12-18T12:00:00Z"
    assert body["age_minutes"] == 0 and body["stale"] is False
    assert body["status"] == {"ph": "ok", "orp_mv": "ok", "battery": "ok"}
    assert body["devices"][0]["readings"] == 4
    assert body["devices"][0]["last_measured_at"] == "2026-12-18T12:00:00Z"
    assert body["weather_location"] == "Testville"


def test_late_reading_does_not_move_last_reported_back(settings, store, sent):
    call(settings, store, "POST", "/api/readings", body=reading(0))
    call(settings, store, "POST", "/api/readings", body=reading(300))
    device = store.devices()[0]
    assert device["readings"] == 2 and device["last_measured_at"] == "2026-12-18T12:00:00Z"


def test_bad_readings_are_rejected(settings, store, sent):
    bad = [
        reading(ph=15), reading(ph="7.5"), reading(ph=None), reading(ph=True), reading(temperature_c=float("nan")),
        reading(conductivity_us_cm=float("inf")), reading(battery_percent=83.5), reading(device_id=""),
        reading(measured_at="yesterday"), reading(measured_at="2026-12-18T12:00:00"), reading(-30),
        reading(raw_frame="xyz"), ["not", "an", "object"],
        reading(battery_mv=10 ** 400), reading(orp_mv=10 ** 400),          # too large for a float
        reading(measured_at="0001-01-01T00:00:00+14:00"),                  # before year 1 once converted
        reading(measured_at="1999-12-31T23:59:59Z"),                       # a poller with a dead clock
    ]
    for body in bad:
        assert call(settings, store, "POST", "/api/readings", body=body)[0] == 422, body
    assert store.devices() == []
    assert call(settings, store, "GET", "/api/readings", query={"hours": "0"})[0] == 422
    assert call(settings, store, "GET", "/api/readings", query={"hours": "lots"})[0] == 422
    assert call(settings, store, "GET", "/nothing")[0] == 404
    nested = event("POST", "/api/readings")
    nested["body"] = "[" * 200000 + "]" * 200000
    try:
        api.route(nested, settings, store, NOW)
    except api.HttpError as error:
        assert error.status == 422
    else:
        raise AssertionError("deeply nested JSON must be refused")
    assert store.devices() == []


def test_real_sensor_is_preferred_over_simulated(settings, store, sent):
    call(settings, store, "POST", "/api/readings", body=reading(30))
    call(settings, store, "POST", "/api/readings", body=reading(0, device_id="simulated", simulated=True))
    assert call(settings, store, "GET", "/api/summary")[1]["device_id"] == DEVICE
    assert sent == []


def test_status_matches_the_displayed_value(settings, store, sent):
    call(settings, store, "POST", "/api/readings", body=reading(0, ph=7.84, orp_mv=800.4))
    status = call(settings, store, "GET", "/api/summary")[1]["status"]
    assert status["ph"] == "ok" and status["orp_mv"] == "ok"  # shown as 7.8 and 800
    assert sent == []
    call(settings, store, "POST", "/api/readings", body=reading(-1, ph=7.86, orp_mv=549.4))
    status = call(settings, store, "GET", "/api/summary")[1]["status"]
    assert status["ph"] == "high" and status["orp_mv"] == "low"  # shown as 7.9 and 549


def test_rounding_matches_the_dashboard():
    """JavaScript's toFixed sends an exact half up; ORP comes in quarter millivolts, so halves are common."""
    from blueconnect_cloud import alerts
    assert alerts.format_value("orp_mv", 758.5) == "759 mV"
    assert alerts.format_value("orp_mv", 757.5) == "758 mV"
    assert alerts.format_value("orp_mv", 758.25) == "758 mV"
    assert alerts.format_value("ph", 7.85) == "7.8"   # 7.85 is stored as 7.8499999..., as in the browser
    assert alerts.format_value("ph", 7.25) == "7.3"   # 7.25 is exact
    assert alerts.format_value("ph", 7.5) == "7.5"
    band = {"min": 550, "max": 800}
    assert alerts.band_state("orp_mv", 800.5, band) == "high"   # shown as 801
    assert alerts.band_state("orp_mv", 800.25, band) == "ok"    # shown as 800
    assert alerts.band_state("orp_mv", 549.5, band) == "ok"     # shown as 550
    assert alerts.band_state("orp_mv", 549.25, band) == "low"   # shown as 549


def test_dosage_amounts():
    from blueconnect_cloud import dosing
    assert dosing.acid_ml(7.7, 7.2, 100) == 500
    assert dosing.acid_ml(7.3, 7.2, 100) == 100
    assert dosing.acid_ml(7.74, 7.2, 100) == 500   # judged as displayed: 7.74 shows as 7.7
    assert dosing.acid_ml(7.75, 7.2, 100) == 600   # and 7.75 shows as 7.8
    assert dosing.acid_ml(7.2, 7.2, 100) == 0
    assert dosing.acid_ml(7.0, 7.2, 100) == 0      # acid cannot raise it
    assert dosing.acid_ml(7.5, 7.4, 133.33) == 130  # to the nearest 10 ml
    # 1 ppm is 1 g per 1,000 L, and 12% liquid chlorine holds 120 g a litre
    assert dosing.chlorine_ml(1, 60000, 12) == 500
    assert dosing.chlorine_ml(4, 60000, 12) == 2000
    assert dosing.chlorine_ml(10, 60000, 12) == 5000
    assert dosing.chlorine_ml(2.5, 50000, 12.5) == 1000


def test_dosage_guide_in_the_summary(settings, store, sent, monkeypatch):
    call(settings, store, "POST", "/api/readings", body=reading(0, ph=7.68))
    assert call(settings, store, "GET", "/api/summary")[1]["dosing"] is None  # off until a volume is set

    monkeypatch.setenv("POOL_VOLUME_LITRES", "60000")
    monkeypatch.setenv("PH_TARGET", "7.2")
    monkeypatch.setenv("ACID_ML_PER_TENTH_PH", "100")
    monkeypatch.setenv("CHLORINE_PERCENT", "12")
    guide = call(config.load(), store, "GET", "/api/summary")[1]["dosing"]
    assert guide["pool_litres"] == 60000
    assert guide["acid"] == {"target_ph": 7.2, "ml_per_tenth_ph": 100, "from_ph": 7.7, "ml": 500}
    assert guide["chlorine"]["percent"] == 12
    assert [step["ppm"] for step in guide["chlorine"]["steps"]] == list(range(1, 11))
    assert [step["ml"] for step in guide["chlorine"]["steps"]] == [500 * ppm for ppm in range(1, 11)]
    json.dumps(guide)

    # with only a volume, the acid rule is scaled from it and the other settings take their defaults
    for name in ("PH_TARGET", "ACID_ML_PER_TENTH_PH", "CHLORINE_PERCENT"):
        monkeypatch.delenv(name)
    monkeypatch.setenv("POOL_VOLUME_LITRES", "45000")
    guide = call(config.load(), store, "GET", "/api/summary")[1]["dosing"]
    assert guide["acid"] == {"target_ph": 7.4, "ml_per_tenth_ph": 150, "from_ph": 7.7, "ml": 450}
    assert guide["chlorine"]["steps"][0] == {"ppm": 1, "ml": 360}  # 45 g from a 125 g/L product


def test_dosage_guide_before_any_reading(settings, store, sent, monkeypatch):
    monkeypatch.setenv("POOL_VOLUME_LITRES", "60000")
    guide = call(config.load(), store, "GET", "/api/summary")[1]["dosing"]
    assert guide["acid"]["from_ph"] is None and guide["acid"]["ml"] is None
    assert len(guide["chlorine"]["steps"]) == 10


def test_band_alerts(settings, store, sent):
    def post(minutes_ago, now, **values):
        api.route(event("POST", "/api/readings", body=reading(minutes_ago, **values)), settings, store, now)

    post(120, NOW - timedelta(minutes=120))
    assert sent == []
    post(90, NOW - timedelta(minutes=90), ph=8.01)
    assert [n["title"] for n in sent] == ["Pool: pH too high"]
    assert sent[0]["body"] == "pH is 8.0 (healthy range 7.2 to 7.8)." and sent[0]["priority"] == "high"
    post(60, NOW - timedelta(minutes=60), ph=8.1)
    assert len(sent) == 1  # still high: no repeat inside ALERT_REPEAT_HOURS
    post(30, NOW - timedelta(minutes=30), ph=7.6, orp_mv=520)
    assert [n["title"] for n in sent[1:]] == ["Pool: pH back in range", "Pool: ORP too low"]
    assert sent[2]["body"] == "ORP is 520 mV (healthy range 550 to 800 mV)."
    post(-400, NOW + timedelta(minutes=400), orp_mv=530)
    assert sent[-1]["title"] == "Pool: ORP still too low" and len(sent) == 4


def test_old_readings_never_notify(settings, store, sent):
    """A migration or a backlog from the poller must not set the phone buzzing."""
    for minutes in (600, 570, 540):
        call(settings, store, "POST", "/api/readings", body=reading(minutes, ph=8.4, orp_mv=300))
    assert sent == []
    assert store.get_state(DEVICE, "ph")["state"] == "high"
    call(settings, store, "POST", "/api/readings", body=reading(0, ph=8.4, orp_mv=300))
    assert sorted(n["title"] for n in sent) == ["Pool: ORP too low", "Pool: pH too high"]


def test_weather(settings, store, monkeypatch):
    hour = int(NOW.timestamp())
    canned = {
        "hourly": {"time": [hour - 7200, hour - 3600, hour, hour + 3600],
                   "temperature_2m": [22.5, None, 24.0, 25.0]},
        "current": {"time": hour, "temperature_2m": 24.2},
    }
    requested = []
    monkeypatch.setattr(weather, "_download", lambda url: requested.append(url) or canned)
    monkeypatch.setattr(weather, "_cache", {})
    points = weather.hourly(-33.87, 151.21, 6, NOW, download=weather._download)
    assert points == [{"t": "2026-12-18T10:00:00Z", "temperature_c": 22.5},
                      {"t": "2026-12-18T12:00:00Z", "temperature_c": 24.2}]
    assert "past_days=1" in requested[0] and "latitude=-33.87" in requested[0]
    weather.hourly(-33.87, 151.21, 6, NOW, download=weather._download)
    assert len(requested) == 1  # second call came from the cache

    def broken(*args, **kwargs):
        raise OSError("no network")
    monkeypatch.setattr(weather, "hourly", broken)
    assert call(settings, store, "GET", "/api/weather", query={"hours": "6"})[0] == 502


def test_handler_returns_an_api_gateway_response(settings, store, sent, monkeypatch):
    monkeypatch.setattr(api, "_ready", (settings, store))
    response = api.handler(event("GET", "/api/summary"), None)
    assert response["statusCode"] == 200 and json.loads(response["body"])["latest"] is None
    assert response["headers"] == {"content-type": "application/json", "cache-control": "no-store"}
    refused = api.handler(event("GET", "/api/summary", claims=None), None)
    assert refused["statusCode"] == 401 and "sign in" in json.loads(refused["body"])["detail"]
    encoded = event("POST", "/api/readings")
    import base64
    encoded["body"] = base64.b64encode(json.dumps(reading(-0.0)).encode()).decode()
    encoded["isBase64Encoded"] = True
    monkeypatch.setattr(api, "datetime", type("Fixed", (datetime,), {"now": classmethod(lambda cls, tz=None: NOW)}))
    assert api.handler(encoded, None)["statusCode"] == 201
