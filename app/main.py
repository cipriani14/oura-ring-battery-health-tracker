import hashlib
import os
import re
import asyncio
import logging
import unicodedata
from bisect import bisect_left
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Dict, Optional
from urllib.parse import parse_qs, quote, urlsplit

import httpx
from fastapi import FastAPI, Depends, HTTPException, Query, Request, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app import demo, web_security
from app.analytics import NOMINAL_DRAIN_RATE, build_csv, compute_discharge_rate, drain_curve, hours_between, usual_rate, drain_status, health_rating
from app.database import init_db, get_db, BatteryLog, ChargeEvent, RingDevice, SessionLocal
from app.oura_client import OuraClient
from app.security import encrypt_token, decrypt_token
from app.version import APP_VERSION
from app import oura_oauth

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper())
logger = logging.getLogger("oura_battery_tracker")


class _RedactSecretsFilter(logging.Filter):
    """Masks credentials that can appear in logged URLs (e.g. Oura's token revoke call)."""
    _pattern = re.compile(r"((?:access_token|refresh_token|code|client_secret)=)[^&\s\"']+", re.IGNORECASE)

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            return True
        redacted = self._pattern.sub(r"\1[REDACTED]", message)
        if redacted != message:
            record.msg, record.args = redacted, None
        return True


for _name in ("httpx", "httpcore", "uvicorn.access"):
    logging.getLogger(_name).addFilter(_RedactSecretsFilter())

GITHUB_REPO = "cipriani14/oura-ring-battery-health-tracker"
RELEASES_URL = f"https://github.com/{GITHUB_REPO}/releases"
_release_cache = {"data": None, "timestamp": None}


def _env_flag(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _poll_interval_minutes() -> int:
    try:
        return max(5, int(os.getenv("POLL_INTERVAL_MINUTES", "60")))
    except ValueError:
        return 60


UPDATE_CHECK_ENABLED = _env_flag("UPDATE_CHECK", True)
API_DOCS_ENABLED = _env_flag("ENABLE_API_DOCS", False)

# Per-ring sync locks and throttles so the Oura API cannot be hammered by
# concurrent requests or by the dashboard's auto-refresh.
_sync_locks: Dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
_last_sync_attempt: Dict[int, datetime] = {}
MANUAL_SYNC_COOLDOWN = timedelta(seconds=60)
AUTO_SYNC_COOLDOWN = timedelta(minutes=10)
_background_tasks: set = set()

# Levels are whole percents, so over an hour or two a single 1% step reads as 12-24 %/day.
MIN_DAILY_HOURS = 6.0

# History used to learn how fast a ring drains at each battery level.
CURVE_DAYS = 60


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    logger.info("Database initialized.")
    db = SessionLocal()
    try:
        for ring in db.query(RingDevice).filter(RingDevice.is_active == True).all():
            merge_contiguous_charge_events(ring.id, db)
    except Exception as e:
        logger.warning(f"Startup charge consolidation notice: {e}")
    finally:
        db.close()
    task = asyncio.create_task(background_battery_poller())
    _background_tasks.add(task)
    try:
        yield
    finally:
        task.cancel()
        _background_tasks.discard(task)


app = FastAPI(
    title="Oura Ring Battery & Health Monitor",
    description="Self-hosted Oura Ring battery tracking, discharge rates, and health diagnostics with multi-ring support.",
    version=APP_VERSION,
    lifespan=lifespan,
    docs_url="/docs" if API_DOCS_ENABLED else None,
    redoc_url="/redoc" if API_DOCS_ENABLED else None,
    openapi_url="/openapi.json" if API_DOCS_ENABLED else None,
)

web_security.install(app)

_allowed_hosts = [h.strip() for h in os.getenv("ALLOWED_HOSTS", "").split(",") if h.strip()]
if _allowed_hosts:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=_allowed_hosts)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))
static_dir = os.path.join(BASE_DIR, "static")
if os.path.exists(static_dir):
    app.mount("/static", StaticFiles(directory=static_dir), name="static")



def _asset_version() -> str:
    """Short content hash, so browsers fetch new CSS/JS right after an upgrade."""
    digest = hashlib.sha256()
    for name in ("style.css", "ring.js", "charts.js", "app.js"):
        with open(os.path.join(static_dir, name), "rb") as f:
            digest.update(f.read())
    return digest.hexdigest()[:10]


ASSET_VERSION = _asset_version()

oura_client = OuraClient()


# ---------------------------------------------------------------------------
# Request validation
# ---------------------------------------------------------------------------
ALLOWED_COLOR_TAGS = {"teal", "emerald", "rose", "amber", "purple", "stealth"}
_TOKEN_RE = re.compile(r"^[A-Za-z0-9._~+/=-]{8,512}$")


def _clean_text(value: str, max_len: int) -> str:
    # Drop control / format characters (incl. bidi overrides) and trim.
    cleaned = "".join(ch for ch in str(value) if unicodedata.category(ch)[0] != "C" or ch == "\u200d")
    return cleaned.strip()[:max_len]


def _validate_token_format(token: str) -> str:
    token = token.strip()
    if not _TOKEN_RE.match(token):
        raise ValueError("Personal Access Token has an invalid format.")
    return token


