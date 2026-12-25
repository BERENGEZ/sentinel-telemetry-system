"""Tests need an empty Postgres database. Never point them at the live one."""
import eventlet

eventlet.monkey_patch()

import os  # noqa: E402

os.environ.update(FLASK_SECRET_KEY="test", ADMIN_EMAIL="admin@example.com", ADMIN_PASS="admin-password",
                  PUBLIC_URL="https://localhost", DISCORD_WEBHOOK_URL="")
assert os.environ.get("POSTGRES_DB", "").endswith("_test"), "POSTGRES_DB must end in _test"

import pytest  # noqa: E402

from sentinel import alerts, create_app, db, maintenance, security  # noqa: E402
from sentinel.extensions import socketio  # noqa: E402

application = create_app(start_tasks=False)
application.config["WTF_CSRF_ENABLED"] = False


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    with db.cursor() as cur:
        cur.execute("TRUNCATE telemetry, sos_events, devices, users, circles, system_settings RESTART IDENTITY CASCADE")
    db.init_schema()
    maintenance._cache["checked"] = 0
    for limiter in (security.login_by_account, security.login_by_ip, security.signup_by_ip, security.invite_by_ip):
        limiter.hits.clear()


@pytest.fixture
def sent(monkeypatch):
    messages = []
    monkeypatch.setattr(alerts, "send_later", messages.append)
    return messages


@pytest.fixture(autouse=True)
def _no_discord(sent):
    pass


class Person:
    def __init__(self, email=None, password="password1"):
        self.http = application.test_client()
        self.email, self.password = email, password

    def get(self, url, **kw):
        return self.http.get(url, base_url="https://localhost", **kw)

    def post(self, url, data=None, **kw):
        return self.http.post(url, data=data, base_url="https://localhost", **kw)

    def register(self, name):
        return self.post("/register", dict(prefix="Ms.", full_name=name, email=self.email, phone_number="1",
                                           place_of_stay="Rome", password=self.password, confirm_password=self.password))

    def login(self, password=None):
        return self.post("/login", dict(email=self.email, password=password or self.password))

    def state(self):
        return self.get("/api/state").json

    def live(self):
        return socketio.test_client(application, flask_test_client=self.http,
                                    headers={"Host": "localhost", "X-Forwarded-Proto": "https"})


@pytest.fixture
def anyone():
    return Person()


@pytest.fixture
def person():
    def make(name):
        p = Person(f"{name.lower()}@example.com")
        assert p.register(name).status_code == 302
        p.id = row("SELECT id FROM users WHERE email = %s", p.email)["id"]
        return p
    return make


@pytest.fixture
def admin():
    p = Person("admin@example.com", "admin-password")
    assert p.login().status_code == 302
    return p


def row(sql, *params):
    with db.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()


def run(sql, *params):
    with db.cursor() as cur:
        cur.execute(sql, params)


def invite_code(circle):
    return row("SELECT invite_code FROM circles WHERE name = %s", circle)["invite_code"]


@pytest.fixture
def family(person):
    """Ana and Ben share a circle; Cid is a stranger."""
    ana, ben, cid = person("Ana"), person("Ben"), person("Cid")
    ana.post("/circle/create", dict(circle_name="Family"))
    ben.post("/circle/join", dict(invite_code=invite_code("Family"), confirmed="1"))
    return ana, ben, cid


def add_device(owner, name="Laptop"):
    owner.post("/enroll", dict(device_name=name, platform="linux"))
    return row("SELECT * FROM devices WHERE device_name = %s", name)


def beat(client, device, **data):
    return client.post("/api/heartbeat", json=data, headers={"X-API-Key": device["api_key"]})
