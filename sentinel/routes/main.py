from flask import Blueprint, g, jsonify, redirect, render_template, url_for

from .. import db
from ..security import login_required

bp = Blueprint("main", __name__)


@bp.get("/")
def index():
    if g.user:
        return redirect(url_for("main.dashboard"))
    return render_template("landing.html")


@bp.get("/dashboard")
@login_required
def dashboard():
    return render_template("map.html", section="map")


@bp.get("/healthz")
def healthz():
    with db.cursor() as cur:
        cur.execute("SELECT 1")
    return jsonify(status="ok")