class RingCreate(BaseModel):
    label: str = Field(default="Oura Ring", max_length=200)
    emoji: str = Field(default="💍", max_length=32)
    color_tag: str = Field(default="teal", max_length=20)
    pat: str = Field(min_length=1, max_length=512)

    @field_validator("label")
    @classmethod
    def _label(cls, v: str) -> str:
        return _clean_text(v, 100) or "Oura Ring"

    @field_validator("emoji")
    @classmethod
    def _emoji(cls, v: str) -> str:
        return _clean_text(v, 10) or "💍"

    @field_validator("color_tag")
    @classmethod
    def _color(cls, v: str) -> str:
        v = v.strip().lower() or "teal"
        if v not in ALLOWED_COLOR_TAGS:
            raise ValueError(f"color_tag must be one of: {', '.join(sorted(ALLOWED_COLOR_TAGS))}")
        return v

    @field_validator("pat")
    @classmethod
    def _pat(cls, v: str) -> str:
        return _validate_token_format(v)


class RingUpdate(BaseModel):
    label: Optional[str] = Field(default=None, max_length=200)
    emoji: Optional[str] = Field(default=None, max_length=32)
    color_tag: Optional[str] = Field(default=None, max_length=20)
    target_days: Optional[float] = Field(default=None, ge=1, le=30)
    pat: Optional[str] = Field(default=None, max_length=512)

    @field_validator("label")
    @classmethod
    def _label(cls, v):
        return _clean_text(v, 100) if v is not None else None

    @field_validator("emoji")
    @classmethod
    def _emoji(cls, v):
        return _clean_text(v, 10) if v is not None else None

    @field_validator("color_tag")
    @classmethod
    def _color(cls, v):
        if v is None or not v.strip():
            return None
        v = v.strip().lower()
        if v not in ALLOWED_COLOR_TAGS:
            raise ValueError(f"color_tag must be one of: {', '.join(sorted(ALLOWED_COLOR_TAGS))}")
        return v

    @field_validator("pat")
    @classmethod
    def _pat(cls, v):
        if v is None or not v.strip():
            return None
        return _validate_token_format(v)


def _parse_date(value: Optional[str], field: str) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=422, detail=f"{field} must be in YYYY-MM-DD format.")


def _resolve_range(days: int, start_date: Optional[str], end_date: Optional[str]):
    """Returns (start, end) UTC datetimes for a preset day count or a custom date range."""
    start = _parse_date(start_date, "start_date")
    end = _parse_date(end_date, "end_date")
    if start and end:
        if end < start:
            raise HTTPException(status_code=422, detail="end_date must be on or after start_date.")
        end = end + timedelta(days=1)  # inclusive end date
        if (end - start).days > 3660:
            raise HTTPException(status_code=422, detail="Date range is too large.")
        return start, end
    now = datetime.utcnow()
    return now - timedelta(days=days), now


def _get_ring(db: Session, ring_id: Optional[int]) -> Optional[RingDevice]:
    query = db.query(RingDevice).filter(RingDevice.is_active == True)
    if ring_id:
        query = query.filter(RingDevice.id == ring_id)
    return query.order_by(RingDevice.id.asc()).first()


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() + "Z" if dt else None


def merge_contiguous_charge_events(ring_id: int, db: Session) -> int:
    """Merges fragmented/contiguous charge events for a ring into single unified sessions."""
    try:
        events = db.query(ChargeEvent).filter(
            ChargeEvent.ring_id == ring_id
        ).order_by(ChargeEvent.start_time.asc()).all()

        if len(events) < 2:
            return 0

        merged_count = 0
        i = 0
        while i < len(events) - 1:
            current_ev = events[i]
            next_ev = events[i + 1]

            time_gap = (next_ev.start_time - (current_ev.end_time or current_ev.start_time)).total_seconds()
            level_gap = abs(next_ev.start_level - (current_ev.end_level or current_ev.start_level))

            # If next charge event started within 60 mins of current event's end, OR start levels match end levels
            if (0 <= time_gap <= 3600) or (time_gap < 0) or (level_gap <= 5 and time_gap <= 7200):
                # Consolidate into current_ev
                current_ev.end_time = next_ev.end_time or next_ev.start_time
                current_ev.end_level = max(current_ev.end_level or 0, next_ev.end_level or next_ev.start_level)
                if current_ev.end_time and current_ev.start_time:
                    current_ev.duration_minutes = max(1, int((current_ev.end_time - current_ev.start_time).total_seconds() / 60))
                
                db.delete(next_ev)
                events.pop(i + 1)
                merged_count += 1
            else:
                i += 1

        if merged_count > 0:
            db.commit()
            logger.info(f"Consolidated {merged_count} fragmented charge events for ring_id {ring_id}")
        return merged_count
    except Exception as e:
        logger.warning(f"Error merging charge events for ring_id {ring_id}: {e}")
        return 0


async def get_access_token(ring: RingDevice, db: Session) -> str:
    """Returns a usable access token, refreshing OAuth tokens shortly before expiry.

    Oura refresh tokens are single-use, so the new pair is committed immediately.
    Callers run under the ring's sync lock, so two refreshes never race.
    """
    if (ring.auth_type or "pat") != "oauth":
        return decrypt_token(ring.pat_token)
    if ring.auth_status == "reauth_required":
        return ""
    if not oura_oauth.needs_refresh(ring.token_expires_at):
        return decrypt_token(ring.pat_token)

    cfg = oura_oauth.load_config()
    refresh = decrypt_token(ring.refresh_token)
    if not cfg.enabled or not refresh:
        logger.warning(f"Ring '{ring.label}': OAuth token expired and cannot be refreshed (missing client config or refresh token).")
        if not refresh:
            ring.auth_status = "reauth_required"
            db.commit()
        return ""
    try:
        tokens = await oura_oauth.refresh_tokens(cfg, refresh)
    except oura_oauth.OAuthError as e:
        logger.warning(f"Ring '{ring.label}': token refresh failed: {e}")
        if e.reauth:
            ring.auth_status = "reauth_required"
            db.commit()
        return ""
    _store_oauth_tokens(ring, tokens)
    db.commit()
    logger.info(f"Refreshed Oura access token for ring '{ring.label}'.")
    return tokens.access_token


