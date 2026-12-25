from datetime import datetime, timezone


def utcnow():
    """Naive UTC, matching the TIMESTAMP columns in the database."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def iso(ts):
    """Database timestamps are naive UTC; the Z lets browsers show local time."""
    return ts.isoformat(timespec="seconds") + "Z" if ts else None


def parse_position(data):
    """Return (latitude, longitude, valid). A missing position is valid and gives None, None."""
    lat, lon = data.get("latitude"), data.get("longitude")
    if lat in (None, "") and lon in (None, ""):
        return None, None, True
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return None, None, False
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None, None, False
    if lat == 0 and lon == 0:  # the agents send 0,0 when they could not get a fix
        return None, None, True
    return lat, lon, True


def parse_battery(value):
    try:
        level = int(float(value))
    except (TypeError, ValueError, OverflowError):
        return None
    return level if 0 <= level <= 100 else None
