from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from dateutil.relativedelta import relativedelta
from sqlalchemy import select

from finance.db.database import get_session
from finance.db.models import BudgetCategory, BudgetMapping, Transaction
from finance.security.crypto import decrypt_amount, decrypt_field, encrypt_amount, encrypt_field

MATCH_TYPE_PLAID_CATEGORY = "plaid_category"
MATCH_TYPE_MERCHANT = "merchant"

# Plaid personal_finance_category values grouped into friendly budget names.
BUDGET_GROUPS: dict[str, list[str]] = {
    "Housing": ["RENT_AND_UTILITIES", "HOME_IMPROVEMENT"],
    "Transportation": ["TRANSPORTATION", "LOAN_PAYMENTS_CAR_PAYMENT"],
    "Food": ["FOOD_AND_DRINK"],
    "Shopping": ["GENERAL_MERCHANDISE"],
    "Healthcare": ["MEDICAL"],
    "Entertainment": ["ENTERTAINMENT"],
    "Personal Care": ["PERSONAL_CARE"],
    "Travel": ["TRAVEL"],
    "Bills & Services": ["GENERAL_SERVICES", "GOVERNMENT_AND_NON_PROFIT"],
    "Financial": ["BANK_FEES"],
}

# Plaid detailed categories (stored on sync) mapped directly to budget groups.
DETAILED_CATEGORY_GROUPS: dict[str, str] = {
    "LOAN_PAYMENTS_MORTGAGE_PAYMENT": "Housing",
    "LOAN_PAYMENTS_CAR_PAYMENT": "Transportation",
    "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT": "Financial",
    "LOAN_PAYMENTS_PERSONAL_LOAN_PAYMENT": "Financial",
    "LOAN_PAYMENTS_STUDENT_LOAN_PAYMENT": "Financial",
    "LOAN_PAYMENTS_OTHER_PAYMENT": "Financial",
}

_MORTGAGE_MERCHANT_KEYWORDS = (
    "mortgage",
    "mtg",
    "home loan",
    "home lending",
    "loan care",
    "loancare",
    "mr. cooper",
    "mr cooper",
    "nationstar",
    "pennymac",
    "freedom mortgage",
    "rocket mortgage",
    "quicken loans",
    "caliber home",
    "chase home",
    "wells fargo home",
    "bank of america home",
    "citi mortgage",
    "us bank home",
    "pnc mortgage",
    "newrez",
    "shellpoint",
    "servicemac",
    "cenlar",
    "dovenmuehle",
)

CORE_BUDGET_CATEGORIES = (
    "Housing",
    "Transportation",
    "Food",
    "Shopping",
    "Healthcare",
    "Entertainment",
)

# Fixed monthly costs should use the highest observed month, not an average.
PEAK_MONTH_CATEGORIES = frozenset({"Housing", "Transportation"})

DEFAULT_LIMITS_CENTS: dict[str, int] = {
    "Housing": 2_000_00,
    "Transportation": 400_00,
    "Food": 600_00,
    "Shopping": 300_00,
    "Healthcare": 200_00,
    "Entertainment": 150_00,
    "Personal Care": 100_00,
    "Travel": 200_00,
    "Bills & Services": 250_00,
    "Financial": 500_00,
}

_PLAID_TO_GROUP = {
    plaid.upper(): group
    for group, plaid_cats in BUDGET_GROUPS.items()
    for plaid in plaid_cats
}


@dataclass
class BudgetView:
    id: int
    name: str
    monthly_limit_cents: int
    spent_cents: int

    @property
    def remaining_cents(self) -> int:
        return self.monthly_limit_cents - self.spent_cents

    @property
    def percent_used(self) -> float:
        if self.monthly_limit_cents == 0:
            return 0.0
        return min(100.0, (self.spent_cents / self.monthly_limit_cents) * 100)


@dataclass
class SpendingAnalysis:
    name: str
    monthly_totals: dict[date, int]

    @property
    def total_cents(self) -> int:
        return sum(self.monthly_totals.values())

    @property
    def months_with_data(self) -> int:
        return len(self.monthly_totals)

    @property
    def avg_monthly_cents(self) -> int:
        if not self.monthly_totals:
            return 0
        return int(round(self.total_cents / len(self.monthly_totals)))

    @property
    def peak_monthly_cents(self) -> int:
        if not self.monthly_totals:
            return 0
        return max(self.monthly_totals.values())


