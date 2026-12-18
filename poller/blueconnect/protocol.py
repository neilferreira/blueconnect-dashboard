"""Decode the measurement frame a Blue Connect notifies after a measurement.

The layout comes from community reverse engineering, not from the manufacturer
(see docs/protocol.md for sources). The frame is little-endian:

    byte 0      marker: 0x33 (12-byte frame) or 0x23 (11-byte frame, older firmware)
    bytes 1-2   temperature, hundredths of a degree Celsius
    bytes 3-4   raw pH             pH = (2048 - raw) / 232 + 7
    bytes 5-6   raw ORP            mV = raw / 4
    bytes 7-8   raw conductivity   0 means no reading
    bytes 9-10  battery voltage, millivolts
"""

FRAME_MARKERS = (0x33, 0x23)
MIN_FRAME_LENGTH = 11

PH_NEUTRAL_RAW = 2048
PH_COUNTS_PER_UNIT = 232.0
ORP_COUNTS_PER_MV = 4.0

BATTERY_EMPTY_MV = 3400
BATTERY_FULL_MV = 3640
CONDUCTIVITY_COEFFICIENT = 1.0615


class FrameError(ValueError):
    """The bytes are not a measurement frame."""


def _u16(frame, offset):
    return frame[offset] | (frame[offset + 1] << 8)


def battery_percent(millivolts):
    span = BATTERY_FULL_MV - BATTERY_EMPTY_MV
    return max(0, min(100, int(round((millivolts - BATTERY_EMPTY_MV) * 100.0 / span))))


def decode_frame(frame):
    """Return the readings held in a measurement frame as a dict.

    Conductivity and salinity are None when the sensor reports no reading.
    """
    frame = bytes(frame)
    if len(frame) < MIN_FRAME_LENGTH or frame[0] not in FRAME_MARKERS:
        raise FrameError("not a measurement frame: %s" % frame.hex())

    ph_raw = _u16(frame, 3)
    orp_raw = _u16(frame, 5)
    conductivity_raw = _u16(frame, 7)
    battery_mv = _u16(frame, 9)

    conductivity = None
    salinity = None
    if conductivity_raw:
        conductivity = round(1.0 / (conductivity_raw * 1e-6) * CONDUCTIVITY_COEFFICIENT, 1)
        salinity = round(1.0 / (conductivity_raw * 0.001) * CONDUCTIVITY_COEFFICIENT * 0.5, 2)

    return {
        "temperature_c": round(_u16(frame, 1) / 100.0, 2),
        "ph": round((PH_NEUTRAL_RAW - ph_raw) / PH_COUNTS_PER_UNIT + 7.0, 2),
        "orp_mv": round(orp_raw / ORP_COUNTS_PER_MV, 1),
        "battery_mv": battery_mv,
        "battery_percent": battery_percent(battery_mv),
        "conductivity_us_cm": conductivity,
        "salinity_g_l": salinity,
        "raw_frame": frame.hex(),
    }
