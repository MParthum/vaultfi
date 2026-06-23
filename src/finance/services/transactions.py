from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from sqlalchemy import select

from finance.db.database import get_session
from finance.db.models import Transaction
from finance.security.crypto import decrypt_amount, decrypt_field, encrypt_amount, encrypt_field


class TransactionSortField(StrEnum):
    DATE = "date"
    AMOUNT = "amount"
    MERCHANT = "merchant"
    ACCOUNT = "account"
    CATEGORY = "category"
    BUDGET = "budget"


@dataclass
class TransactionView:
    id: int
    account_id: int
    date: date
    amount_cents: int
    merchant: str
    category: str
    memo: str
    budget_override: str = ""


@dataclass
class TransactionDetailView:
    id: int
    account_id: int
    date: date
    amount_cents: int
    merchant: str
    category: str
    memo: str
    account_name: str
    account_institution: str
    budget_override: str = ""
    budget_category: str | None = None


@dataclass
class TransactionFilters:
    search: str = ""
    account_id: int | None = None
    plaid_category: str | None = None
    budget_category: str | None = None
    unassigned_only: bool = False
    expenses_only: bool = False
    income_only: bool = False


@dataclass
class TransactionSort:
    field: TransactionSortField = TransactionSortField.DATE
    descending: bool = True


def _to_view(txn: Transaction, key: bytes) -> TransactionView:
    return TransactionView(
        id=txn.id,
        account_id=txn.account_id,
        date=txn.date,
        amount_cents=decrypt_amount(key, txn.amount_enc),
        merchant=decrypt_field(key, txn.merchant_enc),
        category=decrypt_field(key, txn.category_enc),
        memo=decrypt_field(key, txn.memo_enc),
        budget_override=decrypt_field(key, txn.budget_override_enc),
    )


def _sort_key(txn: TransactionDetailView, field: TransactionSortField):
    if field == TransactionSortField.DATE:
        return txn.date
    if field == TransactionSortField.AMOUNT:
        return txn.amount_cents
    if field == TransactionSortField.MERCHANT:
        return txn.merchant.lower()
    if field == TransactionSortField.ACCOUNT:
        return txn.account_name.lower()
    if field == TransactionSortField.CATEGORY:
        return txn.category.lower()
    if field == TransactionSortField.BUDGET:
        return (txn.budget_category or "").lower()
    return txn.date


def _matches_filters(txn: TransactionDetailView, filters: TransactionFilters) -> bool:
    if filters.search:
        needle = filters.search.lower()
        haystack = " ".join(
            [
                txn.merchant,
                txn.category,
                txn.memo,
                txn.account_name,
                txn.account_institution,
                txn.budget_category or "",
            ]
        ).lower()
        if needle not in haystack:
            return False

    if filters.account_id is not None and txn.account_id != filters.account_id:
        return False

    if filters.plaid_category and txn.category != filters.plaid_category:
        return False

    if filters.budget_category and txn.budget_category != filters.budget_category:
        return False

    if filters.unassigned_only and txn.budget_category:
        return False

    if filters.expenses_only and txn.amount_cents >= 0:
        return False

    if filters.income_only and txn.amount_cents <= 0:
        return False

    return True


def sort_transaction_details(
    txns: list[TransactionDetailView],
    sort: TransactionSort,
) -> list[TransactionDetailView]:
    if sort.field == TransactionSortField.DATE:
        txns.sort(key=lambda t: (t.date, t.id), reverse=sort.descending)
    else:
        txns.sort(
            key=lambda t: (_sort_key(t, sort.field), t.id),
            reverse=sort.descending,
        )
    return txns


def sort_transaction_views(
    txns: list[TransactionView],
    *,
    descending: bool = True,
) -> list[TransactionView]:
    txns.sort(key=lambda t: (t.date, t.id), reverse=descending)
    return txns


def list_transactions(key: bytes, limit: int = 50) -> list[TransactionView]:
    with get_session() as session:
        txns = session.scalars(
            select(Transaction).order_by(Transaction.date.desc(), Transaction.id.desc()).limit(limit)
        ).all()
        return [_to_view(t, key) for t in txns]