def _store_oauth_tokens(ring: RingDevice, tokens: "oura_oauth.TokenSet") -> None:
    ring.auth_type = "oauth"
    ring.pat_token = encrypt_token(tokens.access_token)
    if tokens.refresh_token:
        ring.refresh_token = encrypt_token(tokens.refresh_token)
    ring.token_expires_at = tokens.expires_at
    ring.auth_status = None


async def backfill_ring_history(ring: RingDevice, db: Session, days_back: Optional[int] = None) -> int:
    """Fetch battery history from the Oura API (full history when days_back is None) into SQLite."""
    try:
        plain_token = await get_access_token(ring, db)
        if not plain_token:
            logger.warning(f"Ring '{ring.label}' has no usable token; skipping sync.")
            return 0
        live = await oura_client.get_ring_battery(token_override=plain_token, days_back=days_back)

        meta = live.get("meta") or {}
        if meta.get("hardware_type"):
            ring.hardware_type = meta["hardware_type"]
        if meta.get("firmware_version"):
            ring.firmware_version = meta["firmware_version"]
        set_up_at = meta.get("set_up_at")
        if set_up_at and not ring.purchase_date:
            try:
                ring.purchase_date = datetime.fromisoformat(set_up_at.replace("Z", "+00:00")).strftime("%Y-%m-%d")
            except ValueError:
                pass

        parsed = []
        for item in live.get("data", []):
            lvl = item.get("battery_level", 0)
            ts_str = item.get("timestamp")
            if not lvl or not ts_str:
                continue
            try:
                dt = datetime.fromisoformat(str(ts_str).replace("Z", "+00:00")).replace(tzinfo=None)
            except ValueError:
                continue
            parsed.append((dt, int(lvl), item))
        if not parsed:
            db.commit()
            return 0
        parsed.sort(key=lambda x: x[0])

        # Load existing timestamps once instead of one query per sample.
        window = timedelta(minutes=10)
        existing_ts = sorted(
            row[0] for row in db.query(BatteryLog.timestamp).filter(
                BatteryLog.ring_id == ring.id,
                BatteryLog.timestamp >= parsed[0][0] - window,
                BatteryLog.timestamp <= parsed[-1][0] + window,
            ).all()
        )

        def _has_nearby(dt: datetime) -> bool:
            idx = bisect_left(existing_ts, dt - window)
            return idx < len(existing_ts) and existing_ts[idx] <= dt + window

        inserted = 0
        charge_start_level = charge_start_time = charge_peak_level = charge_peak_time = None
        prev_level = prev_time = None

        def _record_charge():
            if charge_peak_level is None or charge_peak_level <= charge_start_level + 8:
                return
            existing_charge = db.query(ChargeEvent).filter(
                ChargeEvent.ring_id == ring.id,
                ChargeEvent.start_time >= charge_start_time - timedelta(hours=1),
                ChargeEvent.start_time <= charge_start_time + timedelta(hours=1)
            ).first()
            if not existing_charge:
                db.add(ChargeEvent(
                    ring_id=ring.id,
                    start_time=charge_start_time,
                    end_time=charge_peak_time,
                    start_level=charge_start_level,
                    end_level=charge_peak_level,
                    duration_minutes=max(1, int((charge_peak_time - charge_start_time).total_seconds() / 60))
                ))

        for dt, lvl, item in parsed:
            status = item.get("battery_status") or "normal"
            if not _has_nearby(dt):
                db.add(BatteryLog(
                    ring_id=ring.id,
                    battery_level=lvl,
                    battery_status=status,
                    is_charging=(status in ["charging", "full"]),
                    firmware_version=item.get("firmware_version") or ring.firmware_version,
                    hardware_type=item.get("hardware_type") or ring.hardware_type,
                    timestamp=dt
                ))
                inserted += 1

            # Detect historical charge events (peak tracking)
            if prev_level is not None:
                if lvl > prev_level:
                    if charge_start_level is None:
                        charge_start_level, charge_start_time = prev_level, prev_time
                        charge_peak_level, charge_peak_time = lvl, dt
                    elif lvl >= charge_peak_level:
                        charge_peak_level, charge_peak_time = lvl, dt
                elif charge_start_level is not None:
                    # No new peak for 45 minutes: the charging session is over.
                    if charge_peak_time and (dt - charge_peak_time).total_seconds() > 2700:
                        _record_charge()
                        charge_start_level = charge_start_time = charge_peak_level = charge_peak_time = None

            prev_level, prev_time = lvl, dt

        if charge_start_level is not None:
            _record_charge()

        db.commit()
        if inserted:
            logger.info(f"Backfilled {inserted} battery records for ring '{ring.label}'")

        merge_contiguous_charge_events(ring.id, db)
        return inserted
    except Exception as e:
        db.rollback()
        logger.warning(f"Error backfilling history for ring '{ring.label}': {type(e).__name__}: {e}")
        return 0


async def sync_ring(ring: RingDevice, db: Session, days_back: Optional[int] = None) -> Optional[int]:
    """Runs a backfill under the ring's lock. Returns None if a sync is already running."""
    lock = _sync_locks[ring.id]
    if lock.locked():
        return None
    async with lock:
        _last_sync_attempt[ring.id] = datetime.utcnow()
        return await backfill_ring_history(ring, db, days_back=days_back)


