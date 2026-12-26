"""Device queries shared by the map, the devices page and the admin pages."""
from . import config
from .util import iso, to_float, utcnow

# Each device with its latest report (t) and its latest known position (p).
SELECT = """
    SELECT d.device_id, d.device_name, d.user_id, COALESCE(d.lost_mode, FALSE) AS lost, d.created_at,
           u.full_name, u.email, u.circle_id,
           t.battery_level, t.ip_address, t.timestamp AS last_seen,
           p.latitude, p.longitude, p.timestamp AS located_at
    FROM devices d
    JOIN users u ON u.id = d.user_id
    LEFT JOIN LATERAL (
        SELECT battery_level, ip_address, timestamp FROM telemetry
        WHERE device_id = d.device_id
        ORDER BY timestamp DESC LIMIT 1
    ) t ON true
    LEFT JOIN LATERAL (
        SELECT latitude, longitude, timestamp FROM telemetry
        WHERE device_id = d.device_id AND latitude IS NOT NULL AND longitude IS NOT NULL
          AND NOT (latitude = 0 AND longitude = 0)
        ORDER BY timestamp DESC LIMIT 1
    ) p ON true
"""


def status(last_seen):
    if last_seen is None:
        return "waiting"
    age = (utcnow() - last_seen).total_seconds()
    return "offline" if age > config.OFFLINE_AFTER_MINUTES * 60 else "online"


def _with_status(rows):
    for row in rows:
        row["status"] = status(row["last_seen"])
    return rows


def owned_by(cur, user_id):
    cur.execute(f"{SELECT} WHERE d.user_id = %s ORDER BY d.created_at DESC", (user_id,))
    return _with_status(cur.fetchall())


def all_devices(cur):
    cur.execute(f"{SELECT} ORDER BY d.created_at DESC")
    return _with_status(cur.fetchall())


def visible_to(cur, user):
    if user["is_admin"]:
        return all_devices(cur)
    if not user["circle_id"]:
        return owned_by(cur, user["id"])
    cur.execute(f"{SELECT} WHERE d.user_id = %s OR u.circle_id = %s ORDER BY d.created_at DESC",
                (user["id"], user["circle_id"]))
    return _with_status(cur.fetchall())


def get_trail(cur, device_id):
    """The last 50 known positions, newest first."""
    cur.execute(
        """SELECT latitude, longitude FROM telemetry
           WHERE device_id = %s AND latitude IS NOT NULL AND longitude IS NOT NULL
             AND NOT (latitude = 0 AND longitude = 0)
           ORDER BY timestamp DESC LIMIT 50""", (device_id,))
    return [[float(row["latitude"]), float(row["longitude"])] for row in cur.fetchall()]


def map_data(cur, user):
    result = []
    for row in visible_to(cur, user):
        mine = row["user_id"] == user["id"]
        same_circle = user["circle_id"] is not None and row["circle_id"] == user["circle_id"]
        result.append({
            "id": row["device_id"],
            "name": row["device_name"],
            "owner": row["full_name"] or row["email"],
            "mine": mine,
            "circle": same_circle and not mine,
            "status": row["status"],
            "lost": row["lost"],
            "battery": row["battery_level"],
            "last_seen": iso(row["last_seen"]),
            "located_at": iso(row["located_at"]),
            "latitude": to_float(row["latitude"]),
            "longitude": to_float(row["longitude"]),
            "trail": get_trail(cur, row["device_id"]),
        })
    return result
