from __future__ import annotations

import keyring
from keyring.errors import KeyringError

from finance.config import SERVICE_NAME


def store_secret(account: str, secret: str) -> None:
    keyring.set_password(SERVICE_NAME, account, secret)


def get_secret(account: str) -> str | None:
    try:
        return keyring.get_password(SERVICE_NAME, account)
    except KeyringError:
        return None


def delete_secret(account: str) -> None:
    try:
        keyring.delete_password(SERVICE_NAME, account)
    except KeyringError:
        pass


def plaid_token_key(item_id: str) -> str:
    return f"plaid_access_token:{item_id}"