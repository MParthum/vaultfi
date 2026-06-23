from __future__ import annotations

from sqlalchemy import select

from finance.db.database import get_session, init_db
from finance.db.models import Account, AppSettings, BudgetCategory, Transaction
from finance.config import KDF_PARAMS_PATH
from finance.security.crypto import (
    SessionKey,
    decrypt_field,
    derive_session_key,
    hash_password_for_storage,
    persist_kdf_params,
    resolve_session_key,
    verify_stored_password,
)


def _probe_session_key(key: bytes) -> bool:
    probes: list[tuple[object, str]] = [
        (Account, "name_enc"),
        (Transaction, "merchant_enc"),
        (BudgetCategory, "name_enc"),
    ]
    with get_session() as session:
        found_encrypted = False
        for model, field in probes:
            row = session.scalar(select(model).limit(1))
            if row is None:
                continue
            token = getattr(row, field)
            if not token:
                continue
            found_encrypted = True
            try:
                decrypt_field(key, token)
                return True
            except Exception:
                return False
    return not found_encrypted


def setup_vault(password: str) -> SessionKey:
    init_db()
    with get_session() as session:
        existing = session.scalar(select(AppSettings.id).limit(1))
        if existing is not None:
            raise RuntimeError("Vault is already initialized.")
    if not KDF_PARAMS_PATH.exists():
        persist_kdf_params()
    session_key = derive_session_key(password)
    with get_session() as session:
        settings = AppSettings(password_hash=hash_password_for_storage(password))
        session.add(settings)
    return session_key


def unlock_vault(password: str) -> SessionKey:
    init_db()
    with get_session() as session:
        settings = session.scalar(select(AppSettings).limit(1))
        if settings is None:
            raise RuntimeError("Vault not initialized. Run setup first.")
        if not verify_stored_password(password, settings.password_hash):
            raise ValueError("Invalid password.")
    return resolve_session_key(password, _probe_session_key)