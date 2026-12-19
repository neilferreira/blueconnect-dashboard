"""Dosage guides: acid to bring the pH down, and liquid chlorine for each ppm of free chlorine.

The chlorine figures are arithmetic. The acid figure is a rule of thumb: how far acid moves the
pH depends on the water's total alkalinity, which the sensor does not measure.
"""

from decimal import ROUND_HALF_UP, Decimal

from . import alerts

# Pool hydrochloric acid (about 32%) lowers the pH by roughly 0.1 for every 33 ml in 10,000 L when
# the total alkalinity is near 100 ppm. Used when no figure for the pool itself has been set.
ACID_ML_PER_TENTH_PH_PER_LITRE = 1 / 300

CHLORINE_STEPS_PPM = range(1, 11)


def _to_10_ml(ml: float) -> int:
    return int((Decimal(ml) / 10).quantize(Decimal(1), rounding=ROUND_HALF_UP)) * 10


def acid_ml(ph: float, target: float, ml_per_tenth: float) -> int:
    """Acid that takes the pH, as the dashboard displays it, down to the target. 0 if it is there."""
    tenths = (alerts.shown(ph, 1) - Decimal(str(target))) * 10
    return _to_10_ml(float(tenths) * ml_per_tenth) if tenths > 0 else 0


def chlorine_ml(ppm: float, litres: float, percent: float) -> int:
    """Liquid chlorine that adds ppm of free chlorine. percent is weight in volume: 12 is 120 g/L."""
    grams = ppm * litres / 1000  # 1 ppm is 1 g in every 1,000 L
    return _to_10_ml(grams / (percent * 10) * 1000)


def guide(settings, latest: dict | None) -> dict | None:
    """What the dashboard's dosage panels show, or None when no pool volume has been set."""
    litres = settings.pool_volume_litres
    if not litres or litres <= 0 or settings.chlorine_percent <= 0:
        return None
    per_tenth = settings.acid_ml_per_tenth_ph or litres * ACID_ML_PER_TENTH_PH_PER_LITRE
    ph = latest.get("ph") if latest else None
    return {
        "pool_litres": round(litres),
        "acid": {
            "target_ph": settings.ph_target,
            "ml_per_tenth_ph": round(per_tenth),
            "from_ph": None if ph is None else float(alerts.shown(ph, 1)),
            "ml": None if ph is None else acid_ml(ph, settings.ph_target, per_tenth),
        },
        "chlorine": {
            "percent": settings.chlorine_percent,
            "steps": [
                {"ppm": ppm, "ml": chlorine_ml(ppm, litres, settings.chlorine_percent)}
                for ppm in CHLORINE_STEPS_PPM
            ],
        },
    }
