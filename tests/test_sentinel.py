import pytest

from sentinel import alerts, config, tasks

from .conftest import Person, add_device, beat, invite_code, row, run


def sos(p, **data):
    return p.post("/api/sos", json=data)


# --- Pages ---

def test_every_page_renders(family, admin):
    ana, ben, _ = family
    device = add_device(ana)
    beat(ana, device, latitude=1.5, longitude=2.5, battery_level=80)
    sos(ana, latitude=1, longitude=2)
    admin.post("/api/sos/1/acknowledge")
    for url in ("/dashboard", "/devices", "/enroll", "/circle", "/sos", "/settings",
                f"/devices/{device['device_id']}/setup?platform=linux"):
        assert ana.get(url).status_code == 200, url
    for url in ("/admin", f"/admin/user/{ana.id}", "/dashboard", "/circle", "/sos", "/settings"):
        assert admin.get(url).status_code == 200, url
    for url in ("/", "/login", "/register", "/healthz"):
        assert Person().get(url).status_code == 200, url
    setup = ana.get(f"/devices/{device['device_id']}/setup").text
    assert f'$API_KEY = "{device["api_key"]}"' in setup  # Windows script
    assert f'X-API-Key: {device["api_key"]}' in setup  # Linux script
    assert setup.count("https://localhost/api/heartbeat") == 3


def test_signed_out_visitors_are_sent_to_login(anyone):
    for url in ("/dashboard", "/devices", "/circle", "/sos", "/settings", "/admin"):
        assert anyone.get(url).location == "/login", url
    assert anyone.get("/api/state").status_code == 401


# --- Accounts ---

def test_login_is_blocked_after_repeated_failures(person):
    ana = person("Ana")
    ana.http = Person().http
    for _ in range(5):
        assert ana.login("wrong").status_code == 401
    assert ana.login().status_code == 429


def test_nobody_can_register_the_admin_email():
    run("DELETE FROM users")
    p = Person("ADMIN@example.com")
    assert p.register("Eve").status_code == 400
    assert p.get("/admin").location == "/login"


def test_changing_password_signs_out_other_browsers(person):
    ana = person("Ana")
    other = Person(ana.email)
    other.login()
    ana.post("/settings/password", dict(current_password="password1", new_password="password2",
                                        confirm_password="password2"))
    assert ana.get("/devices").status_code == 200
    assert other.get("/devices").location == "/login"
    assert Person(ana.email, "password2").login().status_code == 302


def test_deleted_account_loses_access(person, admin):
    ana = person("Ana")
    admin.post(f"/admin/user/{ana.id}/delete")
    assert ana.get("/devices").location == "/login"


def test_delete_account_needs_the_password(person):
    ana = person("Ana")
    ana.post("/account/delete", dict(current_password="wrong"))
    assert row("SELECT 1 FROM users WHERE id = %s", ana.id)
    ana.post("/account/delete", dict(current_password="password1"))
    assert not row("SELECT 1 FROM users WHERE id = %s", ana.id)


def test_admin_pages_are_admin_only(person):
    ana, ben = person("Ana"), person("Ben")
    assert ana.get("/admin").location == "/dashboard"
    ana.post(f"/admin/user/{ben.id}/delete")
    ana.post("/admin/maintenance", dict(active="1"))
    assert row("SELECT 1 FROM users WHERE id = %s", ben.id)
    assert ben.get("/devices").status_code == 200


# --- Circles ---

def test_invited_newcomer_ends_up_in_the_circle(person):
    person("Ana").post("/circle/create", dict(circle_name="Family"))
    code = invite_code("Family")
    dan = Person("dan@example.com")
    assert dan.get(f"/invite/{code}").location == "/register"
    assert dan.register("Dan").location == f"/invite/{code}"
    assert "Join Family?" in dan.get(f"/invite/{code}").text
    dan.post("/circle/join", dict(invite_code=code, confirmed="1"))
    assert row("SELECT circle_id FROM users WHERE email = %s", dan.email)["circle_id"] == 1


def test_invite_codes_cannot_be_guessed(family):
    _, _, cid = family
    for _ in range(10):
        cid.post("/circle/join", dict(invite_code="CARE-NOPE", confirmed="1"))
    cid.post("/circle/join", dict(invite_code=invite_code("Family"), confirmed="1"))
    assert row("SELECT circle_id FROM users WHERE id = %s", cid.id)["circle_id"] is None