async def background_battery_poller():
    """Periodically ingests the last 7 days of samples for all active rings."""
    poll_interval = _poll_interval_minutes() * 60
    while True:
        try:
            db = SessionLocal()
            try:
                for ring in db.query(RingDevice).filter(RingDevice.is_active == True).all():
                    try:
                        await sync_ring(ring, db, days_back=7)
                    except Exception as ring_err:
                        logger.error(f"Error polling battery for ring '{ring.label}': {ring_err}")
            finally:
                db.close()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"Error in background battery poller: {e}")
        await asyncio.sleep(poll_interval)


@app.get("/", response_class=HTMLResponse)
async def dashboard_view(request: Request):
    return templates.TemplateResponse(request=request, name="index.html", context={"app_version": APP_VERSION, "asset_version": ASSET_VERSION})


@app.get("/healthz", include_in_schema=False)
async def healthz():
    """Unauthenticated liveness probe (used by the Docker healthcheck)."""
    return {"status": "ok"}


@app.get("/api/status")
async def app_status(db: Session = Depends(get_db)):
    rings_count = db.query(RingDevice).filter(RingDevice.is_active == True).count()
    return {
        "status": "online",
        "version": APP_VERSION,
        "pat_configured": rings_count > 0,
        "ring_count": rings_count,
        "poll_interval_minutes": _poll_interval_minutes(),
        "timestamp": datetime.utcnow().isoformat() + "Z"
    }


def _version_tuple(v: str):
    return tuple(int(x) for x in v.lstrip("vV").split("."))


@app.get("/api/version")
async def check_app_version():
    """Checks local app version against the latest GitHub release tag (cached for 6 hours)."""
    now = datetime.utcnow()
    cache_data = _release_cache.get("data")
    cache_ts = _release_cache.get("timestamp")
    fallback = {"latest_version": APP_VERSION, "release_url": RELEASES_URL}

    if UPDATE_CHECK_ENABLED and (not cache_data or not cache_ts or (now - cache_ts).total_seconds() > 21600):
        data = fallback
        try:
            async with httpx.AsyncClient() as client:
                resp = await client.get(
                    f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest",
                    headers={"User-Agent": "Oura-Battery-Tracker", "Accept": "application/vnd.github+json"},
                    timeout=5.0,
                )
            if resp.status_code == 200:
                body = resp.json()
                tag = str(body.get("tag_name") or APP_VERSION)
                url = str(body.get("html_url") or RELEASES_URL)
                # Only ever link to this project's GitHub releases page.
                if not url.startswith(f"https://github.com/{GITHUB_REPO}/"):
                    url = RELEASES_URL
                data = {"latest_version": tag[:32], "release_url": url}
        except Exception as e:
            logger.debug(f"GitHub release check skipped: {e}")
        _release_cache["data"] = data
        _release_cache["timestamp"] = now

    rel_info = _release_cache.get("data") or fallback
    latest = rel_info.get("latest_version", APP_VERSION)
    try:
        update_available = _version_tuple(latest) > _version_tuple(APP_VERSION)
    except ValueError:
        update_available = False

    return {
        "current_version": APP_VERSION,
        "latest_version": latest,
        "update_available": update_available,
        "update_check_enabled": UPDATE_CHECK_ENABLED,
        "release_url": rel_info.get("release_url", RELEASES_URL)
    }


def _latest_log(db: Session, ring_id: int) -> Optional[BatteryLog]:
    return db.query(BatteryLog).filter(
        BatteryLog.ring_id == ring_id, BatteryLog.battery_level > 0
    ).order_by(BatteryLog.timestamp.desc()).first()


@app.get("/api/rings")
async def get_rings(db: Session = Depends(get_db)):
    """Fetch all configured active rings with customization details."""
    rings = db.query(RingDevice).filter(RingDevice.is_active == True).order_by(RingDevice.id.asc()).all()
    result = []
    for r in rings:
        latest_log = _latest_log(db, r.id)
        result.append({
            "id": r.id,
            "label": r.label,
            "emoji": r.emoji or "💍",
            "color_tag": r.color_tag or "teal",
            "purchase_date": r.purchase_date or "",
            "target_days": r.target_days or 7.0,
            "hardware_type": r.hardware_type or "Oura Ring",
            "firmware_version": r.firmware_version or "Latest",
            "battery_level": latest_log.battery_level if latest_log else None,
            "battery_status": latest_log.battery_status if latest_log else "normal",
            "is_charging": latest_log.is_charging if latest_log else False,
            "last_synced": _iso(latest_log.timestamp) if latest_log else None,
            "created_at": _iso(r.created_at),
            "auth_type": r.auth_type or "pat",
            "needs_reauth": r.auth_status == "reauth_required",
        })
    return {"rings": result}


@app.post("/api/rings")
async def register_ring(payload: RingCreate, db: Session = Depends(get_db)):
    """Register a new Oura Ring with custom label, emoji, color tag, and PAT."""
    validation = await oura_client.validate_token(payload.pat)
    if not validation.get("valid"):
        raise HTTPException(status_code=400, detail=validation.get("error", "Invalid Personal Access Token."))

    ring = RingDevice(
        label=payload.label,
        emoji=payload.emoji,
        color_tag=payload.color_tag,
        purchase_date="",
        target_days=7.0,
        pat_token=encrypt_token(payload.pat),
        hardware_type="Oura Ring",
        firmware_version="Latest",
        is_active=True
    )
    db.add(ring)
    db.commit()
    db.refresh(ring)

    # Full history since the ring's setup date; also fills hardware/firmware metadata.
    inserted_count = await sync_ring(ring, db, days_back=None) or 0

    return {
        "message": f"Ring '{ring.label}' registered successfully with {inserted_count} historical battery logs backfilled.",
        "ring": {
            "id": ring.id,
            "label": ring.label,
            "emoji": ring.emoji,
            "color_tag": ring.color_tag,
            "hardware_type": ring.hardware_type,
            "backfilled_records": inserted_count
        }
    }


