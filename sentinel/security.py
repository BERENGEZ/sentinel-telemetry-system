import hashlib
import time
from collections import defaultdict
from functools import wraps

from flask import g, jsonify, redirect, request, session, url_for

from . import config, db


def is_admin_email(email):
    return bool(config.ADMIN_EMAIL) and email.lower() == config.ADMIN_EMAIL


def get_user(user_id):
    with db.cursor() as cur:
        cur.execute(
            """SELECT u.*, c.name AS circle_name, c.invite_code FROM users u
               LEFT JOIN circles c ON c.id = u.circle_id WHERE u.id = %s""", (user_id,))
        user = cur.fetchone()
    if user:
        user["is_admin"] = is_admin_email(user["email"])
        user["display_name"] = user["full_name"] or user["email"]
    return user


def password_mark(user):
    """Changes with the password, so changing it signs out other browsers."""
    return hashlib.sha256(user["password_hash"].encode()).hexdigest()[:16]


def session_user():
    """The signed-in user, re-read from the database so deleted accounts lose access at once."""
    if "user_id" not in session:
        return None
    user = get_user(session["user_id"])
    if not user or session.get("pw", password_mark(user)) != password_mark(user):
        return None
    return user


def load_user():
    g.user = None
    if request.endpoint == "static" or "user_id" not in session:
        return
    g.user = session_user()
    if g.user is None:
        session.clear()


def sign_in(user):
    session.clear()
    session["user_id"] = user["id"]
    session["pw"] = password_mark(user)
    g.user = user


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            return redirect(url_for("auth.login"))
        return view(*args, **kwargs)
    return wrapped


def api_login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            return jsonify(error="Please sign in."), 401
        return view(*args, **kwargs)
    return wrapped


def admin_required(view):
    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        if not g.user["is_admin"]:
            return redirect(url_for("main.dashboard"))
        return view(*args, **kwargs)
    return wrapped


def client_ip():
    # The app is only reachable through the Cloudflare tunnel, which sets this header.
    return request.headers.get("CF-Connecting-IP", request.remote_addr)


class RateLimiter:
    """Counts attempts in memory. Enough because the app runs as a single worker."""

    def __init__(self, limit, seconds):
        self.limit, self.seconds = limit, seconds
        self.hits = defaultdict(list)

    def _recent(self, key):
        cutoff = time.time() - self.seconds
        if len(self.hits) > 10000:
            self.hits = defaultdict(list, {k: v for k, v in self.hits.items() if v[-1] > cutoff})
        recent = [t for t in self.hits.get(key, ()) if t > cutoff]
        if recent:
            self.hits[key] = recent
        else:
            self.hits.pop(key, None)
        return recent

    def blocked(self, key):
        return len(self._recent(key)) >= self.limit

    def hit(self, key):
        self._recent(key)
        self.hits[key].append(time.time())

    def clear(self, key):
        self.hits.pop(key, None)


login_by_account = RateLimiter(5, 15 * 60)   # keyed on (email, ip)
login_by_ip = RateLimiter(20, 15 * 60)
signup_by_ip = RateLimiter(10, 60 * 60)
invite_by_ip = RateLimiter(10, 15 * 60)
