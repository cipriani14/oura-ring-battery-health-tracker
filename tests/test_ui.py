import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

from app import demo
from app.database import engine

STATIC = Path(__file__).parent.parent / "app" / "static"


def test_page_assets_exist_and_scripts_are_external(client):
    html = client.get("/").text
    assets = set(re.findall(r'(?:src|href)="(/static/[^"]+)"', html))
    assert any("app.js?v=" in a for a in assets) and any("style.css?v=" in a for a in assets)
    for path in assets:
        assert client.get(path).status_code == 200, path
    # The CSP blocks inline scripts, so there must be none.
    assert not re.findall(r"<script(?![^>]*\bsrc=)", html)


def test_script_ids_exist_in_page(client):
    ids = set(re.findall(r'\bid="([\w-]+)"', client.get("/").text))
    used = set(re.findall(r'\$\("([\w-]+)"\)', (STATIC / "app.js").read_text()))
    assert used and not used - ids


def test_demo_history_is_plausible():
    now = datetime(2026, 12, 24, 15, 20)
    logs, charges = demo.history(now)
    assert logs == demo.history(now + timedelta(minutes=5))[0]  # stable between refreshes
    assert all(a.timestamp < b.timestamp for a, b in zip(logs, logs[1:]))
    assert all(1 <= log.battery_level <= 100 for log in logs)
    assert timedelta(0) <= now - logs[-1].timestamp < timedelta(hours=3)
    assert len(charges) > 10
    assert all(c.start_level < c.end_level and c.duration_minutes > 0 for c in charges)


def test_demo_endpoints_agree(client):
    # Rings from other tests share the database; the demo only shows when there are none.
    for ring in client.get("/api/rings").json()["rings"]:
        client.delete(f"/api/rings/{ring['id']}")
    metrics = client.get("/api/battery/metrics").json()
    history = client.get("/api/battery/history?days=30").json()
    assert metrics["is_mock"] and history["is_mock"]
    assert history["history"][-1]["battery_level"] == metrics["battery_level"]
    assert client.get("/api/battery/drain_rate_history?days=30").json()["is_mock"]
    charges = client.get("/api/battery/charges").json()
    assert charges["is_mock"] and charges["avg_charge_interval_days"] == metrics["avg_charge_interval_days"]


def test_many_parallel_requests_do_not_exhaust_connections(client):
    assert engine.pool._max_overflow == -1
    with ThreadPoolExecutor(30) as pool:
        codes = list(pool.map(lambda _: client.get("/api/battery/metrics").status_code, range(60)))
    assert codes == [200] * 60
