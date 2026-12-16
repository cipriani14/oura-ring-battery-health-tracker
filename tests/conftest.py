import os
import sys
import tempfile

import pytest

# Configure an isolated database & key file BEFORE the app modules are imported.
_TMP = tempfile.mkdtemp(prefix="oura-tests-")
os.environ["DATABASE_URL"] = f"sqlite:///{_TMP}/test.db"
os.environ["SECRET_KEY_FILE"] = os.path.join(_TMP, "secret.key")
os.environ.pop("SECRET_KEY", None)
os.environ.pop("ENCRYPTION_KEY", None)
os.environ.pop("AUTH_PASSWORD", None)
os.environ.pop("OURA_PAT", None)
os.environ["UPDATE_CHECK"] = "false"
os.environ["POLL_INTERVAL_MINUTES"] = "100000"

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture()
def client(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main

    async def fake_validate(token):
        return {"valid": True, "data": {}}

    async def fake_battery(token_override=None, days_back=None, start_date_override=None):
        return {"data": [], "meta": {"hardware_type": "Oura Ring 4", "firmware_version": "1.2.3", "set_up_at": ""}}

    monkeypatch.setattr(main.oura_client, "validate_token", fake_validate)
    monkeypatch.setattr(main.oura_client, "get_ring_battery", fake_battery)
    main._last_sync_attempt.clear()
    with TestClient(main.app, base_url="http://testserver") as c:
        yield c
