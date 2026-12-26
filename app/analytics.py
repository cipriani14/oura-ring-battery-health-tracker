"""Pure battery analytics helpers (no I/O), kept separate so they are easy to test."""
import csv
import io
from statistics import median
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


def _steps(logs: Sequence):
    """Yields (hours, from_level, to_level, new_run) for each pair of samples off the charger."""
    ordered = sorted(logs, key=lambda l: l.timestamp)
    new_run = True
    for prev, cur in zip(ordered, ordered[1:]):
        hours = (cur.timestamp - prev.timestamp).total_seconds() / 3600.0
        if _is_charging(prev) or _is_charging(cur) or cur.battery_level > prev.battery_level:
            new_run = True
            continue
        if hours > 0:
            yield hours, int(prev.battery_level), int(cur.battery_level), new_run
            new_run = False


def drain_curve(logs: Sequence) -> Optional[List[float]]:
    """Hours the ring takes to use 1% in each tenth of the battery ([0] is 0-10%, [9] is 90-100%).

    Rings use the lower half faster than the upper half, so one average rate is too
    optimistic near the end. Each band takes the median of the discharge runs that crossed it,
    so a ring left lying switched off once does not skew it. Bands never seen copy the nearest
    seen one. Returns None until there is enough history to tell the bands apart.
    """
    runs: List[List[List[float]]] = []  # per run: [points used, hours] per band
    for hours, high, low, new_run in _steps(logs):
        if new_run or not runs:
            runs.append([[0.0, 0.0] for _ in range(10)])
        if high == low:
            runs[-1][max(0, high - 1) // 10][1] += hours
        for point in range(low, high):
            band = runs[-1][min(9, point // 10)]
            band[0] += 1
            band[1] += hours / (high - low)

    seen = {}
    for band in range(10):
        paces = [run[band][1] / run[band][0] for run in runs if run[band][0] >= 4]
        if paces:
            seen[band] = median(paces)
    if len(seen) < 6 or sum(points for run in runs for points, _ in run) < 100:
        return None
    middle = median(seen.values())
    return [
        round(min(middle * 3, max(middle / 3, seen[min(seen, key=lambda s: abs(s - band))])), 4)
        for band in range(10)
    ]


def hours_between(curve: Sequence[float], high: int, low: int = 0) -> float:
    """Hours the ring usually takes to go from ``high`` to ``low`` percent."""
    return sum(curve[min(9, point // 10)] for point in range(int(low), int(high)))


def usual_rate(logs: Sequence, curve: Sequence[float]) -> Optional[float]:
    """The %/day this ring normally uses over the same battery levels as ``logs``."""
    used = expected = 0.0
    for _hours, high, low, _new_run in _steps(logs):
        used += high - low
        expected += hours_between(curve, high, low)
    return round(used / expected * 24.0, 1) if expected > 0 else None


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
