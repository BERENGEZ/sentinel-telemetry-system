from flask import Blueprint, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .. import config, db, maintenance
from ..security import (client_ip, get_user, is_admin_email, login_by_account, login_by_ip, sign_in, signup_by_ip)

bp = Blueprint("auth", __name__)

PREFIXES = ("Mr.", "Mrs.", "Ms.", "Dr.", "Eng.")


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
        return redirect(url_for("main.dashboard")) if g.user else render_template("login.html")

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


@bp.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "GET":
        return redirect(url_for("main.dashboard")) if g.user else render_template(
            "register.html", prefixes=PREFIXES, form={})

    form = {k: request.form.get(k, "").strip() for k in ("prefix", "full_name", "phone_number", "place_of_stay")}
    form["email"] = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    error = None
    if signup_by_ip.blocked(client_ip()):
        error = "Too many new accounts from this network. Please try again later."
    elif "@" not in form["email"] or not form["full_name"]:
        error = "Please enter your name and a valid email address."
    elif len(password) < config.MIN_PASSWORD_LENGTH:
        error = f"Use a password of at least {config.MIN_PASSWORD_LENGTH} characters."
    elif password != request.form.get("confirm_password"):
        error = "The passwords do not match."
    elif any(len(form[k]) > n for k, n in
             (("email", 255), ("full_name", 255), ("phone_number", 50), ("place_of_stay", 255))):
        error = "One of the fields is too long."
    user_id = None
    if not error and not is_admin_email(form["email"]):
        with db.cursor() as cur:
            cur.execute(
                """INSERT INTO users (prefix, full_name, email, phone_number, place_of_stay, password_hash)
                   VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (email) DO NOTHING RETURNING id""",
                (form["prefix"] if form["prefix"] in PREFIXES else None, form["full_name"], form["email"],
                 form["phone_number"], form["place_of_stay"], generate_password_hash(password)))
            row = cur.fetchone()
            user_id = row["id"] if row else None
    if not user_id:
        return render_template("register.html", prefixes=PREFIXES, form=form,
                               error=error or "There is already an account with this email."), 400
    signup_by_ip.hit(client_ip())
    flash("Welcome to Sentinel! Add your first device to see it on the map.")
    return _finish(get_user(user_id))


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("main.index"))
