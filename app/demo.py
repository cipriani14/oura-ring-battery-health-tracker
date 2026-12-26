"""Simulated ring shown before any real ring is connected.

One coherent history (drain, weekly rhythm, slow wear, charges) that goes through the
same analytics as real data, so the demo dashboard behaves like the real one.
"""
import random
from datetime import datetime, timedelta
from functools import lru_cache
from types import SimpleNamespace
from typing import List, Tuple

LABEL = "Demo ring"
HARDWARE = "Oura Ring 4 (demo)"
FIRMWARE = "2.1.3"
_EPOCH = datetime(2024, 1, 1)
_CYCLE_DAYS = 28
_HISTORY_DAYS = 140


def simulate(start: datetime, end: datetime, seed: int = 7, drain: float = 12.0, weekend: float = 3.0,
             wear_per_day: float = 0.009) -> Tuple[List[SimpleNamespace], List[SimpleNamespace]]:
    """Returns (samples, charge events) between start and end."""
    rng = random.Random(seed)
    logs: List[SimpleNamespace] = []
    charges: List[SimpleNamespace] = []

    def sample(ts: datetime, level: float, status: str = "normal") -> None:
        if ts <= end:
            logs.append(SimpleNamespace(
                id=len(logs) + 1, timestamp=ts, battery_level=max(1, min(100, round(level))),
                battery_status=status, is_charging=status == "charging",
            ))

    now, level, charge_at = start, 100.0, rng.uniform(12, 34)
    day, day_factor = None, 1.0
    while now <= end:
        sample(now, level)
        if now.date() != day:
            day, day_factor = now.date(), rng.uniform(0.88, 1.12)
        # Like real rings, the lower half goes faster than the upper half.
        knee = 0.82 if level > 50 else 1.36
        rate = knee * (drain + (weekend if now.weekday() >= 5 else 0) + wear_per_day * (now - start).days) * day_factor
        now += timedelta(hours=2)
        level -= rate / 12
        if level > charge_at:
            continue

        begin, first = now, max(1, round(level))
        target = rng.choice((100, 100, 100, rng.randint(88, 98)))
        speed = rng.uniform(58, 80) / 60  # %/minute
        while level < target:
            sample(now, level, "charging")
            level = min(target, level + speed * 10)
            now += timedelta(minutes=10)
        if now <= end:
            charges.append(SimpleNamespace(
                id=len(charges) + 1, start_time=begin, end_time=now, start_level=first, end_level=round(level),
                duration_minutes=int((now - begin).total_seconds() / 60),
            ))
        charge_at = rng.uniform(8, 38)
    return logs, charges


@lru_cache(maxsize=1)
def _history(start: datetime, end: datetime):
    return simulate(start, end)


def history(now: datetime):
    """Demo history up to ``now``. The start only moves every few weeks, so the ring ages naturally."""
    cycles = (now - _EPOCH).days // _CYCLE_DAYS
    start = _EPOCH + timedelta(days=cycles * _CYCLE_DAYS - _HISTORY_DAYS)
    return _history(start, now.replace(minute=0, second=0, microsecond=0))
