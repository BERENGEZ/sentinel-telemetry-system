from flask import Blueprint, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .. import config, db
from ..realtime import disconnect_user
from ..security import get_user, login_required, sign_in
from .auth import PREFIXES

bp = Blueprint("settings", __name__)


def _password_ok():
    return check_password_hash(g.user["password_hash"], request.form.get("current_password", ""))


@bp.get("/settings")
@login_required
def page():
    return render_template("settings.html", section="settings", prefixes=PREFIXES,
                           min_password=config.MIN_PASSWORD_LENGTH)


@bp.post("/settings/profile")
@login_required
def profile():
    # The email is deliberately not editable: it decides who the administrator is.
    name = request.form.get("full_name", "").strip()[:255]
    prefix = request.form.get("prefix")
    if not name:
        flash("Please enter your name.", "error")
        return redirect(url_for("settings.page"))
    with db.cursor() as cur:
        cur.execute("UPDATE users SET prefix = %s, full_name = %s, phone_number = %s, place_of_stay = %s WHERE id = %s",
                    (prefix if prefix in PREFIXES else None, name, request.form.get("phone_number", "").strip()[:50],
                     request.form.get("place_of_stay", "").strip()[:255], g.user["id"]))
    flash("Profile saved.")
    return redirect(url_for("settings.page"))


@bp.post("/settings/password")
@login_required
def password():
    new = request.form.get("new_password", "")
    if not _password_ok():
        flash("Your current password is not correct.", "error")
    elif len(new) < config.MIN_PASSWORD_LENGTH:
        flash(f"Use a password of at least {config.MIN_PASSWORD_LENGTH} characters.", "error")
    elif new != request.form.get("confirm_password"):
        flash("The new passwords do not match.", "error")
    else:
        with db.cursor() as cur:
            cur.execute("UPDATE users SET password_hash = %s WHERE id = %s",
                        (generate_password_hash(new), g.user["id"]))
        sign_in(get_user(g.user["id"]))
        flash("Password changed. Other browsers have been signed out.")
    return redirect(url_for("settings.page"))


@bp.post("/account/delete")
@login_required
def delete_account():
    if g.user["is_admin"]:
        flash("The administrator account cannot be deleted here.", "error")
    elif not _password_ok():
        flash("That password is not correct, so nothing was deleted.", "error")
    else:
        with db.cursor() as cur:
            cur.execute("DELETE FROM users WHERE id = %s", (g.user["id"],))
        disconnect_user(g.user["id"])
        session.clear()
        flash("Your account and its data were deleted.")
        return redirect(url_for("auth.login"))
    return redirect(url_for("settings.page"))
