import base64

import pytest

TOKEN = "TESTTOKEN1234567890"


def _register(client, **overrides):
    payload = {"label": "My Ring", "emoji": "💍", "pat": TOKEN, **overrides}
    return client.post("/api/rings", json=payload)


def test_healthz_and_security_headers(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    r = client.get("/")
    assert r.status_code == 200
    csp = r.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "unsafe-inline" not in csp.split("script-src")[1].split(";")[0]
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "onclick=" not in r.text
    assert "cdn.jsdelivr.net" not in r.text


def test_api_docs_disabled_by_default(client):
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_register_validates_input(client):
    assert _register(client, color_tag="javascript:alert(1)").status_code == 422
    assert _register(client, pat="bad token\r\nX-Injected: 1").status_code == 422
    assert _register(client, label="x" * 500).status_code == 422


def test_register_and_token_never_returned(client):
    from app.database import SessionLocal, RingDevice

    r = _register(client, label="  <img src=x onerror=alert(1)>‮  ")
    assert r.status_code == 200, r.text
    ring_id = r.json()["ring"]["id"]
    assert TOKEN not in r.text

    rings = client.get("/api/rings").json()["rings"]
    ring = next(x for x in rings if x["id"] == ring_id)
    assert "‮" not in ring["label"]  # bidi override stripped
    assert ring["hardware_type"] == "Oura Ring 4"
    assert TOKEN not in client.get("/api/rings").text

    db = SessionLocal()
    try:
        stored = db.get(RingDevice, ring_id).pat_token
    finally:
        db.close()
    assert stored.startswith("enc_v2:") and TOKEN not in stored


def test_delete_wipes_token(client):
    from app.database import SessionLocal, RingDevice

    ring_id = _register(client).json()["ring"]["id"]
    assert client.delete(f"/api/rings/{ring_id}").status_code == 200
    db = SessionLocal()
    try:
        assert db.get(RingDevice, ring_id).pat_token == ""
    finally:
        db.close()
    assert client.delete(f"/api/rings/{ring_id}").status_code == 404


def test_cross_origin_writes_blocked(client):
    r = client.post("/api/rings", json={"pat": TOKEN}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    ring_id = _register(client).json()["ring"]["id"]
    r = client.post(f"/api/rings/{ring_id}/backfill", headers={"Origin": "null"})
    assert r.status_code == 403
    r = client.put(f"/api/rings/{ring_id}", json={"label": "ok"}, headers={"Origin": "http://testserver"})
    assert r.status_code == 200


def test_backfill_cooldown(client):
    ring_id = _register(client).json()["ring"]["id"]
    # Registration just synced; an immediate manual sync is throttled.
    assert client.post(f"/api/rings/{ring_id}/backfill").status_code == 429


def test_update_target_days_and_color(client):
    ring_id = _register(client).json()["ring"]["id"]
    r = client.put(f"/api/rings/{ring_id}", json={"target_days": 6, "color_tag": "rose"})
    assert r.status_code == 200
    assert r.json()["ring"]["target_days"] == 6
    assert client.put(f"/api/rings/{ring_id}", json={"target_days": 500}).status_code == 422
    metrics = client.get(f"/api/battery/metrics?ring_id={ring_id}").json()
    assert metrics["target_days"] == 6
    # No readings yet: nothing is fabricated.
    assert metrics["battery_level"] is None


def test_custom_date_range_validation(client):
    assert client.get("/api/battery/history?start_date=2026-02-01&end_date=2026-01-01").status_code in (200, 422)
    _register(client)
    assert client.get("/api/battery/history?start_date=2026-02-01&end_date=2026-01-01").status_code == 422
    assert client.get("/api/battery/history?start_date=bogus&end_date=2026-01-01").status_code == 422
    assert client.get("/api/battery/history?start_date=2026-01-01&end_date=2026-01-31").status_code == 200


def test_basic_auth(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app import web_security

    monkeypatch.setenv("AUTH_PASSWORD", "s3cret-pass")
    monkeypatch.setenv("AUTH_MAX_FAILURES", "3")
    web_security._failed_logins._failures.clear()
    app = FastAPI()
    web_security.install(app)

    @app.get("/api/x")
    def x():
        return {"ok": True}

    @app.get("/healthz")
    def h():
        return {"status": "ok"}

    c = TestClient(app)
    assert c.get("/healthz").status_code == 200
    r = c.get("/api/x")
    assert r.status_code == 401 and "Basic" in r.headers["www-authenticate"]
    good = "Basic " + base64.b64encode(b"admin:s3cret-pass").decode()
    bad = "Basic " + base64.b64encode(b"admin:wrong").decode()
    assert c.get("/api/x", headers={"Authorization": good}).status_code == 200
    for _ in range(3):
        assert c.get("/api/x", headers={"Authorization": bad}).status_code == 401
    # Locked out, even with the right password.
    assert c.get("/api/x", headers={"Authorization": good}).status_code == 429
