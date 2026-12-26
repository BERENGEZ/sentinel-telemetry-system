from flask import Blueprint, flash, g, redirect, render_template, url_for

from .. import db, sos
from ..security import login_required

bp = Blueprint("sos", __name__)


@bp.get("/sos")
@login_required
def page():
    with db.cursor() as cur:
        history = sos.history(cur, g.user)
        open_events = sos.list_open(cur, g.user)
    mine = None
    for event in open_events:
        if event["user_id"] == g.user["id"]:
            mine = sos.describe(event)
            break
    return render_template("sos.html", section="sos", history=history, mine=mine)


@bp.post("/sos/<int:event_id>/resolve")
@login_required
def resolve(event_id):
    if sos.resolve(g.user, event_id):
        flash("The SOS is resolved.")
    else:
        flash("That SOS is already resolved.", "error")
    return redirect(url_for("sos.page"))
