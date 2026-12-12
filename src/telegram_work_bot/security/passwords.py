"""Argon2id password handling and opaque-session secret utilities."""

from __future__ import annotations

import hashlib
import secrets

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError


class PasswordService:
    """Hash and verify passwords without exposing plaintext or implementation details."""

    def __init__(self, minimum_length: int = 12) -> None:
        self.minimum_length = minimum_length
        self._hasher = PasswordHasher(
            time_cost=3,
            memory_cost=65_536,
            parallelism=4,
            hash_len=32,
            salt_len=16,
            type=Type.ID,
        )
        self._dummy_hash = self._hasher.hash(secrets.token_urlsafe(24))

    def hash(self, password: str) -> str:
        self.validate(password)
        return self._hasher.hash(password)

    def verify(self, password_hash: str | None, password: str) -> tuple[bool, str | None]:
        candidate = password_hash or self._dummy_hash
        try:
            valid = self._hasher.verify(candidate, password)
        except (InvalidHashError, VerificationError):
            return False, None
        if password_hash is None:
            return False, None
        replacement = (
            self._hasher.hash(password) if self._hasher.check_needs_rehash(candidate) else None
        )
        return bool(valid), replacement

    def validate(self, password: str) -> None:
        if len(password) < self.minimum_length:
            raise ValueError(f"Password must contain at least {self.minimum_length} characters")
        if len(password) > 1024:
            raise ValueError("Password is too long")
        if password.isspace():
            raise ValueError("Password must not contain only whitespace")


def normalize_email(value: str) -> str:
    normalized = value.strip().casefold()
    if not normalized or len(normalized) > 320 or "@" not in normalized:
        raise ValueError("A valid email address is required")
    return normalized


def new_opaque_secret() -> str:
    return secrets.token_urlsafe(48)


def hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()