def test_leaving_a_circle_stops_its_live_updates(family):
    ana, ben, _ = family
    tabs = [ben.live(), ben.live()]
    ben.post("/circle/leave")
    sos(ana)
    assert [t.get_received() for t in tabs] == [[], []]


# --- Devices ---

def test_devices_are_visible_to_owner_and_circle_only(family, admin):
    ana, ben, cid = family
    beat(ana, add_device(ana), latitude=1.5, longitude=2.5, battery_level=0)
    mine, circle = ana.state()["devices"][0], ben.state()["devices"][0]
    assert mine["mine"] and not mine["circle"] and mine["battery"] == 0 and mine["status"] == "online"
    assert circle["circle"] and not circle["mine"]
    assert cid.state()["devices"] == []
    assert len(admin.state()["devices"]) == 1


def test_only_the_owner_can_manage_a_device(family):
    ana, ben, cid = family
    device_id = add_device(ana)["device_id"]
    for other in (ben, cid):
        assert other.get(f"/devices/{device_id}/setup").status_code == 404
        other.post(f"/devices/{device_id}/rename", dict(device_name="Hacked"))
        other.post(f"/devices/{device_id}/remove")
    assert cid.post(f"/devices/{device_id}/lost", dict(lost="1")).status_code == 404
    assert row("SELECT device_name FROM devices")["device_name"] == "Laptop"
    ana.post(f"/devices/{device_id}/rename", dict(device_name="Desk"))
    assert row("SELECT device_name FROM devices")["device_name"] == "Desk"
    ana.post(f"/devices/{device_id}/remove")
    assert not row("SELECT 1 FROM devices")


def test_marking_lost_is_not_an_sos(family, sent):
    ana, ben, _ = family
    device = add_device(ana)
    ben.post(f"/devices/{device['device_id']}/lost", dict(lost="1"))
    assert ana.state()["devices"][0]["lost"] and ana.state()["sos"] == [] and sent == []
    assert beat(ana, device).json["interval_seconds"] == 60
    ana.post(f"/devices/{device['device_id']}/lost", dict(lost="0"))
    assert beat(ana, device).json["interval_seconds"] == 300


def test_failed_fix_keeps_the_last_known_position(person):
    ana = person("Ana")
    device = add_device(ana)
    beat(ana, device, latitude=1.5, longitude=2.5)
    beat(ana, device, latitude=0, longitude=0)
    shown = ana.state()["devices"][0]
    assert (shown["latitude"], shown["longitude"]) == (1.5, 2.5)
    assert shown["trail"] == [[1.5, 2.5]]


def test_heartbeat_validation(person):
    ana = person("Ana")
    device = add_device(ana)
    assert beat(ana, device, latitude=91, longitude=0).status_code == 400
    assert beat(ana, device, latitude="NaN", longitude=0).status_code == 400
    assert beat(ana, dict(api_key="wrong"), latitude=1, longitude=1).status_code == 403
    assert ana.post("/api/heartbeat", json={}).status_code == 401


def test_low_battery_is_reported_once(person, sent):
    ana = person("Ana")
    device = add_device(ana)
    for level in (50, 14, 13):
        beat(ana, device, battery_level=level)
    assert len(sent) == 1 and "14%" in sent[0]


def test_circle_gets_live_device_updates_once_per_tab(family):
    ana, ben, cid = family
    device = add_device(ana)
    owner, tab, stranger = ana.live(), ben.live(), cid.live()
    beat(ana, device, latitude=1, longitude=2)
    assert len(owner.get_received()) == 1
    assert len(tab.get_received()) == 1
    assert stranger.get_received() == []


# --- SOS ---

def test_sos_goes_out_without_a_location(family, sent):
    ana, ben, cid = family
    tab = ben.live()
    assert sos(ana).status_code == 200
    assert [m["name"] for m in tab.get_received()] == ["sos_alert"]
    assert ben.state()["sos"][0]["latitude"] is None
    assert cid.state()["sos"] == []
    sos(ana, latitude=1, longitude=2, is_breadcrumb=True)
    assert ben.state()["sos"][0]["latitude"] == 1
    assert len(sent) == 2 and "SOS location" in sent[1]