@app.post("/api/rings/{ring_id}/backfill")
async def trigger_backfill(ring_id: int, db: Session = Depends(get_db)):
    """Trigger manual backfill of historical battery data for a ring."""
    ring = db.query(RingDevice).filter(RingDevice.id == ring_id, RingDevice.is_active == True).first()
    if not ring:
        raise HTTPException(status_code=404, detail="Ring profile not found.")

    last = _last_sync_attempt.get(ring.id)
    if last and datetime.utcnow() - last < MANUAL_SYNC_COOLDOWN:
        raise HTTPException(status_code=429, detail="A sync just ran for this ring. Please wait a minute and try again.")

    count = await sync_ring(ring, db, days_back=None)
    if count is None:
        raise HTTPException(status_code=409, detail="A sync is already running for this ring.")
    return {"message": f"Backfilled {count} historical battery logs for '{ring.label}'.", "count": count}


@app.put("/api/rings/{ring_id}")
async def update_ring(ring_id: int, payload: RingUpdate, db: Session = Depends(get_db)):
    """Update settings for an existing ring profile."""
    ring = db.query(RingDevice).filter(RingDevice.id == ring_id, RingDevice.is_active == True).first()
    if not ring:
        raise HTTPException(status_code=404, detail="Ring profile not found.")

    if payload.label:
        ring.label = payload.label
    if payload.emoji:
        ring.emoji = payload.emoji
    if payload.color_tag:
        ring.color_tag = payload.color_tag
    if payload.target_days is not None:
        ring.target_days = round(payload.target_days, 1)

    if payload.pat:
        validation = await oura_client.validate_token(payload.pat)
        if not validation.get("valid"):
            raise HTTPException(status_code=400, detail=validation.get("error", "Invalid PAT token."))
        ring.pat_token = encrypt_token(payload.pat)
        ring.auth_type = "pat"
        ring.refresh_token = None
        ring.token_expires_at = None
        ring.auth_status = None

    db.commit()
    db.refresh(ring)

    return {
        "message": f"Updated profile for '{ring.label}'.",
        "ring": {
            "id": ring.id,
            "label": ring.label,
            "emoji": ring.emoji,
            "color_tag": ring.color_tag,
            "purchase_date": ring.purchase_date,
            "target_days": ring.target_days
        }
    }


@app.delete("/api/rings/{ring_id}")
async def delete_ring(ring_id: int, db: Session = Depends(get_db)):
    """Deactivate a ring profile and erase its stored access token."""
    ring = db.query(RingDevice).filter(RingDevice.id == ring_id, RingDevice.is_active == True).first()
    if not ring:
        raise HTTPException(status_code=404, detail="Ring device not found.")

    if ring.auth_type == "oauth":
        access = decrypt_token(ring.pat_token)
        if access:
            await oura_oauth.revoke(access)
    ring.is_active = False
    ring.pat_token = ""  # don't keep credentials for removed rings
    ring.refresh_token = None
    ring.token_expires_at = None
    db.commit()
    return {"message": f"Ring '{ring.label}' removed."}


# ---------------------------------------------------------------------------
# Oura OAuth2 ("Connect with Oura")
# ---------------------------------------------------------------------------
class OAuthStart(BaseModel):
    label: str = Field(default="Oura Ring", max_length=200)
    emoji: str = Field(default="💍", max_length=32)
    color_tag: str = Field(default="teal", max_length=20)
    ring_id: Optional[int] = None  # reconnect / convert an existing ring

    @field_validator("label")
    @classmethod
    def _label(cls, v: str) -> str:
        return _clean_text(v, 100) or "Oura Ring"

    @field_validator("emoji")
    @classmethod
    def _emoji(cls, v: str) -> str:
        return _clean_text(v, 10) or "💍"

    @field_validator("color_tag")
    @classmethod
    def _color(cls, v: str) -> str:
        v = v.strip().lower() or "teal"
        if v not in ALLOWED_COLOR_TAGS:
            raise ValueError(f"color_tag must be one of: {', '.join(sorted(ALLOWED_COLOR_TAGS))}")
        return v


class OAuthComplete(BaseModel):
    redirect_url: str = Field(min_length=10, max_length=4096)


def _redirect_uri(request: Request, cfg: "oura_oauth.OAuthConfig") -> str:
    if cfg.redirect_uri:
        return cfg.redirect_uri
    base = str(request.base_url).rstrip("/")
    return base + oura_oauth.CALLBACK_PATH


@app.get("/api/oauth/config")
async def oauth_config(request: Request):
    cfg = oura_oauth.load_config()
    return {
        "enabled": cfg.enabled,
        "redirect_uri": _redirect_uri(request, cfg),
        "redirect_uri_configured": bool(cfg.redirect_uri),
    }


@app.post("/api/oauth/start")
async def oauth_start(payload: OAuthStart, request: Request, db: Session = Depends(get_db)):
    """Returns the Oura authorization URL the browser should be sent to."""
    cfg = oura_oauth.load_config()
    if not cfg.enabled:
        raise HTTPException(status_code=400, detail="Oura OAuth is not configured. Set OURA_CLIENT_ID and OURA_CLIENT_SECRET.")
    if payload.ring_id is not None and not _get_ring(db, payload.ring_id):
        raise HTTPException(status_code=404, detail="Ring profile not found.")
    url = oura_oauth.build_authorize_url(
        cfg, _redirect_uri(request, cfg),
        label=payload.label, emoji=payload.emoji, color_tag=payload.color_tag, ring_id=payload.ring_id,
    )
    return {"authorize_url": url}


