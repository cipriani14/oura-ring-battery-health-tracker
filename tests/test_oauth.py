import base64
import hashlib
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest

from app import oura_oauth


@pytest.fixture()
def oauth_client(client, monkeypatch):
    monkeypatch.setenv("OURA_CLIENT_ID", "CLIENTID123")
    monkeypatch.setenv("OURA_CLIENT_SECRET", "CLIENTSECRET456")
    monkeypatch.setenv("OURA_REDIRECT_URI", "http://testserver/oauth/callback")
    oura_oauth.pending_store.clear()
    calls = {"exchange": [], "refresh": [], "revoke": []}

    async def fake_exchange(cfg, code, pending):
        calls["exchange"].append((code, pending))
        if code == "BADCODE":
            raise oura_oauth.OAuthError("Oura rejected the authorization.", reauth=True)
        return oura_oauth.TokenSet("ACCESS-1", "REFRESH-1", datetime.utcnow() + timedelta(days=1))

    async def fake_refresh(cfg, refresh_token):
        calls["refresh"].append(refresh_token)
        if refresh_token == "DEAD":
            raise oura_oauth.OAuthError("dead", reauth=True)
        n = len(calls["refresh"]) + 1
        return oura_oauth.TokenSet(f"ACCESS-{n}", f"REFRESH-{n}", datetime.utcnow() + timedelta(days=1))

    async def fake_revoke(token):
        calls["revoke"].append(token)

    monkeypatch.setattr(oura_oauth, "exchange_code", fake_exchange)
    monkeypatch.setattr(oura_oauth, "refresh_tokens", fake_refresh)
    monkeypatch.setattr(oura_oauth, "revoke", fake_revoke)
    client.calls = calls
    return client


def _start(client, **body):
    r = client.post("/api/oauth/start", json={"label": "OAuth Ring", **body})
    assert r.status_code == 200, r.text
    url = r.json()["authorize_url"]
    q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    return url, q


def _ring(ring_id):
    from app.database import SessionLocal, RingDevice
    db = SessionLocal()
    try:
        return db.get(RingDevice, ring_id)
    finally:
        db.close()


def test_config_disabled_without_credentials(client, monkeypatch):
    monkeypatch.delenv("OURA_CLIENT_ID", raising=False)
    r = client.get("/api/oauth/config").json()
    assert r["enabled"] is False
    assert r["redirect_uri"] == "http://testserver/oauth/callback"
    assert client.post("/api/oauth/start", json={}).status_code == 400


def test_authorize_url_has_pkce_and_state(oauth_client):
    url, q = _start(oauth_client)
    assert url.startswith("https://cloud.ouraring.com/oauth/authorize?")
    assert q["response_type"] == "code" and q["client_id"] == "CLIENTID123"
    assert q["redirect_uri"] == "http://testserver/oauth/callback"
    assert q["code_challenge_method"] == "S256" and len(q["state"]) >= 32
    pending = oura_oauth.pending_store._items[q["state"]]
    expected = base64.urlsafe_b64encode(hashlib.sha256(pending.code_verifier.encode()).digest()).decode().rstrip("=")
    assert q["code_challenge"] == expected
    assert "CLIENTSECRET456" not in url


def test_callback_creates_encrypted_oauth_ring(oauth_client):
    _, q = _start(oauth_client)
    r = oauth_client.get(f"/oauth/callback?code=GOODCODE&state={q['state']}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/?oauth=connected&ring_id=")
    ring_id = int(r.headers["location"].rsplit("=", 1)[1])
    ring = _ring(ring_id)
    assert ring.auth_type == "oauth" and ring.label == "OAuth Ring"
    assert ring.pat_token.startswith("enc_v2:") and ring.refresh_token.startswith("enc_v2:")
    assert "ACCESS-1" not in ring.pat_token and "REFRESH-1" not in ring.refresh_token
    # state is single-use
    r = oauth_client.get(f"/oauth/callback?code=GOODCODE&state={q['state']}", follow_redirects=False)
    assert "oauth_error=" in r.headers["location"]