@pytest.mark.parametrize("body", [dict(latitude=999, longitude="x"), dict(latitude=None)])
def test_bad_coordinates_never_block_an_sos(person, body):
    assert sos(person("Ana"), **body).status_code == 200


def test_losing_gps_keeps_the_last_sos_position(person):
    ana = person("Ana")
    sos(ana, latitude=1, longitude=2)
    sos(ana, is_breadcrumb=True)
    assert ana.state()["sos"][0]["latitude"] == 1


def test_late_update_does_not_reopen_a_resolved_sos(person):
    ana = person("Ana")
    sos(ana, latitude=1, longitude=2)
    ana.post("/api/sos/cancel")
    assert sos(ana, latitude=1, longitude=2, is_breadcrumb=True).status_code == 409
    assert ana.state()["sos"] == []


def test_pressing_twice_keeps_one_sos(person):
    ana = person("Ana")
    assert sos(ana).json["sos_id"] == sos(ana).json["sos_id"]


def test_acknowledge_and_resolve(family):
    ana, ben, cid = family
    event = sos(ana).json["sos_id"]
    assert ana.post(f"/api/sos/{event}/acknowledge").status_code == 404
    assert cid.post(f"/api/sos/{event}/acknowledge").status_code == 404
    assert cid.post(f"/api/sos/{event}/resolve").status_code == 404
    assert ben.post(f"/api/sos/{event}/acknowledge").json["acknowledged_by"] == "Ben"
    assert ana.state()["sos"][0]["status"] == "acknowledged"
    assert ben.post(f"/api/sos/{event}/resolve").status_code == 200
    assert ana.state()["sos"] == []


def test_resolving_one_sos_leaves_the_other_open(family):
    ana, ben, _ = family
    sos(ana)
    second = sos(ben).json["sos_id"]
    ana.post("/api/sos/cancel")
    assert [e["sos_id"] for e in ana.state()["sos"]] == [second]


def test_device_can_raise_an_sos(family):
    ana, ben, _ = family
    device = add_device(ana)
    headers = {"X-API-Key": device["api_key"]}
    assert ana.post("/api/sos", json={}, headers=headers).status_code == 200
    assert ben.state()["sos"][0]["device_name"] == "Laptop"
    assert beat(ana, device).json["interval_seconds"] == 60
    assert Person().post("/api/sos", json={}).status_code == 401
    assert Person().post("/api/sos", json={}, headers={"X-API-Key": "USER_SOS_1"}).status_code == 401


# --- Maintenance and background jobs ---

def test_sos_works_during_maintenance(person, admin):
    ana = person("Ana")
    admin.post("/admin/maintenance", dict(active="1"))
    assert ana.get("/dashboard").status_code == 503
    assert ana.get("/sos").status_code == 200
    assert sos(ana).status_code == 200
    assert admin.get("/dashboard").status_code == 200
    assert Person(ana.email).login().location == "/sos"


def test_offline_alert_is_retried_until_it_is_sent(person, monkeypatch):
    ana = person("Ana")
    beat(ana, add_device(ana))
    run("UPDATE telemetry SET timestamp = timestamp - INTERVAL '20 minutes'")
    results, attempts = iter([False, True]), []
    monkeypatch.setattr(alerts, "send", lambda m: attempts.append(m) or next(results))
    for _ in range(3):
        tasks.check_offline_devices()
    assert len(attempts) == 2


def test_unreachable_webhook_reports_failure(monkeypatch):
    monkeypatch.setattr(config, "DISCORD_WEBHOOK_URL", "http://127.0.0.1:9/")
    assert alerts.send("test") is False


def test_restart_does_not_delete_devices(person):
    from sentinel import db
    add_device(person("Ana"), "My Web Terminal")
    db.init_schema()
    assert row("SELECT 1 FROM devices")


def test_forms_need_a_csrf_token(person):
    from .conftest import application
    ana = person("Ana")
    application.config["WTF_CSRF_ENABLED"] = True
    try:
        assert ana.post("/circle/create", dict(circle_name="X")).status_code == 400
    finally:
        application.config["WTF_CSRF_ENABLED"] = False
