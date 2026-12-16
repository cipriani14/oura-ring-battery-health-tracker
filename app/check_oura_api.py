"""Diagnostic script: prints what the Oura API returns for the first active ring.

Usage: python -m app.check_oura_api [--days N]
"""
import argparse
import asyncio
from datetime import datetime, timedelta

import httpx

from app.database import SessionLocal, RingDevice
from app.security import decrypt_token, mask_token


async def test_api(days: int) -> None:
    db = SessionLocal()
    try:
        ring = db.query(RingDevice).filter(RingDevice.is_active == True).first()
        token = decrypt_token(ring.pat_token) if ring else ""
    finally:
        db.close()
    if not token:
        print("No active ring with a usable token found.")
        return

    print(f"Using token {mask_token(token)} for ring '{ring.label}'")
    headers = {"Authorization": f"Bearer {token}"}
    now = datetime.utcnow()
    params = {
        "start_date": (now - timedelta(days=days)).strftime("%Y-%m-%d"),
        "end_date": now.strftime("%Y-%m-%d"),
    }
    endpoints = [
        "https://api.ouraring.com/v2/usercollection/ring_battery_level",
        "https://api.ouraring.com/v2/usercollection/ring_configuration",
    ]

    async with httpx.AsyncClient(timeout=15.0) as client:
        for url in endpoints:
            print(f"\n--- {url} ({params['start_date']} to {params['end_date']}) ---")
            try:
                resp = await client.get(url, headers=headers, params=params)
                print(f"Status: {resp.status_code}")
                if resp.status_code == 200:
                    items = resp.json().get("data", [])
                    print(f"Items count: {len(items)}")
                    for item in items[:15]:
                        print("  Item:", item)
                else:
                    print("Response:", resp.text[:500])
            except httpx.HTTPError as e:
                print("Error:", type(e).__name__)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=7)
    asyncio.run(test_api(parser.parse_args().days))