async def _finish_oauth(code: Optional[str], state: Optional[str], error: Optional[str], db: Session) -> RingDevice:
    pending = oura_oauth.pending_store.pop(state)
    if error:
        raise oura_oauth.OAuthError("Access was not granted on Oura's page." if error == "access_denied"
                                    else "Oura reported an authorization error. Please try again.")
    if pending is None:
        raise oura_oauth.OAuthError("This authorization link has expired or was already used. Please start again.")
    if not code or len(code) > 512:
        raise oura_oauth.OAuthError("Oura did not return an authorization code.")

    cfg = oura_oauth.load_config()
    try:
        tokens = await oura_oauth.exchange_code(cfg, code, pending)
    except oura_oauth.OAuthError as e:
        if not e.reauth:  # network blip / 5xx: let the user simply retry
            oura_oauth.pending_store.restore(state, pending)
        raise

    if pending.ring_id is not None:
        ring = _get_ring(db, pending.ring_id)
        if not ring:
            raise oura_oauth.OAuthError("The ring being reconnected no longer exists.")
    else:
        ring = RingDevice(label=pending.label, emoji=pending.emoji, color_tag=pending.color_tag,
                          purchase_date="", target_days=7.0, pat_token="",
                          hardware_type="Oura Ring", firmware_version="Latest", is_active=True)
        db.add(ring)
    _store_oauth_tokens(ring, tokens)
    db.commit()
    db.refresh(ring)

    # Initial (or catch-up) history sync; also fills in hardware metadata.
    _last_sync_attempt.pop(ring.id, None)
    await sync_ring(ring, db, days_back=None)
    return ring


@app.get(oura_oauth.CALLBACK_PATH, include_in_schema=False)
async def oauth_callback(code: Optional[str] = None, state: Optional[str] = None,
                         error: Optional[str] = None, db: Session = Depends(get_db)):
    """Oura redirects here after the user approves (or denies) access."""
    try:
        ring = await _finish_oauth(code, state, error, db)
    except oura_oauth.OAuthError as e:
        return RedirectResponse(f"/?oauth_error={quote(str(e))}", status_code=303)
    return RedirectResponse(f"/?oauth=connected&ring_id={ring.id}", status_code=303)


@app.post("/api/oauth/complete")
async def oauth_complete(payload: OAuthComplete, db: Session = Depends(get_db)):
    """Manual fallback: paste the full URL Oura redirected to (when it couldn't load)."""
    query = parse_qs(urlsplit(payload.redirect_url.strip()).query)
    first = lambda k: (query.get(k) or [None])[0]
    try:
        ring = await _finish_oauth(first("code"), first("state"), first("error"), db)
    except oura_oauth.OAuthError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"message": f"Connected '{ring.label}' with Oura.", "ring": {"id": ring.id, "label": ring.label}}


def _load_logs(db: Session, ring: Optional[RingDevice], start: datetime, end: datetime) -> list:
    """Battery samples in [start, end), oldest first. Falls back to the demo ring when there is no ring."""
    if not ring:
        logs, _ = demo.history(datetime.utcnow())
        return [log for log in logs if start <= log.timestamp < end]
    return db.query(BatteryLog).filter(
        BatteryLog.ring_id == ring.id,
        BatteryLog.timestamp >= start,
        BatteryLog.timestamp < end,
        BatteryLog.battery_level > 0
    ).order_by(BatteryLog.timestamp.asc()).all()


def _load_charges(db: Session, ring: Optional[RingDevice]) -> list:
    """Charge events, oldest first."""
    if not ring:
        return demo.history(datetime.utcnow())[1]
    return db.query(ChargeEvent).filter(ChargeEvent.ring_id == ring.id).order_by(ChargeEvent.start_time.asc()).all()


def _recent_discharge_rate(db: Session, ring_id: int) -> Optional[float]:
    """Measured drain over the last 72h, falling back to the last 30 days."""
    now = datetime.utcnow()
    for hours, min_hours in ((72, 6.0), (24 * 30, 6.0)):
        logs = db.query(BatteryLog).filter(
            BatteryLog.ring_id == ring_id,
            BatteryLog.timestamp >= now - timedelta(hours=hours),
            BatteryLog.battery_level > 0
        ).order_by(BatteryLog.timestamp.asc()).all()
        rate = compute_discharge_rate(logs, min_hours=min_hours)
        if rate is not None:
            return rate
    return None


def _drain_forecast(logs: list, level: Optional[int], rate: float, measured: bool) -> dict:
    """How long the battery lasts, from the ring's own drain curve or else from one flat rate."""
    curve = drain_curve(logs)
    learned = curve is not None
    if not learned:
        curve = [round(24.0 / rate, 4)] * 10
    full_days = hours_between(curve, 100) / 24.0
    hours_left = hours_between(curve, level) if level is not None else None
    return {
        "hours_per_percent": curve,
        "drain_curve_learned": learned,
        "full_charge_days": round(full_days, 1),
        "est_hours_remaining": int(hours_left) if hours_left is not None else None,
        "est_days_remaining": round(hours_left / 24.0, 1) if hours_left is not None else None,
        "battery_health_rating": health_rating(100.0 / full_days) if learned or measured else "Measuring…",
    }


def _curve_logs(db: Session, ring: Optional[RingDevice]) -> list:
    now = datetime.utcnow()
    return _load_logs(db, ring, now - timedelta(days=CURVE_DAYS), now + timedelta(days=1))


def _charge_interval_stats(events):
    durations = [ev.duration_minutes for ev in events if ev.duration_minutes and ev.duration_minutes > 0]
    avg_duration = int(round(sum(durations) / len(durations))) if durations else None
    avg_interval = None
    if len(events) >= 2:
        intervals = [
            (events[i + 1].start_time - events[i].start_time).total_seconds() / 86400.0
            for i in range(len(events) - 1)
        ]
        valid = [inv for inv in intervals if inv > 0.5]
        if valid:
            avg_interval = round(sum(valid) / len(valid), 1)
    return avg_interval, avg_duration


