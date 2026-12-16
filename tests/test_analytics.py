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
