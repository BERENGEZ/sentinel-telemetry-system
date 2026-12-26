from datetime import datetime, timezone


def utcnow():
    """Current UTC time without a timezone, the way the database stores it."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def iso(ts):
    """The Z tells browsers the time is UTC, so they can show local time."""
    if ts is None:
        return None
    return ts.isoformat(timespec="seconds") + "Z"


def to_float(value):
    return None if value is None else float(value)


def parse_position(data):
    """Return (latitude, longitude), or (None, None) if there is no position.

    Raises ValueError if the coordinates are not valid.
    """
    lat, lon = data.get("latitude"), data.get("longitude")
    if lat in (None, "") and lon in (None, ""):
        return None, None
    try:
        lat, lon = float(lat), float(lon)
    except TypeError:
        raise ValueError("Coordinates must be numbers")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("Coordinates out of range")
    if lat == 0 and lon == 0:  # devices send 0,0 when they have no GPS fix
        return None, None
    return lat, lon


def parse_battery(value):
    try:
        level = int(float(value))
    except (TypeError, ValueError, OverflowError):
        return None
    return level if 0 <= level <= 100 else None