def _demo_metrics() -> dict:
    now = datetime.utcnow()
    logs, events = demo.history(now)
    latest = logs[-1]
    recent = [log for log in logs if log.timestamp >= now - timedelta(hours=72)]
    rate = compute_discharge_rate(recent, min_hours=6.0) or NOMINAL_DRAIN_RATE
    avg_interval, avg_duration = _charge_interval_stats(events)
    return {
        "ring_id": None,
        "label": demo.LABEL,
        "emoji": "💍",
        "color_tag": "teal",
        "purchase_date": logs[0].timestamp.strftime("%Y-%m-%d"),
        "target_days": 7.0,
        "battery_level": latest.battery_level,
        "battery_status": latest.battery_status,
        "is_charging": latest.is_charging,
        "discharge_rate_per_day": rate,
        "is_calculated": True,
        **_drain_forecast(_curve_logs(None, None), latest.battery_level, rate, True),
        "avg_charge_interval_days": avg_interval,
        "avg_charge_duration_minutes": avg_duration,
        "firmware_version": demo.FIRMWARE,
        "hardware_type": demo.HARDWARE,
        "last_synced": _iso(latest.timestamp),
        "activation_date": logs[0].timestamp.strftime("%b %d, %Y"),
        "auth_type": None,
        "needs_reauth": False,
        "is_mock": True,
    }


@app.get("/api/battery/metrics")
async def get_battery_metrics(ring_id: Optional[int] = Query(None), db: Session = Depends(get_db)):
    """Provides status, calculated discharge rate (%/day), remaining runtime, and health index for selected ring."""
    ring = _get_ring(db, ring_id)

    if not ring:
        return _demo_metrics()

    # Newly added ring with little data: try one sync, but never more than every 10 minutes.
    log_count = db.query(BatteryLog).filter(BatteryLog.ring_id == ring.id).count()
    last = _last_sync_attempt.get(ring.id)
    if log_count < 5 and (not last or datetime.utcnow() - last > AUTO_SYNC_COOLDOWN):
        await sync_ring(ring, db, days_back=None)

    latest_db = _latest_log(db, ring.id)
    measured = _recent_discharge_rate(db, ring.id) if latest_db else None
    discharge_rate = measured if measured is not None else NOMINAL_DRAIN_RATE
    level = latest_db.battery_level if latest_db else None

    activation_date = ""
    if ring.purchase_date:
        for fmt, out in (("%Y-%m-%d", "%b %d, %Y"), ("%Y-%m", "%b %Y")):
            try:
                activation_date = datetime.strptime(ring.purchase_date, fmt).strftime(out)
                break
            except ValueError:
                continue
        else:
            activation_date = ring.purchase_date

    events = _load_charges(db, ring)
    avg_interval, avg_duration = _charge_interval_stats(events)
    if avg_interval is None and measured is not None:
        avg_interval = round(100.0 / discharge_rate, 1)

    return {
        "ring_id": ring.id,
        "label": ring.label,
        "emoji": ring.emoji or "💍",
        "color_tag": ring.color_tag or "teal",
        "purchase_date": ring.purchase_date or "",
        "target_days": ring.target_days or 7.0,
        "battery_level": level,
        "battery_status": latest_db.battery_status if latest_db else None,
        "is_charging": latest_db.is_charging if latest_db else False,
        "discharge_rate_per_day": discharge_rate,
        "is_calculated": measured is not None,
        **_drain_forecast(_curve_logs(db, ring), level, discharge_rate, measured is not None),
        "avg_charge_interval_days": avg_interval,
        "avg_charge_duration_minutes": avg_duration,
        "firmware_version": (latest_db.firmware_version if latest_db else None) or ring.firmware_version or "Latest",
        "hardware_type": (latest_db.hardware_type if latest_db else None) or ring.hardware_type or "Oura Ring",
        "last_synced": _iso(latest_db.timestamp) if latest_db else None,
        "activation_date": activation_date,
        "auth_type": ring.auth_type or "pat",
        "needs_reauth": ring.auth_status == "reauth_required",
        "is_mock": False
    }


