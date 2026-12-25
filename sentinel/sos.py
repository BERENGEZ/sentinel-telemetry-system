"""SOS events: raise, move, acknowledge, resolve."""
from . import alerts, db
from .realtime import notify
from .util import iso, utcnow

OPEN = ("active", "acknowledged")

SELECT = """SELECT s.*, u.full_name, u.email, u.circle_id AS victim_circle_id, d.device_name, c.name AS circle_name
            FROM sos_events s JOIN users u ON u.id = s.user_id
            LEFT JOIN devices d ON d.device_id = s.device_id
            LEFT JOIN circles c ON c.id = s.circle_id"""


def _visible(user):
    """SQL condition for the events this user may see and act on."""
    if user["is_admin"]:
        return "TRUE", ()
    if user["circle_id"]:
        return "(s.user_id = %s OR s.circle_id = %s OR u.circle_id = %s)", (
            user["id"], user["circle_id"], user["circle_id"])
    return "s.user_id = %s", (user["id"],)


def describe(event):
    return {
        "sos_id": event["id"], "user_id": event["user_id"], "device_id": event["device_id"],
        "name": event["full_name"] or event["email"], "device_name": event["device_name"],
        "latitude": float(event["latitude"]) if event["latitude"] is not None else None,
        "longitude": float(event["longitude"]) if event["longitude"] is not None else None,
        "status": event["status"], "started_at": iso(event["timestamp"]),
        "acknowledged_by": event["acknowledged_by"], "acknowledged_at": iso(event["acknowledged_at"]),
        "resolved_by": event["resolved_by"],
    }


def list_open(cur, user):
    where, params = _visible(user)
    cur.execute(f"{SELECT} WHERE s.status IN %s AND {where} ORDER BY s.timestamp DESC", (OPEN, *params))
    return cur.fetchall()


def history(cur, user, limit=25):
    where, params = _visible(user)
    cur.execute(f"{SELECT} WHERE {where} ORDER BY s.timestamp DESC LIMIT %s", (*params, limit))
    return cur.fetchall()


def _place(lat, lon):
    if lat is None:
        return "location not available yet"
    return f"https://www.google.com/maps?q={lat},{lon}"


def raise_or_move(user_id, source_id, lat, lon, update_only=False):
    """Raise an SOS, or update the open one from the same source.

    A missing position never blocks an SOS and never erases a known position.
    With update_only (the regular position updates) nothing is raised, so a late
    update cannot re-open an SOS that was already resolved: it returns None.
    """
    with db.cursor() as cur:
        cur.execute("SELECT circle_id FROM users WHERE id = %s FOR UPDATE", (user_id,))
        circle_id = cur.fetchone()["circle_id"]
        cur.execute("SELECT * FROM sos_events WHERE device_id = %s AND status IN %s ORDER BY timestamp DESC LIMIT 1",
                    (source_id, OPEN))
        current = cur.fetchone()
        if current:
            event_id, first_position = current["id"], current["latitude"] is None and lat is not None
            if lat is not None:
                cur.execute("UPDATE sos_events SET latitude = %s, longitude = %s WHERE id = %s", (lat, lon, event_id))
        elif update_only:
            return None
        else:
            first_position = False
            cur.execute(
                """INSERT INTO sos_events (device_id, user_id, circle_id, latitude, longitude, timestamp)
                   VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
                (source_id, user_id, circle_id, lat, lon, utcnow()))
            event_id = cur.fetchone()["id"]
        cur.execute(f"{SELECT} WHERE s.id = %s", (event_id,))
        event = cur.fetchone()

    info = describe(event)
    notify("sos_location" if update_only else "sos_alert", info, user_id, event["circle_id"])
    if not update_only:
        alerts.send_later(f"🚨 **SOS:** {info['name']} needs help! {_place(info['latitude'], info['longitude'])}")
    elif first_position:
        alerts.send_later(f"📍 **SOS location:** {info['name']} is here: {_place(lat, lon)}")
    return info


def _change(user, event_id, sql, params, event_name, own_allowed=True):
    where, where_params = _visible(user)
    with db.cursor() as cur:
        cur.execute(f"{SELECT} WHERE s.id = %s AND s.status IN %s AND {where} FOR UPDATE OF s",
                    (event_id, OPEN, *where_params))
        event = cur.fetchone()
        if not event or (not own_allowed and event["user_id"] == user["id"]):
            return None
        cur.execute(f"UPDATE sos_events SET {sql} WHERE id = %s", (*params, event_id))
        cur.execute(f"{SELECT} WHERE s.id = %s", (event_id,))
        event = cur.fetchone()
    info = describe(event)
    notify(event_name, info, event["user_id"], event["circle_id"])
    return info


def acknowledge(user, event_id):
    return _change(user, event_id, "status = 'acknowledged', acknowledged_by = %s, acknowledged_at = %s",
                   (user["display_name"], utcnow()), "sos_acknowledged", own_allowed=False)


def resolve(user, event_id):
    info = _change(user, event_id, "status = 'resolved', resolved_by = %s, resolved_at = %s",
                   (user["display_name"], utcnow()), "sos_resolved")
    if info:
        alerts.send_later(f"✅ **SOS resolved:** {info['name']}, by {info['resolved_by']}.")
    return info


def resolve_own(user):
    with db.cursor() as cur:
        cur.execute("SELECT id FROM sos_events WHERE user_id = %s AND status IN %s", (user["id"], OPEN))
        ids = [row["id"] for row in cur.fetchall()]
    for event_id in ids:
        resolve(user, event_id)
