from __future__ import annotations

import base64
import json
import os
import secrets
from collections.abc import Callable
from dataclasses import dataclass

from argon2 import PasswordHasher
from argon2.low_level import Type, hash_secret_raw
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from finance.config import KDF_PARAMS_PATH, SALT_PATH, ensure_data_dir

NONCE_SIZE = 12


@dataclass(frozen=True)
class KdfParams:
    time_cost: int
    memory_cost: int
    parallelism: int
    hash_len: int = 32

    def to_dict(self) -> dict[str, int]:
        return {
            "time_cost": self.time_cost,
            "memory_cost": self.memory_cost,
            "parallelism": self.parallelism,
            "hash_len": self.hash_len,
        }

    @classmethod
    def from_dict(cls, data: dict[str, int]) -> KdfParams:
        return cls(
            time_cost=int(data["time_cost"]),
            memory_cost=int(data["memory_cost"]),
            parallelism=int(data["parallelism"]),
            hash_len=int(data.get("hash_len", 32)),
        )


# Vaults created before kdf.json used these parameters.
LEGACY_KDF_PARAMS = KdfParams(time_cost=3, memory_cost=65536, parallelism=4)

# New vaults use stronger key derivation.
CURRENT_KDF_PARAMS = KdfParams(time_cost=4, memory_cost=65536, parallelism=4)


@dataclass(frozen=True)
class SessionKey:
    key: bytes
    salt: bytes


def _load_kdf_params() -> KdfParams:
    ensure_data_dir()
    if KDF_PARAMS_PATH.exists():
        data = json.loads(KDF_PARAMS_PATH.read_text(encoding="utf-8"))
        return KdfParams.from_dict(data)
    if SALT_PATH.exists():
        return LEGACY_KDF_PARAMS
    return CURRENT_KDF_PARAMS


def persist_kdf_params(params: KdfParams | None = None) -> None:
    ensure_data_dir()
    params = params or CURRENT_KDF_PARAMS
    KDF_PARAMS_PATH.write_text(json.dumps(params.to_dict(), indent=2), encoding="utf-8")
    os.chmod(KDF_PARAMS_PATH, 0o600)


def _read_or_create_salt() -> bytes:
    ensure_data_dir()
    if SALT_PATH.exists():
        return SALT_PATH.read_bytes()
    salt = secrets.token_bytes(16)
    SALT_PATH.write_bytes(salt)
    os.chmod(SALT_PATH, 0o600)
    return salt


def _derive_raw_key(password: str, salt: bytes, params: KdfParams) -> bytes:
    return hash_secret_raw(
        secret=password.encode("utf-8"),
        salt=salt,
        time_cost=params.time_cost,
        memory_cost=params.memory_cost,
        parallelism=params.parallelism,
        hash_len=params.hash_len,
        type=Type.ID,
    )


def _unlock_kdf_candidates() -> list[KdfParams]:
    """KDF parameter sets to try when unlocking an existing vault."""
    candidates: list[KdfParams] = []
    seen: set[tuple[tuple[str, int], ...]] = set()

    def add(params: KdfParams) -> None:
        key = tuple(sorted(params.to_dict().items()))
        if key not in seen:
            seen.add(key)
            candidates.append(params)

    if KDF_PARAMS_PATH.exists():
        add(_load_kdf_params())
    if SALT_PATH.exists():
        add(LEGACY_KDF_PARAMS)
    add(CURRENT_KDF_PARAMS)
    return candidates


def _sync_kdf_params_file(params: KdfParams) -> None:
    if not KDF_PARAMS_PATH.exists():
        return
    stored = _load_kdf_params()
    if stored.to_dict() != params.to_dict():
        persist_kdf_params(params)


def derive_session_key(password: str, salt: bytes | None = None) -> SessionKey:
    salt = salt or _read_or_create_salt()
    params = _load_kdf_params()
    key = _derive_raw_key(password, salt, params)
    return SessionKey(key=key, salt=salt)


def resolve_session_key(password: str, probe: Callable[[bytes], bool]) -> SessionKey:
    """Derive a session key that can decrypt the vault, trying legacy KDF params."""
    salt = _read_or_create_salt()
    for params in _unlock_kdf_candidates():
        key = _derive_raw_key(password, salt, params)
        if probe(key):
            _sync_kdf_params_file(params)
            return SessionKey(key=key, salt=salt)
    raise ValueError(
        "Unable to decrypt vault data. Your password is correct, but stored "
        "encryption settings may be inconsistent. Contact support or restore "
        "from backup."
    )


def hash_password_for_storage(password: str) -> str:
    ph = PasswordHasher()
    return ph.hash(password)


def verify_stored_password(password: str, password_hash: str) -> bool:
    ph = PasswordHasher()
    try:
        ph.verify(password_hash, password)
        return True
    except Exception:
        return False


def encrypt_field(key: bytes, plaintext: str) -> str:
    if not plaintext:
        return ""
    aesgcm = AESGCM(key)
    nonce = os.urandom(NONCE_SIZE)
    ciphertext = aesgcm.encrypt(nonce, plaintext.encode("utf-8"), None)
    return base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")


def decrypt_field(key: bytes, token: str) -> str:
    if not token:
        return ""
    raw = base64.urlsafe_b64decode(token.encode("ascii"))
    nonce, ciphertext = raw[:NONCE_SIZE], raw[NONCE_SIZE:]
    aesgcm = AESGCM(key)
    return aesgcm.decrypt(nonce, ciphertext, None).decode("utf-8")


def encrypt_amount(key: bytes, amount_cents: int) -> str:
    return encrypt_field(key, str(amount_cents))


def decrypt_amount(key: bytes, token: str) -> int:
    if not token:
        return 0
    return int(decrypt_field(key, token))