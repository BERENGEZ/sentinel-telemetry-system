"""JSON API for the device agents (X-API-Key) and for the web pages (session cookie).

Exempt from CSRF tokens because devices have none; the SameSite=Lax session
cookie is not sent with cross-site POST requests.
"""
from flask import Blueprint, g, jsonify, request

from .. import alerts, db, devices, sos
from ..extensions import csrf
from ..realtime import notify
from ..security import api_login_required, client_ip
from ..util import parse_battery, parse_position, utcnow

bp = Blueprint("api", __name__, url_prefix="/api")
csrf.exempt(bp)

LOW_BATTERY = 15


def _json():
    data = request.get_json(silent=True, force=True)
    return data if isinstance(data, dict) else None


def _device(cur, api_key):
    cur.execute("""SELECT d.*, u.circle_id FROM devices d JOIN users u ON u.id = d.user_id
                   WHERE d.api_key = %s""", (api_key,))
    return cur.fetchone()


@bp.get("/state")
@api_login_required
def state():
    """Everything the map shows. The page fetches this again whenever something changes."""
    with db.cursor() as cur:
        return jsonify(devices=devices.map_data(cur, g.user),
                       sos=[sos.describe(event) for event in sos.list_open(cur, g.user)])


@bp.post("/heartbeat")
def heartbeat():
    api_key = request.headers.get("X-API-Key")
    if not api_key:
        return jsonify(error="Missing API key."), 401
    data = _json()
    if data is None:
        return jsonify(error="Invalid JSON."), 400
    try:
        lat, lon = parse_position(data)
    except ValueError:
        return jsonify(error="Invalid coordinates."), 400
    battery = parse_battery(data.get("battery_level"))

    with db.cursor() as cur:
        device = _device(cur, api_key)
        if not device:
            return jsonify(error="Invalid API key."), 403
        cur.execute("SELECT battery_level FROM telemetry WHERE device_id = %s ORDER BY timestamp DESC LIMIT 1",
                    (device["device_id"],))
        last = cur.fetchone()
        previous = last["battery_level"] if last else None
        cur.execute("""INSERT INTO telemetry (device_id, ip_address, latitude, longitude, battery_level, timestamp)
                       VALUES (%s, %s, %s, %s, %s, %s)""",
                    (device["device_id"], client_ip(), lat, lon, battery, utcnow()))
        cur.execute("UPDATE devices SET offline_alerted = FALSE WHERE device_id = %s", (device["device_id"],))
        cur.execute("SELECT 1 FROM sos_events WHERE device_id = %s AND status IN %s", (device["device_id"], sos.OPEN))
        urgent = bool(device["lost_mode"] or cur.fetchone())

    was_low = previous is not None and previous <= LOW_BATTERY
    if battery is not None and battery <= LOW_BATTERY and not was_low:
        alerts.send_later(f"🔋 **Low battery:** `{device['device_name']}` is at {battery}%.")
    notify("devices_changed", {}, device["user_id"], device["circle_id"])
    return jsonify(status="success", interval_seconds=60 if urgent else 300)


@bp.post("/sos")
def raise_sos():
    """Raise or update an SOS. Bad or missing coordinates never block it."""
    data = _json() or {}
    try:
        lat, lon = parse_position(data)
    except ValueError:
        lat, lon = None, None
    api_key = request.headers.get("X-API-Key", "")
    if api_key and not api_key.startswith("USER_SOS_"):  # USER_SOS_: SOS pages opened before version 3
        with db.cursor() as cur:
            device = _device(cur, api_key)
        if not device:
            return jsonify(error="Invalid API key."), 403
        user_id, source_id = device["user_id"], device["device_id"]
    elif g.user:
        user_id, source_id = g.user["id"], f"SOS-USER-{g.user['id']}"
    else:
        return jsonify(error="Please sign in."), 401

    if data.get("is_breadcrumb"):  # a position update from the SOS page
        info = sos.update_position(user_id, source_id, lat, lon)
    else:
        info = sos.start(user_id, source_id, lat, lon)
    if info is None:
        return jsonify(error="There is no active SOS."), 409
    return jsonify(status="success", sos_id=info["sos_id"])


@bp.post("/sos/<int:event_id>/acknowledge")
@api_login_required
def acknowledge(event_id):
    info = sos.acknowledge(g.user, event_id)
    if not info:
        return jsonify(error="This SOS is not open."), 404
    return jsonify(info)


@bp.post("/sos/<int:event_id>/resolve")
@api_login_required
def resolve(event_id):
    info = sos.resolve(g.user, event_id)
    if not info:
        return jsonify(error="This SOS is not open."), 404
    return jsonify(info)


@bp.post("/sos/cancel")
@api_login_required
def cancel():
    sos.resolve_own(g.user)
    return jsonify(status="resolved")
