from datetime import datetime, timedelta
from types import SimpleNamespace

from app.analytics import compute_discharge_rate, csv_safe, build_csv


def _log(hours, level, charging=False):
    return SimpleNamespace(
        timestamp=datetime(2026, 1, 1) + timedelta(hours=hours),
        battery_level=level,
        is_charging=charging,
        battery_status="charging" if charging else "normal",
    )


def test_steady_drain():
    logs = [_log(0, 100), _log(12, 93), _log(24, 86)]
    assert compute_discharge_rate(logs) == 14.0


def test_charge_in_window_is_excluded():
    # 80 -> 74 over 12h, charge to 100, then 100 -> 94 over 12h => 12 %/day
    logs = [_log(0, 80), _log(12, 74), _log(13, 100, charging=True), _log(14, 100), _log(26, 94)]
    assert compute_discharge_rate(logs) == 12.0


def test_not_enough_data():
    assert compute_discharge_rate([_log(0, 50)]) is None
    assert compute_discharge_rate([_log(0, 50), _log(0.5, 49)], min_hours=1.0) is None


def test_csv_formula_injection_neutralised():
    assert csv_safe("=HYPERLINK(\"http://x\")") == "'=HYPERLINK(\"http://x\")"
    assert csv_safe("@SUM(A1)") == "'@SUM(A1)"
    assert csv_safe("Primary Ring") == "Primary Ring"
    assert csv_safe(42) == 42
    out = build_csv(["a"], [["=1+1"]])
    assert "'=1+1" in out


def test_parse_battery_item_uses_charging_flags():
    from app.oura_client import parse_battery_item
    ts = "2026-12-16T13:17:59.100000+00:00"
    assert parse_battery_item({"timestamp": ts, "level": 50})["battery_status"] == "normal"
    assert parse_battery_item({"timestamp": ts, "level": 50, "charging": True})["battery_status"] == "charging"
    assert parse_battery_item({"timestamp": ts, "level": 100, "in_charger": True, "charging": False})["battery_status"] == "full"
    assert parse_battery_item({"timestamp": ts, "level": 0}) is None
    assert parse_battery_item({"level": 50}) is None  # no fabricated timestamps


def test_a_young_day_is_not_rated(monkeypatch):
    """Just after midnight, one 1% step in an hour must not be shown as 24 %/day."""
    from app import main

    class Clock(datetime):
        @classmethod
        def utcnow(cls):
            return cls(2026, 1, 3, 1, 30)

    # 12 %/day: 1% every two hours, sampled hourly
    logs = [_log(h, 90 - (h + 1) // 2) for h in range(50)]
    monkeypatch.setattr(main, "datetime", Clock)
    monkeypatch.setattr(main, "_get_ring", lambda db, ring_id: object())
    monkeypatch.setattr(main, "_load_logs", lambda db, ring, start, end: logs)
    import asyncio
    result = asyncio.run(main.get_drain_rate_history(None, 7, None, None, None))
    rates = [d["drain_rate_per_day"] for d in result["daily_drain"]]
    assert len(rates) == 3 and rates[2] is None
    assert all(11 <= r <= 13 for r in rates[:2])
