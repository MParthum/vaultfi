from __future__ import annotations

from dataclasses import dataclass

from finance.services.accounts import AccountView, list_accounts


@dataclass
class NetWorthSummary:
    total_assets_cents: int
    total_liabilities_cents: int
    net_worth_cents: int
    accounts: list[AccountView]


def compute_net_worth(key: bytes) -> NetWorthSummary:
    accounts = list_accounts(key)
    assets = sum(a.balance_cents for a in accounts if a.is_asset)
    liabilities = sum(abs(a.balance_cents) for a in accounts if not a.is_asset)
    return NetWorthSummary(
        total_assets_cents=assets,
        total_liabilities_cents=liabilities,
        net_worth_cents=assets - liabilities,
        accounts=accounts,
    )


def format_cents(cents: int, currency: str = "USD") -> str:
    sign = "-" if cents < 0 else ""
    dollars = abs(cents) / 100
    if currency == "USD":
        return f"{sign}${dollars:,.2f}"
    return f"{sign}{dollars:,.2f} {currency}"