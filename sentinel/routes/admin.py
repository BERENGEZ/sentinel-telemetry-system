from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .. import db, devices, maintenance
from ..realtime import disconnect_user
from ..security import admin_required, get_user, is_admin_email

bp = Blueprint("admin", __name__, url_prefix="/admin")


@bp.get("")
@admin_required
def page():
    with db.cursor() as cur:
        cur.execute("""SELECT u.*, c.name AS circle_name,
                              (SELECT COUNT(*) FROM devices d WHERE d.user_id = u.id) AS device_count
                       FROM users u LEFT JOIN circles c ON c.id = u.circle_id ORDER BY u.created_at DESC""")
        users = cur.fetchall()
        all_devices = devices.all_devices(cur)
    for row in users:
        row["is_admin"] = is_admin_email(row["email"])
    return render_template("admin.html", section="admin", users=users, devices=all_devices,
                           maintenance_active=maintenance.active())


@bp.get("/user/<int:user_id>")
@admin_required
def user_detail(user_id):
    account = get_user(user_id)
    if not account:
        abort(404)
    with db.cursor() as cur:
        owned = devices.owned_by(cur, user_id)
        cur.execute("SELECT * FROM sos_events WHERE user_id = %s ORDER BY timestamp DESC LIMIT 25", (user_id,))
        history = cur.fetchall()
    return render_template("admin_user.html", section="admin", account=account, devices=owned, history=history)


@bp.post("/maintenance")
@admin_required
def set_maintenance():
    active = request.form.get("active") == "1"
    maintenance.set_active(active)
    flash(f"Maintenance mode is {'on' if active else 'off'}.")
    return redirect(url_for("admin.page"))


@bp.post("/user/<int:user_id>/delete")
@admin_required
def delete_user(user_id):
    account = get_user(user_id)
    if not account:
        abort(404)
    if account["is_admin"]:
        flash("The administrator account cannot be deleted.", "error")
        return redirect(url_for("admin.page"))
    with db.cursor() as cur:
        cur.execute("DELETE FROM users WHERE id = %s", (user_id,))
    disconnect_user(user_id)
    flash(f"{account['display_name']} was deleted.")
    return redirect(url_for("admin.page"))


@bp.post("/device/<device_id>/delete")
@admin_required
def delete_device(device_id):
    with db.cursor() as cur:
        cur.execute("DELETE FROM devices WHERE device_id = %s RETURNING device_name", (device_id,))
        removed = cur.fetchone()
    if removed:
        flash(f"{removed['device_name']} was removed.")
    return redirect(url_for("admin.page"))
