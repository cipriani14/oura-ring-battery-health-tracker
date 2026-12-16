"""Token encryption-at-rest and secret handling.

Personal Access Tokens are encrypted with Fernet (AES-128-CBC + HMAC-SHA256,
from the `cryptography` package). The key comes from, in order:

1. ``SECRET_KEY`` / ``ENCRYPTION_KEY`` environment variables, or
2. a random key generated on first start and persisted (mode 0600) next to the
   SQLite database (``SECRET_KEY_FILE`` overrides the location).

Older releases stored tokens with a reversible XOR scheme (prefix ``enc_v1:``)
keyed by a hard-coded public default. Those values are still readable so they
can be transparently re-encrypted as ``enc_v2:`` on startup.
"""
import os
import base64
import hashlib
import logging
import secrets
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken

logger = logging.getLogger("oura_tracker.security")

V1_PREFIX = "enc_v1:"
V2_PREFIX = "enc_v2:"

# Hard-coded default used by <= v1.0.1. Kept ONLY to decrypt legacy values.
_LEGACY_DEFAULT_SECRET = "oura_tracker_default_secret_key_2026"

_fernet: Optional[Fernet] = None


def _env_secret() -> Optional[str]:
    value = os.getenv("SECRET_KEY") or os.getenv("ENCRYPTION_KEY")
    return value.strip() if value and value.strip() else None


def _default_key_file() -> str:
    explicit = os.getenv("SECRET_KEY_FILE")
    if explicit:
        return explicit
    db_url = os.getenv("DATABASE_URL", "sqlite:///./oura_tracker.db")
    if db_url.startswith("sqlite:///"):
        db_dir = os.path.dirname(db_url.replace("sqlite:///", "", 1)) or "."
        return os.path.join(db_dir, ".oura_tracker_secret.key")
    return os.path.abspath(".oura_tracker_secret.key")


def _load_or_create_key_file(path: str) -> str:
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as fh:
            value = fh.read().strip()
        if value:
            return value
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    value = secrets.token_urlsafe(48)
    # Create with restrictive permissions; fail if a concurrent process won the race.
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read().strip()
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(value)
    logger.info("Generated a new token-encryption key at %s (back this file up with your database).", path)
    return value


def _derive_fernet_key(secret: str) -> bytes:
    # Fernet needs 32 url-safe base64 bytes. Accept a native Fernet key as-is,
    # otherwise derive one from the provided secret string.
    try:
        raw = base64.urlsafe_b64decode(secret.encode("utf-8"))
        if len(raw) == 32:
            return secret.encode("utf-8")
    except Exception:
        pass
    digest = hashlib.sha256(b"oura-tracker-token-key:" + secret.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest)


def _get_fernet() -> Fernet:
    global _fernet
    if _fernet is None:
        secret = _env_secret() or _load_or_create_key_file(_default_key_file())
        _fernet = Fernet(_derive_fernet_key(secret))
    return _fernet


def reset_key_cache() -> None:
    """Forget the cached key (used by tests and after config changes)."""
    global _fernet
    _fernet = None


def mask_token(token: Optional[str]) -> str:
    """Masks an API token for logging and UI display (e.g. 'ABCD...4a2b')."""
    if not token:
        return "Not Configured"
    token_str = str(token).strip()
    if len(token_str) <= 12:
        return "********"
    return f"{token_str[:4]}...{token_str[-4:]}"


def is_current_format(value: Optional[str]) -> bool:
    return bool(value) and str(value).startswith(V2_PREFIX)


def encrypt_token(token: Optional[str]) -> str:
    """Encrypts a Personal Access Token for storage at rest."""
    if not token:
        return ""
    token_str = str(token).strip()
    if token_str.startswith(V2_PREFIX):
        return token_str
    if token_str.startswith(V1_PREFIX):
        token_str = _decrypt_legacy_v1(token_str) or ""
        if not token_str:
            return ""
    return V2_PREFIX + _get_fernet().encrypt(token_str.encode("utf-8")).decode("utf-8")


def _decrypt_legacy_v1(value: str) -> Optional[str]:
    raw = base64.urlsafe_b64decode(value[len(V1_PREFIX):].encode("utf-8"))
    candidates = [s for s in (_env_secret(), _LEGACY_DEFAULT_SECRET) if s]
    for secret in candidates:
        key = hashlib.sha256(secret.encode("utf-8")).digest()
        plain = bytes(b ^ key[i % len(key)] for i, b in enumerate(raw))
        try:
            text = plain.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if text.isprintable():
            return text
    return None


def decrypt_token(encrypted_token: Optional[str]) -> str:
    """Decrypts a stored token. Returns "" if it cannot be decrypted."""
    if not encrypted_token:
        return ""
    value = str(encrypted_token).strip()
    try:
        if value.startswith(V2_PREFIX):
            return _get_fernet().decrypt(value[len(V2_PREFIX):].encode("utf-8")).decode("utf-8")
        if value.startswith(V1_PREFIX):
            return _decrypt_legacy_v1(value) or ""
    except (InvalidToken, ValueError):
        logger.error("Stored Oura token could not be decrypted. Was SECRET_KEY changed? Re-enter the token in Settings.")
        return ""
    # Unencrypted legacy value (migrated to v2 on startup).
    return value