@app.get("/api/battery/history")
async def get_battery_history(
    ring_id: Optional[int] = Query(None),
    days: int = Query(14, ge=1, le=3650),
    start_date: Optional[str] = Query(None, max_length=10),
    end_date: Optional[str] = Query(None, max_length=10),
    db: Session = Depends(get_db),
):
    ring = _get_ring(db, ring_id)
    start, end = _resolve_range(days, start_date, end_date)
    span_days = max(1, (end - start).days)

    logs = _load_logs(db, ring, start, end)

    # Downsample so the chart stays responsive on long ranges.
    if span_days > 7 and len(logs) > 100:
        # Keep each day's min and max (in chronological order) to preserve the sawtooth shape.
        daily_logs = defaultdict(list)
        for log in logs:
            daily_logs[log.timestamp.date()].append(log)
        downsampled = []
        for _day, day_logs in sorted(daily_logs.items()):
            min_log = min(day_logs, key=lambda x: x.battery_level)
            max_log = max(day_logs, key=lambda x: x.battery_level)
            pair = sorted({min_log.id: min_log, max_log.id: max_log}.values(), key=lambda x: x.timestamp)
            downsampled.extend(pair)
        if downsampled and logs[-1] is not downsampled[-1]:
            downsampled.append(logs[-1])
        logs = downsampled
    elif len(logs) > 500:
        step = max(1, len(logs) // 500)
        downsampled = logs[::step]
        if downsampled[-1] is not logs[-1]:
            downsampled.append(logs[-1])
        logs = downsampled

    return {
        "history": [
            {
                "timestamp": _iso(log.timestamp),
                "battery_level": log.battery_level,
                "battery_status": log.battery_status
            }
            for log in logs
        ],
        "is_mock": ring is None
    }


@app.get("/api/battery/drain_rate_history")
async def get_drain_rate_history(
    ring_id: Optional[int] = Query(None),
    days: int = Query(14, ge=1, le=3650),
    start_date: Optional[str] = Query(None, max_length=10),
    end_date: Optional[str] = Query(None, max_length=10),
    db: Session = Depends(get_db)
):
    """Daily measured battery drain rate (%/day). Days without enough discharge data are null."""
    ring = _get_ring(db, ring_id)
    start, end = _resolve_range(days, start_date, end_date)
    start_day = start.date()
    end_day = (end - timedelta(microseconds=1)).date()

    logs = _load_logs(db, ring, datetime.combine(start_day, datetime.min.time()), end)
    if not logs:
        return {"daily_drain": [], "is_mock": ring is None}

    curve = drain_curve(_curve_logs(db, ring))
    logs_by_date = defaultdict(list)
    for log in logs:
        logs_by_date[log.timestamp.date()].append(log)

    # Don't pad the chart with empty days before the ring's first sample.
    first_day = max(start_day, logs[0].timestamp.date())
    daily_series = []
    day = first_day
    while day <= end_day:
        rate = compute_discharge_rate(logs_by_date.get(day, []), min_hours=MIN_DAILY_HOURS)
        daily_series.append({
            "date": day.isoformat(),
            "display_date": day.strftime("%b %d"),
            "drain_rate_per_day": rate,
            # What this ring normally uses at the battery levels it had that day
            "usual_rate_per_day": usual_rate(logs_by_date[day], curve) if rate and curve else None,
            "est_days_runtime": round(100.0 / rate, 1) if rate else None,
            "status": drain_status(rate) if rate is not None else "No data"
        })
        day += timedelta(days=1)

    return {"daily_drain": daily_series, "is_mock": ring is None}


@app.get("/api/battery/charges")
async def get_charge_events(ring_id: Optional[int] = Query(None), db: Session = Depends(get_db)):
    ring = _get_ring(db, ring_id)

    events = _load_charges(db, ring)
    formatted = []
    for ev in events:
        speed = 0.0
        if ev.duration_minutes and ev.duration_minutes > 0 and ev.end_level is not None and ev.start_level is not None:
            speed = round(((ev.end_level - ev.start_level) / ev.duration_minutes) * 60.0, 1)
        formatted.append({
            "id": ev.id,
            "start_time": _iso(ev.start_time),
            "end_time": _iso(ev.end_time),
            "start_level": ev.start_level,
            "end_level": ev.end_level,
            "duration_minutes": ev.duration_minutes,
            "charge_speed_pct_per_hr": speed
        })
    formatted.reverse()  # newest first

    avg_interval_days, avg_duration_mins = _charge_interval_stats(events)
    return {
        "charges": formatted,
        "avg_charge_interval_days": avg_interval_days,
        "avg_charge_duration_minutes": avg_duration_mins,
        "is_mock": ring is None
    }


@app.get("/api/rings/comparison")
async def get_multi_ring_comparison(db: Session = Depends(get_db)):
    """Side-by-side battery health comparison for all registered active rings."""
    rings = db.query(RingDevice).filter(RingDevice.is_active == True).order_by(RingDevice.id.asc()).all()
    comparison = []
    for r in rings:
        latest = _latest_log(db, r.id)
        measured = _recent_discharge_rate(db, r.id) if latest else None
        rate = measured if measured is not None else NOMINAL_DRAIN_RATE
        level = latest.battery_level if latest else None
        comparison.append({
            "ring_id": r.id,
            "label": r.label,
            "emoji": r.emoji or "💍",
            "color_tag": r.color_tag or "teal",
            "hardware_type": r.hardware_type or "Oura Ring",
            "battery_level": level,
            "battery_status": latest.battery_status if latest else None,
            "is_charging": latest.is_charging if latest else False,
            "discharge_rate_per_day": rate,
            "is_calculated": measured is not None,
            **_drain_forecast(_curve_logs(db, r), level, rate, measured is not None),
            "last_synced": _iso(latest.timestamp) if latest else None
        })
    return {"comparison": comparison}


@app.get("/api/export/csv")
async def export_battery_logs_csv(ring_id: Optional[int] = Query(None), db: Session = Depends(get_db)):
    """Generates and downloads a CSV export of battery telemetry logs."""
    query = db.query(BatteryLog, RingDevice).join(RingDevice, BatteryLog.ring_id == RingDevice.id)
    if ring_id:
        query = query.filter(BatteryLog.ring_id == ring_id)
    logs = query.order_by(BatteryLog.timestamp.desc()).all()

    csv_data = build_csv(
        ["Log ID", "Ring Label", "Timestamp (UTC)", "Battery Level (%)", "Battery Status", "Is Charging", "Hardware Type", "Firmware Version"],
        (
            [
                log.id,
                ring.label,
                _iso(log.timestamp),
                log.battery_level,
                log.battery_status,
                log.is_charging,
                log.hardware_type or ring.hardware_type,
                log.firmware_version or ring.firmware_version,
            ]
            for log, ring in logs
        ),
    )
    filename = f"oura_battery_logs_{datetime.utcnow().strftime('%Y%m%d')}.csv"
    return Response(
        content=csv_data,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'}
    )
