from datetime import datetime, timedelta


def _samples():
    """3 days of 30-minute samples: drain 0.3%/30min (14.4%/day), one charge on day 2."""
    start = datetime.utcnow().replace(microsecond=0) - timedelta(days=3)
    items, level = [], 90.0
    for i in range(int(3 * 48)):
        ts = start + timedelta(minutes=30 * i)
        if 60 <= i < 64:      # 2h charge, +15%/30min
            level = min(100.0, level + 15)
            status = "charging"
        else:
            level -= 0.3
            status = "normal"
        items.append({"battery_level": int(round(level)), "battery_status": status, "timestamp": ts.isoformat() + "+00:00"})
    return items


def test_sync_inserts_dedupes_and_detects_charge(client, monkeypatch):
    from app import main

    items = _samples()

    async def fake_battery(token_override=None, days_back=None, start_date_override=None):
        return {"data": [dict(i) for i in items], "meta": {"hardware_type": "Oura Ring 4 (Silver)", "firmware_version": "9.9", "set_up_at": ""}}

    monkeypatch.setattr(main.oura_client, "get_ring_battery", fake_battery)
    r = client.post("/api/rings", json={"label": "Sync Ring", "pat": "TESTTOKEN1234567890"})
    assert r.status_code == 200
    ring_id = r.json()["ring"]["id"]
    assert r.json()["ring"]["backfilled_records"] == len(items)

    # A second sync must not duplicate samples.
    main._last_sync_attempt.clear()
    r = client.post(f"/api/rings/{ring_id}/backfill")
    assert r.status_code == 200 and r.json()["count"] == 0

    charges = client.get(f"/api/battery/charges?ring_id={ring_id}").json()
    assert len(charges["charges"]) == 1
    assert charges["charges"][0]["end_level"] == 100

    m = client.get(f"/api/battery/metrics?ring_id={ring_id}").json()
    assert m["is_calculated"] is True
    assert 12.0 <= m["discharge_rate_per_day"] <= 17.0
    assert m["hardware_type"] == "Oura Ring 4 (Silver)"

    drain = client.get(f"/api/battery/drain_rate_history?ring_id={ring_id}&days=7").json()
    assert not drain["is_mock"]
    measured = [d["drain_rate_per_day"] for d in drain["daily_drain"] if d["drain_rate_per_day"] is not None]
    assert measured and all(10 <= v <= 20 for v in measured)

    hist = client.get(f"/api/battery/history?ring_id={ring_id}&days=7").json()
    assert len(hist["history"]) == len(items)

    csv_resp = client.get(f"/api/export/csv?ring_id={ring_id}")
    assert csv_resp.status_code == 200 and "Sync Ring" in csv_resp.text

    comp = client.get("/api/rings/comparison").json()["comparison"]
    assert any(c["ring_id"] == ring_id and c["is_calculated"] for c in comp)
