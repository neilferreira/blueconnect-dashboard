"""Settings, all from environment variables. Terraform sets them on the functions."""

import os
from dataclasses import dataclass
from datetime import timedelta, timezone


def _float(name: str, default: float | None) -> float | None:
    value = os.environ.get(name, "").strip()
    return float(value) if value else default


@dataclass(frozen=True)
class Settings:
    table_name: str
    api_token: str | None          # the poller sends it to store a reading
    cognito_client_id: str | None  # the dashboard's sign-in; reading is refused without it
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
    pool_volume_litres: float | None    # setting it switches the dosage guides on
    ph_target: float                    # the acid guide brings the pH down to this
    acid_ml_per_tenth_ph: float | None  # acid that lowers this pool's pH by 0.1; None: estimated from the volume
    chlorine_percent: float             # liquid chlorine strength, weight in volume: 12.5 is 125 g/L

    @property
    def bands(self) -> dict:
        return {
            "ph": {"min": self.ph_min, "max": self.ph_max},
            "orp_mv": {"min": self.orp_min, "max": self.orp_max},
        }

    @property
    def local_zone(self) -> timezone:
        return timezone(timedelta(hours=self.utc_offset_hours))


def load() -> Settings:
    return Settings(
        table_name=os.environ.get("TABLE_NAME", "blueconnect"),
        api_token=os.environ.get("API_TOKEN") or None,
        cognito_client_id=os.environ.get("COGNITO_CLIENT_ID") or None,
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
        pool_volume_litres=_float("POOL_VOLUME_LITRES", None),
        ph_target=_float("PH_TARGET", 7.4),
        acid_ml_per_tenth_ph=_float("ACID_ML_PER_TENTH_PH", None),
        chlorine_percent=_float("CHLORINE_PERCENT", 12.5),
    )
