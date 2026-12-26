import time
from pathlib import Path

from flask import Flask, g, request

from . import config, db, maintenance, realtime, tasks
from .extensions import csrf, socketio
from .security import load_user
from .util import iso

ROOT = Path(__file__).resolve().parent.parent
STARTED = int(time.time())


def create_app(start_tasks=True):
    config.validate()
    app = Flask(__name__, template_folder=ROOT / "templates", static_folder=ROOT / "static")
    app.secret_key = config.FLASK_SECRET_KEY
    app.config.update(
        SESSION_COOKIE_SECURE=True,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        MAX_CONTENT_LENGTH=1024 * 1024,
    )
    csrf.init_app(app)
    socketio.init_app(app, cors_allowed_origins=config.ALLOWED_ORIGINS, async_mode="eventlet")

    # load_user must run first: the maintenance check needs to know who is an admin.
    app.before_request(load_user)
    app.before_request(maintenance.gate)

    from .routes import admin, api, auth, circle, devices, main, settings, sos
    for module in (main, auth, devices, circle, sos, settings, admin, api):
        app.register_blueprint(module.bp)

    app.jinja_env.filters["iso"] = iso

    @app.context_processor
    def template_globals():
        return {"user": g.get("user"), "public_url": config.PUBLIC_URL}

    @app.url_defaults
    def static_version(endpoint, values):
        """Add ?v= to static files, so browsers fetch them again after an update."""
        if endpoint == "static":
            values["v"] = STARTED

    @app.after_request
    def no_cache(response):
        if request.endpoint != "static":
            response.headers["Cache-Control"] = "no-store"
        return response

    db.init_schema()
    realtime.register()
    if start_tasks:
        tasks.start()
    return app
