"""Device queries shared by the map, the devices page and the admin pages."""
from . import config
from .util import iso, utcnow

SELECT = """SELECT d.device_id, d.device_name, d.user_id, COALESCE(d.lost_mode, FALSE) AS lost, d.created_at,
                   u.full_name, u.email, u.circle_id,
                   t.battery_level, t.ip_address, t.timestamp AS last_seen,
                   p.latitude, p.longitude, p.timestamp AS located_at
            FROM devices d JOIN users u ON u.id = d.user_id
            LEFT JOIN LATERAL (SELECT battery_level, ip_address, timestamp FROM telemetry
                WHERE device_id = d.device_id ORDER BY timestamp DESC LIMIT 1) t ON true
            LEFT JOIN LATERAL (SELECT latitude, longitude, timestamp FROM telemetry
                WHERE device_id = d.device_id AND latitude IS NOT NULL AND longitude IS NOT NULL
                  AND NOT (latitude = 0 AND longitude = 0)
                ORDER BY timestamp DESC LIMIT 1) p ON true"""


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


def map_data(cur, user, trail_length=50):
    rows = visible_to(cur, user)
    trails = {row["device_id"]: [] for row in rows}
    if rows:
        cur.execute(
            """SELECT ids.device_id, h.latitude, h.longitude FROM unnest(%s) AS ids(device_id)
               JOIN LATERAL (SELECT latitude, longitude, timestamp FROM telemetry
                   WHERE device_id = ids.device_id AND latitude IS NOT NULL AND longitude IS NOT NULL
                     AND NOT (latitude = 0 AND longitude = 0)
                   ORDER BY timestamp DESC LIMIT %s) h ON true
               ORDER BY h.timestamp DESC""", (list(trails), trail_length))
        for point in cur.fetchall():
            trails[point["device_id"]].append([float(point["latitude"]), float(point["longitude"])])
    return [{
        "id": row["device_id"], "name": row["device_name"], "owner": row["full_name"] or row["email"],
        "mine": row["user_id"] == user["id"],
        "circle": bool(user["circle_id"]) and row["circle_id"] == user["circle_id"] and row["user_id"] != user["id"],
        "status": row["status"], "lost": row["lost"], "battery": row["battery_level"],
        "last_seen": iso(row["last_seen"]), "located_at": iso(row["located_at"]),
        "latitude": float(row["latitude"]) if row["latitude"] is not None else None,
        "longitude": float(row["longitude"]) if row["longitude"] is not None else None,
        "trail": trails[row["device_id"]],
    } for row in rows]
