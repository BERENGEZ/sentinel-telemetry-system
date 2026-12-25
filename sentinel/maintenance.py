import time

from flask import g, render_template, request

from . import config, db

_cache = {"active": config.MAINTENANCE_DEFAULT, "checked": 0}

# SOS and device reporting keep working during maintenance.
ALWAYS_OPEN = ("/api/", "/sos", "/static/", "/login", "/logout", "/healthz")


def active():
    if time.time() - _cache["checked"] > 30:
        with db.cursor() as cur:
            cur.execute("SELECT value FROM system_settings WHERE key = 'maintenance_mode'")
            row = cur.fetchone()
        _cache.update(active=row["value"] == "true" if row else config.MAINTENANCE_DEFAULT, checked=time.time())
    return _cache["active"]


def set_active(value):
    with db.cursor() as cur:
        cur.execute(
            """INSERT INTO system_settings (key, value) VALUES ('maintenance_mode', %s)
               ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value""", ("true" if value else "false",))
    _cache.update(active=value, checked=time.time())


def gate():
    if request.path.startswith(ALWAYS_OPEN) or (g.user and g.user["is_admin"]):
        return None
    if active():
        return render_template("maintenance.html"), 503
