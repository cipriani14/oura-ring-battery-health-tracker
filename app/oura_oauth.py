"""Oura OAuth2 (authorization-code + PKCE) support.

Oura deprecated Personal Access Tokens; new users must authorize the app via
OAuth2. Docs: https://cloud.ouraring.com/docs/authentication

Configuration (environment):
  OURA_CLIENT_ID / OURA_CLIENT_SECRET  from https://developer.ouraring.com/applications
  OURA_REDIRECT_URI                   must exactly match a redirect URI registered there.
                                      Oura only allows http:// for localhost, so use
                                      http://localhost:8899/oauth/callback (copy-paste finish)
                                      or an HTTPS address that reaches this app (automatic).
  OURA_OAUTH_SCOPES                   optional space-separated scopes; blank uses the scopes
                                      enabled on the app in Oura's developer portal
"""
import base64
import hashlib
import logging
import os
import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Dict, Optional
from urllib.parse import urlencode

import httpx

from app.version import USER_AGENT

logger = logging.getLogger("oura_tracker.oauth")

AUTHORIZE_URL = "https://cloud.ouraring.com/oauth/authorize"
TOKEN_URL = "https://api.ouraring.com/oauth/token"
REVOKE_URL = "https://api.ouraring.com/oauth/revoke"
CALLBACK_PATH = "/oauth/callback"

STATE_TTL_SECONDS = 15 * 60
# Refresh a little before expiry so a sync never starts with a token about to lapse.
REFRESH_MARGIN = timedelta(minutes=5)


class OAuthError(Exception):
    """Raised for user-facing OAuth failures. ``reauth`` means the grant is dead."""

    def __init__(self, message: str, reauth: bool = False):
        super().__init__(message)
        self.reauth = reauth


@dataclass
class OAuthConfig:
    client_id: str
    client_secret: str
    redirect_uri: str  # may be "" -> derived from the request
    scopes: str

    @property
    def enabled(self) -> bool:
        return bool(self.client_id and self.client_secret)


def load_config() -> OAuthConfig:
    return OAuthConfig(
        client_id=os.getenv("OURA_CLIENT_ID", "").strip(),
        client_secret=os.getenv("OURA_CLIENT_SECRET", "").strip(),
        redirect_uri=os.getenv("OURA_REDIRECT_URI", "").strip(),
        # Blank = Oura grants the scopes enabled for the app in its developer portal.
        scopes=" ".join(os.getenv("OURA_OAUTH_SCOPES", "").split()),
    )


@dataclass
class PendingAuth:
    code_verifier: str
    redirect_uri: str
    label: str
    emoji: str
    color_tag: str
    ring_id: Optional[int]  # set when reconnecting an existing ring
    created: float = field(default_factory=time.monotonic)


class PendingStore:
    """In-memory, single-use store for in-flight authorizations keyed by ``state``."""

    def __init__(self) -> None:
        self._items: Dict[str, PendingAuth] = {}

    def _prune(self) -> None:
        cutoff = time.monotonic() - STATE_TTL_SECONDS
        for key in [k for k, v in self._items.items() if v.created < cutoff]:
            del self._items[key]

    def add(self, pending: PendingAuth) -> str:
        self._prune()
        if len(self._items) > 100:  # bound memory if someone spams /start
            oldest = min(self._items, key=lambda k: self._items[k].created)
            del self._items[oldest]
        state = secrets.token_urlsafe(32)
        self._items[state] = pending
        return state

    def pop(self, state: Optional[str]) -> Optional[PendingAuth]:
        self._prune()
        if not state:
            return None
        return self._items.pop(state, None)

    def restore(self, state: str, pending: PendingAuth) -> None:
        """Puts an authorization back after a transient failure so it can be retried."""
        self._items[state] = pending

    def clear(self) -> None:
        self._items.clear()


pending_store = PendingStore()


def _pkce_pair() -> tuple:
    verifier = secrets.token_urlsafe(64)[:96]  # 43-128 chars of [A-Za-z0-9-_]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
    return verifier, challenge


def build_authorize_url(cfg: OAuthConfig, redirect_uri: str, *, label: str, emoji: str,
                        color_tag: str, ring_id: Optional[int]) -> str:
    verifier, challenge = _pkce_pair()
    state = pending_store.add(PendingAuth(
        code_verifier=verifier, redirect_uri=redirect_uri, label=label,
        emoji=emoji, color_tag=color_tag, ring_id=ring_id,
    ))
    params = {
        "response_type": "code",
        "client_id": cfg.client_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if cfg.scopes:
        params["scope"] = cfg.scopes
    return f"{AUTHORIZE_URL}?{urlencode(params)}"


@dataclass
class TokenSet:
    access_token: str
    refresh_token: Optional[str]
    expires_at: Optional[datetime]


def _parse_token_response(resp: httpx.Response) -> TokenSet:
    if resp.status_code != 200:
        error = ""
        try:
            error = str(resp.json().get("error", ""))
        except ValueError:
            pass
        logger.warning("Oura token endpoint returned HTTP %s (%s)", resp.status_code, error or "no error code")
        dead_grant = resp.status_code in (400, 401) and error in ("invalid_grant", "invalid_client", "unauthorized_client", "")
        raise OAuthError(
            "Oura rejected the authorization. Please connect the ring again." if dead_grant
            else f"Oura token request failed (HTTP {resp.status_code}). Please try again.",
            reauth=dead_grant,
        )
    try:
        body = resp.json()
        access = str(body["access_token"])
    except (ValueError, KeyError, TypeError):
        raise OAuthError("Oura returned an unexpected token response.")
    expires_in = body.get("expires_in")
    expires_at = None
    if isinstance(expires_in, (int, float)) and expires_in > 0:
        expires_at = datetime.utcnow() + timedelta(seconds=int(expires_in))
    refresh = body.get("refresh_token")
    return TokenSet(access_token=access, refresh_token=str(refresh) if refresh else None, expires_at=expires_at)


async def _post_token(cfg: OAuthConfig, data: Dict[str, str]) -> TokenSet:
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                TOKEN_URL,
                data=data,
                auth=(cfg.client_id, cfg.client_secret),
                headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            )
    except httpx.HTTPError as e:
        logger.warning("Network error contacting Oura token endpoint: %s", type(e).__name__)
        raise OAuthError("Could not reach Oura to complete authorization. Please try again.")
    return _parse_token_response(resp)


async def exchange_code(cfg: OAuthConfig, code: str, pending: PendingAuth) -> TokenSet:
    return await _post_token(cfg, {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": pending.redirect_uri,
        "code_verifier": pending.code_verifier,
    })


async def refresh_tokens(cfg: OAuthConfig, refresh_token: str) -> TokenSet:
    return await _post_token(cfg, {"grant_type": "refresh_token", "refresh_token": refresh_token})


async def revoke(access_token: str) -> None:
    """Best-effort revocation when a ring is removed."""
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            await client.get(REVOKE_URL, params={"access_token": access_token}, headers={"User-Agent": USER_AGENT})
    except httpx.HTTPError:
        logger.info("Could not revoke Oura access token (ignored).")


def needs_refresh(expires_at: Optional[datetime]) -> bool:
    return expires_at is not None and datetime.utcnow() >= expires_at - REFRESH_MARGIN
