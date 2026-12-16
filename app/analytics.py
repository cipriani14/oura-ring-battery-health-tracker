"""Pure battery analytics helpers (no I/O), kept separate so they are easy to test."""
import csv
import io
from typing import Iterable, List, Optional, Sequence

NOMINAL_DRAIN_RATE = 14.3  # %/day, ~7 days of runtime


def _is_charging(log) -> bool:
    return bool(getattr(log, "is_charging", False)) or getattr(log, "battery_status", None) in ("charging", "full")


def compute_discharge_rate(logs: Sequence, min_hours: float = 1.0) -> Optional[float]:
    """Average drain in %/day over the discharging portions of ``logs``.

    Consecutive sample pairs where the level rose or either sample was charging
    are skipped, so a charge in the middle of the window no longer hides the
    real drain rate. Returns None when there is not enough discharge data.
    """
    total_drop = 0.0
    total_hours = 0.0
    ordered = sorted(logs, key=lambda l: l.timestamp)
    for prev, cur in zip(ordered, ordered[1:]):
        if _is_charging(prev) or _is_charging(cur):
            continue
        hours = (cur.timestamp - prev.timestamp).total_seconds() / 3600.0
        if hours <= 0:
            continue
        drop = prev.battery_level - cur.battery_level
        if drop < 0:
            continue  # charged between samples
        total_drop += drop
        total_hours += hours
    if total_hours < min_hours or total_drop <= 0:
        return None
    return round(total_drop / total_hours * 24.0, 1)


def health_rating(rate: float) -> str:
    if rate <= 15.0:
        return "Excellent"
    if rate <= 22.0:
        return "Good"
    if rate <= 30.0:
        return "Fair"
    return "Degraded"


def drain_status(rate: float) -> str:
    if rate <= 16.0:
        return "Healthy"
    if rate <= 25.0:
        return "Moderate Wear"
    return "Degraded"


_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def csv_safe(value) -> object:
    """Neutralises spreadsheet formula injection in user-controlled CSV cells."""
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


def build_csv(header: List[str], rows: Iterable[Iterable]) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(header)
    for row in rows:
        writer.writerow([csv_safe(v) for v in row])
    return out.getvalue()
