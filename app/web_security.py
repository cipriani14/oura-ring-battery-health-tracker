"""HTTP-layer protections: optional login, CSRF origin checks and security headers."""
import base64
import binascii
import logging
import os
import secrets
import time
from collections import defaultdict, deque
from typing import Deque, Dict, Iterable, Optional, Set
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse, Response

logger = logging.getLogger("oura_tracker.web_security")

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
PUBLIC_PATHS = {"/healthz"}
DOCS_PATHS = {"/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"}

CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "font-src 'self'; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)


def _split_env_list(name: str) -> Set[str]:
    raw = os.getenv(name, "")
    return {item.strip().lower() for item in raw.split(",") if item.strip()}


class AuthConfig:
    def __init__(self) -> None:
        self.username = os.getenv("AUTH_USERNAME", "admin")
        self.password = os.getenv("AUTH_PASSWORD", "")
        self.max_failures = int(os.getenv("AUTH_MAX_FAILURES", "10"))
        self.lockout_seconds = int(os.getenv("AUTH_LOCKOUT_SECONDS", "300"))

    @property
    def enabled(self) -> bool:
        return bool(self.password)


class FailedLoginTracker:
    """Very small in-memory brute-force throttle keyed by client IP."""

    def __init__(self) -> None:
        self._failures: Dict[str, Deque[float]] = defaultdict(deque)

    def _prune(self, key: str, window: int) -> Deque[float]:
        q = self._failures[key]
        cutoff = time.monotonic() - window
        while q and q[0] < cutoff:
            q.popleft()
        return q

    def is_locked(self, key: str, limit: int, window: int) -> bool:
        return len(self._prune(key, window)) >= limit

    def record_failure(self, key: str) -> None:
        self._failures[key].append(time.monotonic())

    def reset(self, key: str) -> None:
        self._failures.pop(key, None)


_failed_logins = FailedLoginTracker()


def _check_basic_auth(header: Optional[str], cfg: AuthConfig) -> bool:
    if not header or not header.lower().startswith("basic "):
        return False
    try:
        decoded = base64.b64decode(header[6:].strip(), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return False
    username, sep, password = decoded.partition(":")
    if not sep:
        return False
    user_ok = secrets.compare_digest(username.encode("utf-8"), cfg.username.encode("utf-8"))
    pass_ok = secrets.compare_digest(password.encode("utf-8"), cfg.password.encode("utf-8"))
    return user_ok and pass_ok


def _origin_allowed(request: Request, extra_origins: Iterable[str]) -> bool:
    origin = request.headers.get("origin")
    if origin is None:
        referer = request.headers.get("referer")
        if referer is None:
            # Non-browser client (curl, scripts). Browsers always send Origin on
            # cross-site POST/PUT/DELETE, so this does not open a CSRF hole.
            return True
        origin = referer
    if origin == "null":
        return False
    parts = urlsplit(origin)
    origin_host = (parts.netloc or "").lower()
    if not origin_host:
        return False
    if f"{parts.scheme}://{origin_host}" in extra_origins:
        return True
    allowed_hosts = {(request.headers.get("host") or "").lower()}
    forwarded = request.headers.get("x-forwarded-host")
    if forwarded:
        allowed_hosts.update(h.strip().lower() for h in forwarded.split(","))
    return origin_host in allowed_hosts


def _apply_security_headers(response: Response, path: str) -> None:
    headers = response.headers
    headers.setdefault("X-Content-Type-Options", "nosniff")
    headers.setdefault("X-Frame-Options", "DENY")
    headers.setdefault("Referrer-Policy", "no-referrer")
    headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
    headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    if path not in DOCS_PATHS:
        headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
    if path.startswith("/api/"):
        headers.setdefault("Cache-Control", "no-store")


def install(app) -> AuthConfig:
    """Registers the security middleware on the FastAPI app."""
    cfg = AuthConfig()
    extra_origins = _split_env_list("ALLOWED_ORIGINS")

    if cfg.enabled:
        logger.info("Dashboard login enabled for user '%s'.", cfg.username)
    else:
        logger.warning(
            "AUTH_PASSWORD is not set: the dashboard and API are reachable WITHOUT a password by anyone "
            "who can reach this port. Set AUTH_PASSWORD before exposing the app beyond localhost."
        )

    @app.middleware("http")
    async def security_middleware(request: Request, call_next):
        path = request.url.path

        if path not in PUBLIC_PATHS and cfg.enabled:
            client_ip = request.client.host if request.client else "unknown"
            if _failed_logins.is_locked(client_ip, cfg.max_failures, cfg.lockout_seconds):
                resp = JSONResponse({"detail": "Too many failed login attempts. Try again later."}, status_code=429)
                resp.headers["Retry-After"] = str(cfg.lockout_seconds)
                _apply_security_headers(resp, path)
                return resp
            auth_header = request.headers.get("authorization")
            if not _check_basic_auth(auth_header, cfg):
                if auth_header:
                    _failed_logins.record_failure(client_ip)
                resp = JSONResponse({"detail": "Authentication required."}, status_code=401)
                resp.headers["WWW-Authenticate"] = 'Basic realm="Oura Battery Tracker", charset="UTF-8"'
                _apply_security_headers(resp, path)
                return resp
            _failed_logins.reset(client_ip)

        if request.method not in SAFE_METHODS and not _origin_allowed(request, extra_origins):
            logger.warning("Blocked cross-origin %s %s (Origin=%s)", request.method, path, request.headers.get("origin"))
            resp = JSONResponse({"detail": "Cross-origin request blocked."}, status_code=403)
            _apply_security_headers(resp, path)
            return resp

        response = await call_next(request)
        _apply_security_headers(response, path)
        return response

    return cfg
