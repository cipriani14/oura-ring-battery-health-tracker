import base64
import hashlib

from app import security


def _legacy_v1(token: str, secret: str = "oura_tracker_default_secret_key_2026") -> str:
    key = hashlib.sha256(secret.encode()).digest()
    raw = bytes(b ^ key[i % len(key)] for i, b in enumerate(token.encode()))
    return "enc_v1:" + base64.urlsafe_b64encode(raw).decode()


def test_roundtrip_uses_fernet():
    enc = security.encrypt_token("ABCDEFGHIJKLMNOP1234")
    assert enc.startswith("enc_v2:")
    assert "ABCDEFGHIJKLMNOP1234" not in enc
    assert security.decrypt_token(enc) == "ABCDEFGHIJKLMNOP1234"


def test_encryption_is_randomised():
    assert security.encrypt_token("same-token-value") != security.encrypt_token("same-token-value")


def test_legacy_v1_tokens_are_readable_and_upgraded():
    legacy = _legacy_v1("MYLEGACYTOKEN123")
    assert security.decrypt_token(legacy) == "MYLEGACYTOKEN123"
    upgraded = security.encrypt_token(legacy)
    assert upgraded.startswith("enc_v2:")
    assert security.decrypt_token(upgraded) == "MYLEGACYTOKEN123"


def test_tampered_ciphertext_returns_empty():
    enc = security.encrypt_token("ABCDEFGHIJKLMNOP1234")
    tampered = enc[:-4] + ("AAAA" if not enc.endswith("AAAA") else "BBBB")
    assert security.decrypt_token(tampered) == ""


def test_mask_token():
    assert security.mask_token(None) == "Not Configured"
    assert security.mask_token("short") == "********"
    assert security.mask_token("ABCDEFGHIJKLMNOP") == "ABCD...MNOP"
