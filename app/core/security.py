"""Security primitives: Fernet cipher, Argon2id/PBKDF2 hashing, JWT tokens, and HMAC."""

import base64
import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol, runtime_checkable

import jwt
from cryptography.fernet import Fernet, InvalidToken
from fastapi.security import OAuth2PasswordBearer
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher

from app.core.exceptions import UnauthorizedError, ValidationError

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/token", auto_error=False)


class CipherService:
    """Symmetric Fernet encryption service for stored API credentials and secrets."""

    def __init__(self, key: str) -> None:
        if not key:
            raise ValueError("CipherService requires a non-empty Fernet key.")
        self._fernet = Fernet(key.encode("ascii"))

    def encrypt(self, plaintext: str) -> str:
        """Encrypt UTF-8 plaintext into URL-safe base64 ciphertext."""
        if not plaintext:
            return ""
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")

    def decrypt(self, ciphertext: str) -> str:
        """Decrypt Fernet ciphertext; raises ValidationError on tampered/invalid tokens."""
        if not ciphertext:
            return ""
        try:
            return self._fernet.decrypt(ciphertext.encode("ascii")).decode("utf-8")
        except InvalidToken as exc:
            raise ValidationError(
                "Invalid or corrupted encrypted secret.", code="invalid_cipher"
            ) from exc


@runtime_checkable
class PasswordHasherProtocol(Protocol):
    """Segregated password hashing/verification contract."""

    def hash(self, password: str) -> str: ...
    def verify_and_check_rehash(
        self, password: str, stored_hash: str
    ) -> tuple[bool, str | None]: ...


class HybridArgon2Hasher:
    """Argon2id primary hasher with transparent legacy Django PBKDF2-SHA256 verification."""

    def __init__(self) -> None:
        self._ph = PasswordHash((Argon2Hasher(),))

    def hash(self, password: str) -> str:
        """Hash password with Argon2id."""
        return self._ph.hash(password)

    def verify_and_check_rehash(self, password: str, stored_hash: str) -> tuple[bool, str | None]:
        """Verify password; if valid via legacy PBKDF2, return upgraded Argon2id hash."""
        if stored_hash.startswith("pbkdf2_sha256$"):
            valid = self._verify_django_pbkdf2(password, stored_hash)
            return (True, self.hash(password)) if valid else (False, None)

        try:
            valid, updated = self._ph.verify_and_update(password, stored_hash)
        except Exception:
            return (False, None)
        return valid, updated

    @staticmethod
    def _verify_django_pbkdf2(password: str, stored_hash: str) -> bool:
        parts = stored_hash.split("$", maxsplit=3)
        if len(parts) != 4:
            return False
        _algo, iter_str, salt, expected_b64 = parts
        try:
            iterations = int(iter_str)
        except ValueError:
            return False
        derived = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations
        )
        candidate_b64 = base64.b64encode(derived).decode("ascii").strip()
        return hmac.compare_digest(candidate_b64, expected_b64)


class PyJWTProvider:
    """Issues and verifies signed JWT access tokens and opaque refresh token pairs."""

    def __init__(
        self,
        *,
        secret_key: str,
        algorithm: str = "HS256",
        access_ttl_minutes: int = 30,
    ) -> None:
        self._secret_key = secret_key
        self._algorithm = algorithm
        self._access_ttl = timedelta(minutes=access_ttl_minutes)

    def create_access_token(
        self,
        *,
        subject: str,
        role: str,
        extra_claims: dict[str, Any] | None = None,
    ) -> str:
        now = datetime.now(UTC)
        payload: dict[str, Any] = {
            "sub": subject,
            "role": role,
            "type": "access",
            "iat": now,
            "exp": now + self._access_ttl,
            "jti": secrets.token_urlsafe(12),
        }
        if extra_claims:
            payload.update(extra_claims)
        return jwt.encode(payload, self._secret_key, algorithm=self._algorithm)

    def decode_access_token(self, token: str) -> dict[str, Any]:
        """Decode and validate JWT access token."""
        try:
            payload = jwt.decode(token, self._secret_key, algorithms=[self._algorithm])
        except jwt.ExpiredSignatureError as exc:
            raise UnauthorizedError("Access token expired.", code="token_expired") from exc
        except jwt.InvalidTokenError as exc:
            raise UnauthorizedError("Invalid access token.", code="invalid_token") from exc

        if payload.get("type") != "access" or not payload.get("sub"):
            raise UnauthorizedError("Invalid token claims.", code="invalid_token")
        return payload

    @staticmethod
    def generate_refresh_token() -> tuple[str, str]:
        """Return (raw_token, sha256_hex_digest) for safe DB storage."""
        raw = secrets.token_urlsafe(48)
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        return raw, digest

    @staticmethod
    def hash_refresh_token(raw_token: str) -> str:
        return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def verify_hmac_sha256_signature(
    *,
    raw_body: bytes,
    secret: str,
    header_signature: str | None,
    prefix: Literal["sha256=", ""] = "sha256=",
) -> bool:
    """Constant-time webhook HMAC-SHA256 verification over exact raw request bytes."""
    if not secret or not header_signature:
        return False
    expected = prefix + hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header_signature.strip())
