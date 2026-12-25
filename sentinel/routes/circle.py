import secrets

from flask import Blueprint, flash, g, redirect, render_template, request, session, url_for

from .. import db
from ..realtime import change_circle
from ..security import client_ip, invite_by_ip, login_required

bp = Blueprint("circle", __name__)

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _find(code):
    """Look up an invite code. Wrong codes count towards a limit so they cannot be guessed."""
    if invite_by_ip.blocked(client_ip()):
        return None
    with db.cursor() as cur:
        cur.execute("SELECT id, name, invite_code FROM circles WHERE UPPER(invite_code) = %s", (code.strip().upper(),))
        circle = cur.fetchone()
    if not circle:
        invite_by_ip.hit(client_ip())
    return circle


def _move_to(circle_id):
    with db.cursor() as cur:
        cur.execute("UPDATE users SET circle_id = %s WHERE id = %s", (circle_id, g.user["id"]))
    change_circle(g.user["id"], g.user["circle_id"], circle_id)


@bp.get("/circle")
@login_required
def page():
    members = []
    if g.user["circle_id"]:
        with db.cursor() as cur:
            cur.execute("SELECT id, prefix, full_name, email, phone_number FROM users WHERE circle_id = %s "
                        "ORDER BY full_name", (g.user["circle_id"],))
            members = cur.fetchall()
    return render_template("circle.html", section="circle", members=members)


@bp.post("/circle/create")
@login_required
def create():
    name = request.form.get("circle_name", "").strip()[:120]
    if not name:
        flash("Please give the circle a name.", "error")
        return redirect(url_for("circle.page"))
    code = "CARE-" + "".join(secrets.choice(CODE_ALPHABET) for _ in range(10))
    with db.cursor() as cur:
        cur.execute("INSERT INTO circles (name, invite_code, created_by) VALUES (%s, %s, %s) RETURNING id",
                    (name, code, g.user["id"]))
        circle_id = cur.fetchone()["id"]
    _move_to(circle_id)
    flash(f"{name} is ready. Share the invite link with your family.")
    return redirect(url_for("circle.page"))


@bp.post("/circle/join")
@login_required
def join():
    circle = _find(request.form.get("invite_code", ""))
    if not circle:
        flash("That invite code is not valid.", "error")
        return redirect(url_for("circle.page"))
    if not request.form.get("confirmed"):
        return redirect(url_for("circle.invite", code=circle["invite_code"]))
    _move_to(circle["id"])
    flash(f"You joined {circle['name']}.")
    return redirect(url_for("circle.page"))


@bp.post("/circle/leave")
@login_required
def leave():
    _move_to(None)
    flash("You left the circle. Its members no longer see your devices.")
    return redirect(url_for("circle.page"))


@bp.get("/invite/<code>")
def invite(code):
    if not g.user:
        session["invite"] = code[:20]  # picked up again after signing in or registering
        flash("Sign in or create an account to accept your invitation.")
        return redirect(url_for("auth.register"))
    session.pop("invite", None)
    circle = _find(code)
    if not circle:
        flash("That invite link is not valid.", "error")
        return redirect(url_for("circle.page"))
    if circle["id"] == g.user["circle_id"]:
        return redirect(url_for("circle.page"))
    return render_template("circle_invite.html", section="circle", circle=circle)
