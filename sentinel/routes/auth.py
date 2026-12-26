from flask import Blueprint, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .. import config, db, maintenance
from ..security import (client_ip, get_user, is_admin_email, login_by_account, login_by_ip, sign_in, signup_by_ip)

bp = Blueprint("auth", __name__)

PREFIXES = ("Mr.", "Mrs.", "Ms.", "Dr.", "Eng.")
EMAIL_TAKEN = "There is already an account with this email."


def _finish(user):
    """Sign in, then go back to a pending circle invitation if there is one."""
    invite = session.get("invite")
    sign_in(user)
    if invite:
        return redirect(url_for("circle.invite", code=invite))
    return redirect(url_for("main.dashboard"))


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        if g.user:
            return redirect(url_for("main.dashboard"))
        return render_template("login.html")

    email = request.form.get("email", "").strip().lower()
    ip = client_ip()
    if login_by_account.blocked((email, ip)) or login_by_ip.blocked(ip):
        return render_template("login.html", email=email,
                               error="Too many attempts. Please wait 15 minutes and try again."), 429
    with db.cursor() as cur:
        cur.execute("SELECT id, password_hash FROM users WHERE email = %s", (email,))
        row = cur.fetchone()
    if not row or not check_password_hash(row["password_hash"], request.form.get("password", "")):
        login_by_account.hit((email, ip))
        login_by_ip.hit(ip)
        return render_template("login.html", email=email, error="Wrong email or password."), 401

    login_by_account.clear((email, ip))
    if maintenance.active() and not is_admin_email(email):
        # Still sign in: the SOS page stays available during maintenance.
        sign_in(get_user(row["id"]))
        return redirect(url_for("sos.page"))
    return _finish(get_user(row["id"]))


def _registration_error(form, password):
    if signup_by_ip.blocked(client_ip()):
        return "Too many new accounts from this network. Please try again later."
    if "@" not in form["email"] or not form["full_name"]:
        return "Please enter your name and a valid email address."
    if len(password) < config.MIN_PASSWORD_LENGTH:
        return f"Use a password of at least {config.MIN_PASSWORD_LENGTH} characters."
    if password != request.form.get("confirm_password"):
        return "The passwords do not match."
    if len(form["phone_number"]) > 50 or any(len(value) > 255 for value in form.values()):
        return "One of the fields is too long."
    if is_admin_email(form["email"]):
        return EMAIL_TAKEN
    return None


def _create_user(form, password):
    """Returns the new user's id, or None if the email is already in use."""
    prefix = form["prefix"] if form["prefix"] in PREFIXES else None
    with db.cursor() as cur:
        cur.execute(
            """INSERT INTO users (prefix, full_name, email, phone_number, place_of_stay, password_hash)
               VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (email) DO NOTHING RETURNING id""",
            (prefix, form["full_name"], form["email"], form["phone_number"], form["place_of_stay"],
             generate_password_hash(password)))
        row = cur.fetchone()
    return row["id"] if row else None


@bp.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "GET":
        if g.user:
            return redirect(url_for("main.dashboard"))
        return render_template("register.html", prefixes=PREFIXES, form={})

    form = {}
    for field in ("prefix", "full_name", "email", "phone_number", "place_of_stay"):
        form[field] = request.form.get(field, "").strip()
    form["email"] = form["email"].lower()
    password = request.form.get("password", "")

    error = _registration_error(form, password)
    if not error:
        user_id = _create_user(form, password)
        if not user_id:
            error = EMAIL_TAKEN
    if error:
        return render_template("register.html", prefixes=PREFIXES, form=form, error=error), 400

    signup_by_ip.hit(client_ip())
    flash("Welcome to Sentinel! Add your first device to see it on the map.")
    return _finish(get_user(user_id))


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("main.index"))