def list_transactions_detailed(
    key: bytes,
    *,
    limit: int | None = None,
    filters: TransactionFilters | None = None,
    sort: TransactionSort | None = None,
) -> list[TransactionDetailView]:
    from finance.services.accounts import list_accounts
    from finance.services.budget import list_budget_mappings, resolve_transaction_budget

    filters = filters or TransactionFilters()
    sort = sort or TransactionSort()
    accounts = {acct.id: acct for acct in list_accounts(key)}
    mappings = list_budget_mappings(key)

    with get_session() as session:
        txns = session.scalars(select(Transaction)).all()

        results: list[TransactionDetailView] = []
        for txn in txns:
            view = _to_view(txn, key)
            account = accounts.get(txn.account_id)
            budget_category = resolve_transaction_budget(
                view.category,
                view.merchant,
                budget_override=view.budget_override,
                mappings=mappings,
            )
            detail = TransactionDetailView(
                id=view.id,
                account_id=view.account_id,
                date=view.date,
                amount_cents=view.amount_cents,
                merchant=view.merchant,
                category=view.category,
                memo=view.memo,
                budget_override=view.budget_override,
                account_name=account.name if account else "Unknown",
                account_institution=account.institution if account else "",
                budget_category=budget_category,
            )
            if _matches_filters(detail, filters):
                results.append(detail)

        sort_transaction_details(results, sort)

        if limit is not None:
            return results[:limit]
        return results


def list_plaid_categories(key: bytes) -> list[str]:
    categories: set[str] = set()
    with get_session() as session:
        txns = session.scalars(select(Transaction)).all()
        for txn in txns:
            category = decrypt_field(key, txn.category_enc)
            if category:
                categories.add(category)
    return sorted(categories)


def set_transaction_budget_override(
    key: bytes,
    transaction_id: int,
    budget_name: str | None,
) -> TransactionView:
    with get_session() as session:
        txn = session.get(Transaction, transaction_id)
        if txn is None:
            raise ValueError(f"Transaction {transaction_id} not found.")
        txn.budget_override_enc = encrypt_field(key, budget_name or "")
        session.flush()
        session.refresh(txn)
        return _to_view(txn, key)


def create_transaction(
    key: bytes,
    *,
    account_id: int,
    txn_date: date,
    amount_cents: int,
    merchant: str = "",
    category: str = "",
    memo: str = "",
    plaid_transaction_id: str | None = None,
) -> TransactionView:
    txn = Transaction(
        account_id=account_id,
        date=txn_date,
        amount_enc=encrypt_amount(key, amount_cents),
        merchant_enc=encrypt_field(key, merchant),
        category_enc=encrypt_field(key, category),
        memo_enc=encrypt_field(key, memo),
        plaid_transaction_id=plaid_transaction_id,
    )
    with get_session() as session:
        session.add(txn)
        session.flush()
        session.refresh(txn)
        return _to_view(txn, key)


def upsert_plaid_transaction(
    key: bytes,
    *,
    account_id: int,
    txn_date: date,
    amount_cents: int,
    merchant: str,
    category: str,
    plaid_transaction_id: str,
) -> TransactionView:
    with get_session() as session:
        existing = session.scalar(
            select(Transaction).where(Transaction.plaid_transaction_id == plaid_transaction_id)
        )
        if existing:
            existing.account_id = account_id
            existing.date = txn_date
            existing.amount_enc = encrypt_amount(key, amount_cents)
            existing.merchant_enc = encrypt_field(key, merchant)
            existing.category_enc = encrypt_field(key, category)
            session.flush()
            session.refresh(existing)
            return _to_view(existing, key)

        txn = Transaction(
            account_id=account_id,
            date=txn_date,
            amount_enc=encrypt_amount(key, amount_cents),
            merchant_enc=encrypt_field(key, merchant),
            category_enc=encrypt_field(key, category),
            plaid_transaction_id=plaid_transaction_id,
        )
        session.add(txn)
        session.flush()
        session.refresh(txn)
        return _to_view(txn, key)