def test_callback_rejects_unknown_state_and_denial(oauth_client):
    r = oauth_client.get("/oauth/callback?code=X&state=forged", follow_redirects=False)
    assert "oauth_error=" in r.headers["location"]
    _, q = _start(oauth_client)
    r = oauth_client.get(f"/oauth/callback?error=access_denied&state={q['state']}", follow_redirects=False)
    assert "not%20granted" in r.headers["location"]
    assert oauth_client.calls["exchange"] == []


def test_manual_completion(oauth_client):
    _, q = _start(oauth_client, emoji="🌸")
    pasted = f"http://192.168.1.5:8899/oauth/callback?code=GOODCODE&scope=personal&state={q['state']}"
    r = oauth_client.post("/api/oauth/complete", json={"redirect_url": pasted})
    assert r.status_code == 200, r.text
    assert _ring(r.json()["ring"]["id"]).emoji == "🌸"
    r = oauth_client.post("/api/oauth/complete", json={"redirect_url": pasted})
    assert r.status_code == 400


def test_bad_code_does_not_create_ring(oauth_client):
    from app.database import SessionLocal, RingDevice
    db = SessionLocal()
    before = db.query(RingDevice).count()
    db.close()
    _, q = _start(oauth_client)
    r = oauth_client.get(f"/oauth/callback?code=BADCODE&state={q['state']}", follow_redirects=False)
    assert "oauth_error=" in r.headers["location"]
    db = SessionLocal()
    assert db.query(RingDevice).count() == before
    db.close()


def test_reconnect_converts_pat_ring(oauth_client):
    ring_id = oauth_client.post("/api/rings", json={"label": "Old", "pat": "TESTTOKEN1234567890"}).json()["ring"]["id"]
    assert _ring(ring_id).auth_type == "pat"
    _, q = _start(oauth_client, ring_id=ring_id)
    oauth_client.get(f"/oauth/callback?code=GOODCODE&state={q['state']}", follow_redirects=False)
    ring = _ring(ring_id)
    assert ring.auth_type == "oauth" and ring.label == "Old"
    assert oauth_client.post("/api/oauth/start", json={"ring_id": 999999}).status_code == 404


def test_expired_token_is_refreshed_and_rotated(oauth_client):
    from app import main
    from app.database import SessionLocal, RingDevice
    from app.security import decrypt_token

    _, q = _start(oauth_client)
    loc = oauth_client.get(f"/oauth/callback?code=GOODCODE&state={q['state']}", follow_redirects=False).headers["location"]
    ring_id = int(loc.rsplit("=", 1)[1])

    db = SessionLocal()
    ring = db.get(RingDevice, ring_id)
    ring.token_expires_at = datetime.utcnow() - timedelta(minutes=1)
    db.commit()
    import asyncio
    token = asyncio.run(main.get_access_token(ring, db))
    assert token == "ACCESS-2"
    assert oauth_client.calls["refresh"] == ["REFRESH-1"]
    db.refresh(ring)
    assert decrypt_token(ring.refresh_token) == "REFRESH-2"  # single-use token rotated and saved
    # Not expired: no refresh.
    assert asyncio.run(main.get_access_token(ring, db)) == "ACCESS-2"
    assert len(oauth_client.calls["refresh"]) == 1

    # Dead refresh token -> ring flagged for reconnect, surfaced in the API.
    from app.security import encrypt_token
    ring.refresh_token = encrypt_token("DEAD")
    ring.token_expires_at = datetime.utcnow() - timedelta(minutes=1)
    db.commit()
    assert asyncio.run(main.get_access_token(ring, db)) == ""
    db.refresh(ring)
    assert ring.auth_status == "reauth_required"
    db.close()
    rings = oauth_client.get("/api/rings").json()["rings"]
    assert next(r for r in rings if r["id"] == ring_id)["needs_reauth"] is True
    assert oauth_client.get(f"/api/battery/metrics?ring_id={ring_id}").json()["needs_reauth"] is True


def test_delete_revokes_and_wipes(oauth_client):
    _, q = _start(oauth_client)
    loc = oauth_client.get(f"/oauth/callback?code=GOODCODE&state={q['state']}", follow_redirects=False).headers["location"]
    ring_id = int(loc.rsplit("=", 1)[1])
    assert oauth_client.delete(f"/api/rings/{ring_id}").status_code == 200
    assert oauth_client.calls["revoke"] == ["ACCESS-1"]
    ring = _ring(ring_id)
    assert ring.pat_token == "" and ring.refresh_token is None