@dataclass
class BudgetMappingView:
    id: int
    match_type: str
    match_value: str
    budget_name: str


@dataclass
class IncomeSummary:
    monthly_totals: dict[date, int]

    @property
    def avg_monthly_cents(self) -> int:
        if not self.monthly_totals:
            return 0
        return int(round(sum(self.monthly_totals.values()) / len(self.monthly_totals)))

    @property
    def paycheck_count(self) -> int:
        return sum(1 for _ in self.monthly_totals.values())


def _normalize_plaid_category(category: str) -> str:
    return category.strip().upper().replace(" ", "_")


def _looks_like_mortgage(merchant: str) -> bool:
    merchant_l = merchant.lower()
    return any(keyword in merchant_l for keyword in _MORTGAGE_MERCHANT_KEYWORDS)


def list_budget_mappings(key: bytes) -> list[BudgetMappingView]:
    with get_session() as session:
        rows = session.scalars(select(BudgetMapping).order_by(BudgetMapping.id)).all()
        return [
            BudgetMappingView(
                id=row.id,
                match_type=row.match_type,
                match_value=decrypt_field(key, row.match_value_enc),
                budget_name=decrypt_field(key, row.budget_name_enc),
            )
            for row in rows
        ]


def create_budget_mapping(
    key: bytes,
    *,
    match_type: str,
    match_value: str,
    budget_name: str,
) -> BudgetMappingView:
    if match_type not in {MATCH_TYPE_PLAID_CATEGORY, MATCH_TYPE_MERCHANT}:
        raise ValueError(f"Unsupported match type: {match_type}")
    if not match_value.strip() or not budget_name.strip():
        raise ValueError("Match value and budget name are required.")

    row = BudgetMapping(
        match_type=match_type,
        match_value_enc=encrypt_field(key, match_value.strip()),
        budget_name_enc=encrypt_field(key, budget_name.strip()),
    )
    with get_session() as session:
        session.add(row)
        session.flush()
        session.refresh(row)
        return BudgetMappingView(
            id=row.id,
            match_type=row.match_type,
            match_value=match_value.strip(),
            budget_name=budget_name.strip(),
        )


def update_budget_mapping(
    key: bytes,
    mapping_id: int,
    *,
    match_type: str,
    match_value: str,
    budget_name: str,
) -> BudgetMappingView:
    if match_type not in {MATCH_TYPE_PLAID_CATEGORY, MATCH_TYPE_MERCHANT}:
        raise ValueError(f"Unsupported match type: {match_type}")
    if not match_value.strip() or not budget_name.strip():
        raise ValueError("Match value and budget name are required.")

    with get_session() as session:
        row = session.get(BudgetMapping, mapping_id)
        if row is None:
            raise ValueError(f"Mapping {mapping_id} not found.")
        row.match_type = match_type
        row.match_value_enc = encrypt_field(key, match_value.strip())
        row.budget_name_enc = encrypt_field(key, budget_name.strip())
        session.flush()
        session.refresh(row)
        return BudgetMappingView(
            id=row.id,
            match_type=row.match_type,
            match_value=match_value.strip(),
            budget_name=budget_name.strip(),
        )


def delete_budget_mapping(key: bytes, mapping_id: int) -> None:
    with get_session() as session:
        row = session.get(BudgetMapping, mapping_id)
        if row is None:
            raise ValueError(f"Mapping {mapping_id} not found.")
        session.delete(row)


def resolve_transaction_budget(
    plaid_category: str,
    merchant: str,
    *,
    budget_override: str = "",
    mappings: list[BudgetMappingView] | None = None,
) -> str | None:
    if budget_override.strip():
        return budget_override.strip()

    merchant_l = merchant.lower()
    normalized_category = _normalize_plaid_category(plaid_category)
    for mapping in mappings or []:
        if mapping.match_type == MATCH_TYPE_MERCHANT:
            if mapping.match_value.lower() in merchant_l:
                return mapping.budget_name
        elif mapping.match_type == MATCH_TYPE_PLAID_CATEGORY:
            if _normalize_plaid_category(mapping.match_value) == normalized_category:
                return mapping.budget_name

    return _budget_group_for_transaction(plaid_category, merchant)


