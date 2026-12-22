"""Password/PIN hashing and session token helpers."""

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

PBKDF2_ITERATIONS = 120_000


def hash_secret(secret: str) -> str:
    """Hash a password or PIN with a random 16-byte salt using PBKDF2-SHA256."""
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        secret.encode("utf-8"),
        salt.encode("utf-8"),
        PBKDF2_ITERATIONS,
    ).hex()
    return f"{salt}${digest}"


def verify_secret(secret: str, stored_hash: str) -> bool:
    """Verify a plaintext password or PIN against a stored salt$digest hash."""
    try:
        salt, expected_digest = stored_hash.split("$", 1)
    except ValueError:
        return False
    actual_digest = hashlib.pbkdf2_hmac(
        "sha256",
        secret.encode("utf-8"),
        salt.encode("utf-8"),
        PBKDF2_ITERATIONS,
    ).hex()
    return hmac.compare_digest(actual_digest, expected_digest)


def generate_token() -> str:
    """Generate a cryptographically random bearer session token."""
    return secrets.token_urlsafe(32)


def expiry_timestamp(hours: int = 24) -> str:
    """Return an ISO-8601 UTC timestamp for session expiration."""
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")


def utc_now_str() -> str:
    """Return current UTC timestamp formatted consistently with SQLite datetime('now')."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
