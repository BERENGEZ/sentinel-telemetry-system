"""SOS events: start, update position, acknowledge, resolve."""
from . import alerts, db
from .realtime import notify
from .util import iso, to_float, utcnow

OPEN = ("active", "acknowledged")

SELECT = """
    SELECT s.*, u.full_name, u.email, d.device_name, c.name AS circle_name
    FROM sos_events s
    JOIN users u ON u.id = s.user_id
    LEFT JOIN devices d ON d.device_id = s.device_id
    LEFT JOIN circles c ON c.id = s.circle_id
"""


def visible_to(user):
    """SQL condition and parameters for the events this user may see."""
    if user["is_admin"]:
        return "TRUE", ()
    if user["circle_id"]:
        return (
            "(s.user_id = %s OR s.circle_id = %s OR u.circle_id = %s)",
            (user["id"], user["circle_id"], user["circle_id"]),
        )
    return "s.user_id = %s", (user["id"],)


def describe(event):
    """The version of an event that is sent to the browser."""
    return {
        "sos_id": event["id"],
        "user_id": event["user_id"],
        "device_id": event["device_id"],
        "name": event["full_name"] or event["email"],
        "device_name": event["device_name"],
        "latitude": to_float(event["latitude"]),
        "longitude": to_float(event["longitude"]),
        "status": event["status"],
        "started_at": iso(event["timestamp"]),
        "acknowledged_by": event["acknowledged_by"],
        "acknowledged_at": iso(event["acknowledged_at"]),
        "resolved_by": event["resolved_by"],
    }


def list_open(cur, user):
    condition, params = visible_to(user)
    cur.execute(
        f"{SELECT} WHERE s.status IN %s AND {condition} ORDER BY s.timestamp DESC",
        (OPEN, *params),
    )
    return cur.fetchall()


def history(cur, user):
    condition, params = visible_to(user)
    cur.execute(f"{SELECT} WHERE {condition} ORDER BY s.timestamp DESC LIMIT 25", params)
    return cur.fetchall()


def get_event(cur, event_id):
    cur.execute(f"{SELECT} WHERE s.id = %s", (event_id,))
    return cur.fetchone()


def find_open(cur, source_id):
    """The open SOS from this device or person, if there is one."""
    cur.execute(
        """SELECT * FROM sos_events WHERE device_id = %s AND status IN %s
           ORDER BY timestamp DESC LIMIT 1 FOR UPDATE""",
        (source_id, OPEN),
    )
    return cur.fetchone()


def save_position(cur, event_id, lat, lon):
    if lat is not None:  # losing GPS must not erase the last known position
        cur.execute(
            "UPDATE sos_events SET latitude = %s, longitude = %s WHERE id = %s",
            (lat, lon, event_id),
        )


def map_link(lat, lon):
    if lat is None:
        return "location not available yet"
    return f"https://www.google.com/maps?q={lat},{lon}"


def start(user_id, source_id, lat, lon):
    """Start an SOS. Pressing again while one is open repeats the alert."""
    with db.cursor() as cur:
        # Lock the user, so pressing twice quickly cannot create two events.
        cur.execute("SELECT circle_id FROM users WHERE id = %s FOR UPDATE", (user_id,))
        circle_id = cur.fetchone()["circle_id"]

        current = find_open(cur, source_id)
        if current:
            event_id = current["id"]
            save_position(cur, event_id, lat, lon)
        else:
            cur.execute(
                """INSERT INTO sos_events (device_id, user_id, circle_id, latitude, longitude, timestamp)
                   VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
                (source_id, user_id, circle_id, lat, lon, utcnow()),
            )
            event_id = cur.fetchone()["id"]
        event = get_event(cur, event_id)

    info = describe(event)
    notify("sos_alert", info, user_id, event["circle_id"])
    link = map_link(info["latitude"], info["longitude"])
    alerts.send_later(f"🚨 **SOS:** {info['name']} needs help! {link}")
    return info


def update_position(user_id, source_id, lat, lon):
    """Move an open SOS. Returns None if it was already resolved."""
    with db.cursor() as cur:
        current = find_open(cur, source_id)
        if not current:
            return None
        save_position(cur, current["id"], lat, lon)
        event = get_event(cur, current["id"])

    info = describe(event)
    notify("sos_location", info, user_id, event["circle_id"])
    if current["latitude"] is None and lat is not None:
        alerts.send_later(f"📍 **SOS location:** {info['name']} is here: {map_link(lat, lon)}")
    return info


def lock_open_event(cur, user, event_id):
    """The event, if it is still open and this user may see it."""
    condition, params = visible_to(user)
    cur.execute(
        f"{SELECT} WHERE s.id = %s AND s.status IN %s AND {condition} FOR UPDATE OF s",
        (event_id, OPEN, *params),
    )
    return cur.fetchone()


def acknowledge(user, event_id):
    with db.cursor() as cur:
        event = lock_open_event(cur, user, event_id)
        if not event or event["user_id"] == user["id"]:  # you cannot answer your own SOS
            return None
        cur.execute(
            """UPDATE sos_events SET status = 'acknowledged', acknowledged_by = %s, acknowledged_at = %s
               WHERE id = %s""",
            (user["display_name"], utcnow(), event_id),
        )
        event = get_event(cur, event_id)

    info = describe(event)
    notify("sos_acknowledged", info, event["user_id"], event["circle_id"])
    return info


def resolve(user, event_id):
    with db.cursor() as cur:
        if not lock_open_event(cur, user, event_id):
            return None
        cur.execute(
            "UPDATE sos_events SET status = 'resolved', resolved_by = %s, resolved_at = %s WHERE id = %s",
            (user["display_name"], utcnow(), event_id),
        )
        event = get_event(cur, event_id)

    info = describe(event)
    notify("sos_resolved", info, event["user_id"], event["circle_id"])
    alerts.send_later(f"✅ **SOS resolved:** {info['name']}, by {info['resolved_by']}.")
    return info


def resolve_own(user):
    with db.cursor() as cur:
        cur.execute("SELECT id FROM sos_events WHERE user_id = %s AND status IN %s", (user["id"], OPEN))
        events = cur.fetchall()
    for event in events:
        resolve(user, event["id"])