def _budget_group_for_transaction(plaid_category: str, merchant: str) -> str | None:
    if not plaid_category:
        return None

    normalized = _normalize_plaid_category(plaid_category)
    if normalized in DETAILED_CATEGORY_GROUPS:
        return DETAILED_CATEGORY_GROUPS[normalized]

    if "." in normalized:
        detailed = normalized.split(".", 1)[1]
        if detailed in DETAILED_CATEGORY_GROUPS:
            return DETAILED_CATEGORY_GROUPS[detailed]

    if normalized == "LOAN_PAYMENTS" and _looks_like_mortgage(merchant):
        return "Housing"
    if normalized == "LOAN_PAYMENTS":
        return "Financial"

    return _PLAID_TO_GROUP.get(normalized)


def _category_matches_budget(
    category_name: str,
    txn_category: str,
    merchant: str,
    *,
    budget_override: str = "",
    mappings: list[BudgetMappingView] | None = None,
) -> bool:
    resolved = resolve_transaction_budget(
        txn_category,
        merchant,
        budget_override=budget_override,
        mappings=mappings,
    )
    if resolved is not None:
        return resolved == category_name

    group_plaid = BUDGET_GROUPS.get(category_name)
    if group_plaid is not None:
        return _normalize_plaid_category(txn_category) in {c.upper() for c in group_plaid}
    return txn_category.lower() == category_name.lower()


def _month_range(month: date) -> tuple[date, date]:
    start = month.replace(day=1)
    if month.month == 12:
        end = date(month.year + 1, 1, 1)
    else:
        end = date(month.year, month.month + 1, 1)
    return start, end


def _iter_expense_transactions(key: bytes, *, start: date | None = None):
    mappings = list_budget_mappings(key)
    with get_session() as session:
        query = select(Transaction)
        if start is not None:
            query = query.where(Transaction.date >= start)
        txns = session.scalars(query).all()
        for txn in txns:
            amount = decrypt_amount(key, txn.amount_enc)
            if amount >= 0:
                continue
            yield (
                txn.date,
                amount,
                decrypt_field(key, txn.category_enc),
                decrypt_field(key, txn.merchant_enc),
                decrypt_field(key, txn.budget_override_enc),
                mappings,
            )


def _spent_for_category(key: bytes, category_name: str, month: date) -> int:
    start, end = _month_range(month)
    total = 0
    for txn_date, amount, cat, merchant, override, mappings in _iter_expense_transactions(
        key, start=start
    ):
        if txn_date >= end:
            continue
        if _category_matches_budget(
            category_name,
            cat,
            merchant,
            budget_override=override,
            mappings=mappings,
        ):
            total += abs(amount)
    return total


def _round_limit_cents(cents: int) -> int:
    dollars = cents / 100
    rounded = math.ceil(dollars / 25) * 25
    return max(25_00, int(rounded * 100))


def analyze_spending(key: bytes, *, months: int = 3, as_of: date | None = None) -> list[SpendingAnalysis]:
    as_of = as_of or date.today()
    period_start = as_of.replace(day=1) - relativedelta(months=months - 1)
    monthly_totals: dict[str, dict[date, int]] = defaultdict(lambda: defaultdict(int))

    mappings = list_budget_mappings(key)
    for txn_date, amount, plaid_cat, merchant, override, _ in _iter_expense_transactions(
        key, start=period_start
    ):
        group = resolve_transaction_budget(
            plaid_cat,
            merchant,
            budget_override=override,
            mappings=mappings,
        )
        if group is None:
            continue
        month_key = txn_date.replace(day=1)
        monthly_totals[group][month_key] += abs(amount)

    results: list[SpendingAnalysis] = []
    for name in CORE_BUDGET_CATEGORIES:
        results.append(
            SpendingAnalysis(
                name=name,
                monthly_totals=dict(monthly_totals.get(name, {})),
            )
        )

    for name, by_month in sorted(monthly_totals.items()):
        if name in CORE_BUDGET_CATEGORIES:
            continue
        results.append(
            SpendingAnalysis(
                name=name,
                monthly_totals=dict(by_month),
            )
        )
    return results