def test_start_is_csrf_protected(oauth_client):
    r = oauth_client.post("/api/oauth/start", json={}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_token_request_format(monkeypatch):
    """Exchange sends a form-encoded body + Basic client auth, per Oura's docs."""
    import asyncio
    import httpx

    seen = {}

    def handler(request: httpx.Request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["ua"] = request.headers.get("user-agent")
        seen["ctype"] = request.headers.get("content-type")
        seen["body"] = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        if seen["body"].get("code") == "EXPIRED":
            return httpx.Response(400, json={"error": "invalid_grant"})
        return httpx.Response(200, json={"token_type": "bearer", "access_token": "A", "refresh_token": "R", "expires_in": 86400})

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))

    cfg = oura_oauth.OAuthConfig("CID", "CSECRET", "http://x/oauth/callback", "personal")
    pending = oura_oauth.PendingAuth("VERIFIER", "http://x/oauth/callback", "L", "💍", "teal", None)
    tokens = asyncio.run(oura_oauth.exchange_code(cfg, "THECODE", pending))
    assert tokens.access_token == "A" and tokens.refresh_token == "R"
    assert tokens.expires_at > datetime.utcnow() + timedelta(hours=23)
    assert seen["url"] == "https://api.ouraring.com/oauth/token"
    assert seen["ctype"].startswith("application/x-www-form-urlencoded")
    assert seen["auth"] == "Basic " + base64.b64encode(b"CID:CSECRET").decode()
    assert seen["ua"].startswith("OuraBatteryTracker/")
    assert seen["body"] == {"grant_type": "authorization_code", "code": "THECODE",
                            "redirect_uri": "http://x/oauth/callback", "code_verifier": "VERIFIER"}

    with pytest.raises(oura_oauth.OAuthError) as err:
        asyncio.run(oura_oauth.exchange_code(cfg, "EXPIRED", pending))
    assert err.value.reauth is True


def test_transient_exchange_failure_can_be_retried(oauth_client, monkeypatch):
    attempts = []

    async def flaky(cfg, code, pending):
        attempts.append(code)
        if len(attempts) == 1:
            raise oura_oauth.OAuthError("Could not reach Oura.")
        return oura_oauth.TokenSet("ACCESS-1", "REFRESH-1", datetime.utcnow() + timedelta(days=1))

    monkeypatch.setattr(oura_oauth, "exchange_code", flaky)
    _, q = _start(oauth_client)
    pasted = f"http://localhost:8899/oauth/callback?code=GOODCODE&state={q['state']}"
    assert oauth_client.post("/api/oauth/complete", json={"redirect_url": pasted}).status_code == 400
    assert oauth_client.post("/api/oauth/complete", json={"redirect_url": pasted}).status_code == 200
    # A rejected code is not retryable.
    _, q = _start(oauth_client)
    bad = f"http://localhost:8899/oauth/callback?code=BADCODE&state={q['state']}"
    monkeypatch.setattr(oura_oauth, "exchange_code", oauth_client_exchange_reject)
    assert oauth_client.post("/api/oauth/complete", json={"redirect_url": bad}).status_code == 400
    assert q["state"] not in oura_oauth.pending_store._items


async def oauth_client_exchange_reject(cfg, code, pending):
    raise oura_oauth.OAuthError("rejected", reauth=True)


def test_secrets_redacted_from_logs(caplog):
    import logging
    import app.main  # noqa: F401  (installs the filter)

    with caplog.at_level(logging.INFO, logger="httpx"):
        logging.getLogger("httpx").info('HTTP Request: %s %s "%s"', "GET",
                                        "https://api.ouraring.com/oauth/revoke?access_token=SECRETTOKEN123", "HTTP/1.1 200 OK")
        logging.getLogger("httpx").info("GET /oauth/callback?code=AUTHCODE999&state=abc")
    text = caplog.text
    assert "SECRETTOKEN123" not in text and "AUTHCODE999" not in text
    assert "access_token=[REDACTED]" in text and "state=abc" in text
