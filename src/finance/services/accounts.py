from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select

from finance.db.database import get_session
from finance.db.models import Account, AccountType, Transaction
from finance.security.crypto import decrypt_amount, decrypt_field, encrypt_amount, encrypt_field


@dataclass
class AccountView:
    id: int
    name: str
    institution: str
    account_type: str
    balance_cents: int
    currency: str
    is_asset: bool
    plaid_account_id: str | None
    last_synced_at: datetime | None


def _to_view(account: Account, key: bytes) -> AccountView:
    return AccountView(
        id=account.id,
        name=decrypt_field(key, account.name_enc),
        institution=decrypt_field(key, account.institution_enc),
        account_type=account.account_type,
        balance_cents=decrypt_amount(key, account.balance_enc),
        currency=account.currency,
        is_asset=account.is_asset,
        plaid_account_id=account.plaid_account_id,
        last_synced_at=account.last_synced_at,
    )


def list_accounts(key: bytes) -> list[AccountView]:
    with get_session() as session:
        accounts = session.scalars(select(Account).order_by(Account.id)).all()
        return [_to_view(a, key) for a in accounts]


def create_account(
    key: bytes,
    *,
    name: str,
    institution: str = "",
    account_type: str = AccountType.CHECKING,
    balance_cents: int = 0,
    currency: str = "USD",
    is_asset: bool = True,
    plaid_account_id: str | None = None,
    plaid_item_id: str | None = None,
) -> AccountView:
    account = Account(
        name_enc=encrypt_field(key, name),
        institution_enc=encrypt_field(key, institution),
        account_type=account_type,
        balance_enc=encrypt_amount(key, balance_cents),
        currency=currency,
        is_asset=is_asset,
        plaid_account_id=plaid_account_id,
        plaid_item_id=plaid_item_id,
    )
    with get_session() as session:
        session.add(account)
        session.flush()
        session.refresh(account)
        return _to_view(account, key)


def update_balance(key: bytes, account_id: int, balance_cents: int) -> None:
    with get_session() as session:
        account = session.get(Account, account_id)
        if account is None:
            raise ValueError(f"Account {account_id} not found")
        account.balance_enc = encrypt_amount(key, balance_cents)
        account.updated_at = datetime.utcnow()


def upsert_plaid_account(
    key: bytes,
    *,
    name: str,
    institution: str,
    account_type: str,
    balance_cents: int,
    plaid_account_id: str,
    plaid_item_id: str,
    is_asset: bool = True,
) -> AccountView:
    with get_session() as session:
        existing = session.scalar(
            select(Account).where(Account.plaid_account_id == plaid_account_id)
        )
        if existing:
            existing.name_enc = encrypt_field(key, name)
            existing.institution_enc = encrypt_field(key, institution)
            existing.account_type = account_type
            existing.balance_enc = encrypt_amount(key, balance_cents)
            existing.plaid_item_id = plaid_item_id
            existing.last_synced_at = datetime.utcnow()
            session.flush()
            session.refresh(existing)
            return _to_view(existing, key)

        account = Account(
            name_enc=encrypt_field(key, name),
            institution_enc=encrypt_field(key, institution),
            account_type=account_type,
            balance_enc=encrypt_amount(key, balance_cents),
            is_asset=is_asset,
            plaid_account_id=plaid_account_id,
            plaid_item_id=plaid_item_id,
            last_synced_at=datetime.utcnow(),
        )
        session.add(account)
        session.flush()
        session.refresh(account)
        return _to_view(account, key)


def delete_account(key: bytes, account_id: int) -> tuple[str, int]:
    with get_session() as session:
        account = session.get(Account, account_id)
        if account is None:
            raise ValueError(f"Account {account_id} not found.")
        name = decrypt_field(key, account.name_enc)
        txns = session.scalars(
            select(Transaction).where(Transaction.account_id == account_id)
        ).all()
        txn_count = len(txns)
        for txn in txns:
            session.delete(txn)
        session.delete(account)
        return name, txn_count