def estimate_monthly_income(key: bytes, *, months: int = 3, as_of: date | None = None) -> IncomeSummary:
    """Estimate monthly take-home from INCOME-category deposits, summed per calendar month."""
    as_of = as_of or date.today()
    period_start = as_of.replace(day=1) - relativedelta(months=months - 1)
    monthly_totals: dict[date, int] = defaultdict(int)

    with get_session() as session:
        txns = session.scalars(
            select(Transaction).where(Transaction.date >= period_start)
        ).all()
        for txn in txns:
            amount = decrypt_amount(key, txn.amount_enc)
            if amount <= 0:
                continue
            plaid_cat = _normalize_plaid_category(decrypt_field(key, txn.category_enc))
            if plaid_cat != "INCOME" and not plaid_cat.startswith("INCOME_"):
                continue
            month_key = txn.date.replace(day=1)
            monthly_totals[month_key] += amount

    return IncomeSummary(monthly_totals=dict(monthly_totals))


def _suggested_limit_cents(analysis: SpendingAnalysis, *, buffer_pct: float = 0.10) -> int:
    if analysis.name in PEAK_MONTH_CATEGORIES:
        base = analysis.peak_monthly_cents
    else:
        base = analysis.avg_monthly_cents

    if base > 0:
        buffered = int(round(base * (1 + buffer_pct)))
        return _round_limit_cents(buffered)
    return DEFAULT_LIMITS_CENTS.get(analysis.name, 100_00)


def list_budgets(key: bytes, month: date | None = None) -> list[BudgetView]:
    month = month or date.today()
    with get_session() as session:
        categories = session.scalars(select(BudgetCategory).order_by(BudgetCategory.id)).all()
        views = []
        for cat in categories:
            name = decrypt_field(key, cat.name_enc)
            limit = decrypt_amount(key, cat.monthly_limit_enc)
            spent = _spent_for_category(key, name, month)
            views.append(
                BudgetView(
                    id=cat.id,
                    name=name,
                    monthly_limit_cents=limit,
                    spent_cents=spent,
                )
            )
        return views


def create_budget(key: bytes, name: str, monthly_limit_cents: int) -> BudgetView:
    cat = BudgetCategory(
        name_enc=encrypt_field(key, name),
        monthly_limit_enc=encrypt_amount(key, monthly_limit_cents),
    )
    with get_session() as session:
        session.add(cat)
        session.flush()
        session.refresh(cat)
        return BudgetView(
            id=cat.id,
            name=name,
            monthly_limit_cents=monthly_limit_cents,
            spent_cents=0,
        )


def update_budget(key: bytes, budget_id: int, monthly_limit_cents: int) -> BudgetView:
    with get_session() as session:
        cat = session.get(BudgetCategory, budget_id)
        if cat is None:
            raise ValueError(f"Budget {budget_id} not found.")
        cat.monthly_limit_enc = encrypt_amount(key, monthly_limit_cents)
        session.flush()
        session.refresh(cat)
        name = decrypt_field(key, cat.name_enc)
        return BudgetView(
            id=cat.id,
            name=name,
            monthly_limit_cents=monthly_limit_cents,
            spent_cents=_spent_for_category(key, name, date.today()),
        )


def generate_budgets(
    key: bytes,
    *,
    months: int = 3,
    buffer_pct: float = 0.10,
    update_existing: bool = False,
) -> list[BudgetView]:
    existing = {b.name.lower(): b for b in list_budgets(key)}
    changed: list[BudgetView] = []

    for analysis in analyze_spending(key, months=months):
        limit = _suggested_limit_cents(analysis, buffer_pct=buffer_pct)
        existing_budget = existing.get(analysis.name.lower())
        if existing_budget is None:
            changed.append(create_budget(key, analysis.name, limit))
        elif update_existing:
            changed.append(update_budget(key, existing_budget.id, limit))

    return changed


def regenerate_budgets(
    key: bytes,
    *,
    months: int = 3,
    buffer_pct: float = 0.10,
) -> list[BudgetView]:
    return generate_budgets(
        key,
        months=months,
        buffer_pct=buffer_pct,
        update_existing=True,
    )