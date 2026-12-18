"""Outside air temperature from Open-Meteo (https://open-meteo.com), for the dashboard.

Open-Meteo needs no key. It returns modelled hourly temperatures for the grid
cell around the given point, not a weather-station measurement.
"""

import json
import math
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

URL = "https://api.open-meteo.com/v1/forecast"
CACHE_SECONDS = 600
MAX_PAST_DAYS = 92
MAX_BYTES = 1_000_000  # three months of hourly values is about 60 kB

_cache: dict = {}


def _download(url: str) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": "blueconnect"})
    with urllib.request.urlopen(request, timeout=6) as response:
        return json.loads(response.read(MAX_BYTES))


def hourly(latitude: float, longitude: float, hours: float, now: datetime, download=_download) -> list[dict]:
    """Air temperature for the last `hours`, oldest first: [{"t": "...Z", "temperature_c": 24.1}, ...]."""
    past_days = min(MAX_PAST_DAYS, max(1, math.ceil(hours / 24)))
    key = (latitude, longitude, past_days)
    cached = _cache.get(key)
    if cached and time.monotonic() - cached[0] < CACHE_SECONDS:
        data = cached[1]
    else:
        data = download(URL + "?" + urllib.parse.urlencode({
            "latitude": latitude, "longitude": longitude,
            "hourly": "temperature_2m", "current": "temperature_2m",
            "past_days": past_days, "forecast_days": 1,
            "timeformat": "unixtime", "timezone": "GMT",
        }))
        if not isinstance(data, dict) or not isinstance(data.get("hourly"), dict):
            raise ValueError("unexpected answer from Open-Meteo")
        _cache[key] = (time.monotonic(), data)

    start = (now - timedelta(hours=hours)).timestamp()
    end = now.timestamp()
    points = {}
    series = data.get("hourly") or {}
    for stamp, value in zip(series.get("time") or [], series.get("temperature_2m") or []):
        if value is not None and start <= stamp <= end:
            points[stamp] = value
    current = data.get("current") or {}
    if current.get("temperature_2m") is not None and start <= current.get("time", 0) <= end:
        points[current["time"]] = current["temperature_2m"]

    return [
        {"t": datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "temperature_c": points[stamp]}
        for stamp in sorted(points)
    ]
