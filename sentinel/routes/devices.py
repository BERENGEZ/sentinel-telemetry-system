import secrets
import uuid

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import db, devices
from ..realtime import notify
from ..security import login_required

bp = Blueprint("devices", __name__)

PLATFORMS = ("windows", "linux", "mobile")


def _clean_name():
    return request.form.get("device_name", "").strip()[:100]


@bp.get("/devices")
@login_required
def page():
    with db.cursor() as cur:
        rows = devices.owned_by(cur, g.user["id"])
    return render_template("devices.html", section="devices", devices=rows)


@bp.route("/enroll", methods=["GET", "POST"])
@login_required
def enroll():
    if request.method == "GET":
        return render_template("enroll.html", section="devices")
    name = _clean_name()
    if not name:
        flash("Please give the device a name.", "error")
        return redirect(url_for("devices.enroll"))
    device_id = "DEV-" + uuid.uuid4().hex[:8].upper()
    with db.cursor() as cur:
        cur.execute("INSERT INTO devices (device_id, user_id, device_name, api_key) VALUES (%s, %s, %s, %s)",
                    (device_id, g.user["id"], name, "sk_sentinel_" + secrets.token_hex(16)))
    return redirect(url_for("devices.setup", device_id=device_id, platform=request.form.get("platform")))


@bp.get("/devices/<device_id>/setup")
@login_required
def setup(device_id):
    with db.cursor() as cur:
        cur.execute("SELECT * FROM devices WHERE device_id = %s AND user_id = %s", (device_id, g.user["id"]))
        device = cur.fetchone()
    if not device:
        abort(404)
    platform = request.args.get("platform")
    return render_template("device_setup.html", section="devices", device=device,
                           platform=platform if platform in PLATFORMS else "windows")


@bp.post("/devices/<device_id>/rename")
@login_required
def rename(device_id):
    name = _clean_name()
    if name:
        with db.cursor() as cur:
            cur.execute("UPDATE devices SET device_name = %s WHERE device_id = %s AND user_id = %s",
                        (name, device_id, g.user["id"]))
        notify("devices_changed", {}, g.user["id"], g.user["circle_id"])
        flash("Device renamed.")
    return redirect(url_for("devices.page"))


@bp.post("/devices/<device_id>/remove")
@login_required
def remove(device_id):
    with db.cursor() as cur:
        cur.execute("DELETE FROM devices WHERE device_id = %s AND user_id = %s RETURNING device_name",
                    (device_id, g.user["id"]))
        removed = cur.fetchone()
    if removed:
        notify("devices_changed", {}, g.user["id"], g.user["circle_id"])
        flash(f"{removed['device_name']} was removed.")
    return redirect(url_for("devices.page"))


@bp.post("/devices/<device_id>/lost")
@login_required
def set_lost(device_id):
    """Mark as lost or found. Lost devices report every minute; this does not raise an SOS."""
    lost = request.form.get("lost") == "1"
    with db.cursor() as cur:
        cur.execute(
            """UPDATE devices d SET lost_mode = %s FROM users u
               WHERE d.device_id = %s AND u.id = d.user_id AND (%s OR d.user_id = %s OR u.circle_id = %s)
               RETURNING d.device_name, d.user_id, u.circle_id""",
            (lost, device_id, g.user["is_admin"], g.user["id"], g.user["circle_id"]))
        device = cur.fetchone()
    if not device:
        abort(404)
    notify("devices_changed", {}, device["user_id"], device["circle_id"])
    flash(f"{device['device_name']} is marked as {'lost' if lost else 'found'}.")
    return redirect(url_for("main.dashboard" if request.form.get("from") == "map" else "devices.page"))
