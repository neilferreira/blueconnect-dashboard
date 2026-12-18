"""Settings, all from environment variables. Terraform sets them on the functions."""

import ipaddress
import os
from dataclasses import dataclass
from datetime import timedelta, timezone


def _float(name: str, default: float | None) -> float | None:
    value = os.environ.get(name, "").strip()
    return float(value) if value else default


def _networks(value: str) -> tuple:
    return tuple(ipaddress.ip_network(part.strip(), strict=False) for part in value.split(",") if part.strip())


@dataclass(frozen=True)
class Settings:
    table_name: str
    api_token: str | None
    allowed_networks: tuple
    allow_any_address: bool        # only consulted when allowed_networks is empty
    pool_name: str
    ph_min: float
    ph_max: float
    orp_min: float
    orp_max: float
    battery_low_percent: float
    stale_after_minutes: float     # the dashboard marks the latest reading as old
    stale_alert_hours: float       # a push notification goes out
    alert_repeat_hours: float
    ntfy_url: str | None
    ntfy_token: str | None
    latitude: float | None
    longitude: float | None
    location_name: str | None
    utc_offset_hours: float

    @property
    def bands(self) -> dict:
        return {
            "ph": {"min": self.ph_min, "max": self.ph_max},
            "orp_mv": {"min": self.orp_min, "max": self.orp_max},
        }

    @property
    def local_zone(self) -> timezone:
        return timezone(timedelta(hours=self.utc_offset_hours))

    def ip_allowed(self, address: str) -> bool:
        if not self.allowed_networks:
            return self.allow_any_address  # no list means nobody, unless opened on purpose
        try:
            parsed = ipaddress.ip_address(address)
        except ValueError:
            return False
        return any(parsed in network for network in self.allowed_networks)


def load() -> Settings:
    return Settings(
        table_name=os.environ.get("TABLE_NAME", "blueconnect"),
        api_token=os.environ.get("API_TOKEN") or None,
        allowed_networks=_networks(os.environ.get("ALLOWED_CIDRS", "")),
        allow_any_address=os.environ.get("ALLOW_ANY_ADDRESS", "").strip().lower() in ("1", "true", "yes"),
        pool_name=os.environ.get("POOL_NAME") or "Pool",
        ph_min=_float("PH_MIN", 7.2),
        ph_max=_float("PH_MAX", 7.8),
        orp_min=_float("ORP_MIN", 550),
        orp_max=_float("ORP_MAX", 800),
        battery_low_percent=_float("BATTERY_LOW_PERCENT", 15),
        stale_after_minutes=_float("STALE_AFTER_MINUTES", 90),
        stale_alert_hours=_float("STALE_ALERT_HOURS", 3),
        alert_repeat_hours=_float("ALERT_REPEAT_HOURS", 6),
        ntfy_url=os.environ.get("NTFY_URL") or None,
        ntfy_token=os.environ.get("NTFY_TOKEN") or None,
        latitude=_float("WEATHER_LATITUDE", None),
        longitude=_float("WEATHER_LONGITUDE", None),
        location_name=os.environ.get("WEATHER_LOCATION") or None,
        utc_offset_hours=_float("UTC_OFFSET_HOURS", 0),
    )
