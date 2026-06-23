from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, DataTable, Input, Select, Static

from finance.services.accounts import list_accounts
from finance.services.budget import (
    MATCH_TYPE_MERCHANT,
    MATCH_TYPE_PLAID_CATEGORY,
    create_budget_mapping,
    list_budgets,
)
from finance.services.transactions import (
    TransactionFilters,
    TransactionSort,
    TransactionSortField,
    list_plaid_categories,
    list_transactions_detailed,
    set_transaction_budget_override,
    sort_transaction_details,
)
from finance.ui.demo import display_cents, sample_transactions

_SORT_OPTIONS = [
    ("Date", TransactionSortField.DATE.value),
    ("Amount", TransactionSortField.AMOUNT.value),
    ("Merchant", TransactionSortField.MERCHANT.value),
    ("Account", TransactionSortField.ACCOUNT.value),
    ("Category", TransactionSortField.CATEGORY.value),
    ("Budget", TransactionSortField.BUDGET.value),
]

_FILTER_SELECT_IDS = frozenset(
    {
        "txn-account-filter",
        "txn-category-filter",
        "txn-budget-filter",
        "txn-sort",
        "txn-sort-dir",
    }
)


def _select_is_empty(value: object) -> bool:
    return value is None or value is Select.NULL


def _select_value(value: object) -> object | None:
    return None if _select_is_empty(value) else value


class TransactionsPanel(Vertical):
    def __init__(self, session_key: bytes, *, demo_mode: bool = False) -> None:
        super().__init__()
        self.session_key = session_key
        self.demo_mode = demo_mode
        self._txn_ids: list[int] = []
        self._txn_cache: dict[int, object] = {}

    def compose(self) -> ComposeResult:
        yield Static("Transactions", classes="section-title")
        with Vertical(id="txn-filters"):
            yield Static("Search", classes="txn-toolbar-label")
            yield Input(placeholder="Merchant, category, or memo…", id="txn-search")
            yield Static("Filters", classes="txn-toolbar-label")
            with Horizontal(classes="txn-filter-row"):
                yield Select([], prompt="Account", id="txn-account-filter", allow_blank=True)
                yield Select([], prompt="Category", id="txn-category-filter", allow_blank=True)
                yield Select([], prompt="Budget", id="txn-budget-filter", allow_blank=True)
            with Horizontal(classes="txn-sort-row"):
                yield Static("Sort", classes="txn-toolbar-label")
                yield Select(_SORT_OPTIONS, value=TransactionSortField.DATE.value, id="txn-sort")
                yield Select(
                    [("Descending", "descending"), ("Ascending", "ascending")],
                    value="descending",
                    id="txn-sort-dir",
                )
                yield Static("", classes="txn-toolbar-spacer")
                yield Button("Clear filters", id="txn-clear-filters")
        yield Static("", id="txn-summary")
        yield DataTable(id="transactions-table", zebra_stripes=True)
        yield Static("Budget Mapping", classes="section-title")
        with Horizontal(id="txn-mapping-bar"):
            yield Select([], prompt="Assign to budget", id="txn-budget-assign", allow_blank=True)
            yield Button("Assign", id="txn-assign-budget", classes="-primary")
            yield Button("Rule: Merchant", id="txn-rule-merchant")
            yield Button("Rule: Category", id="txn-rule-category")
            yield Button("Clear Override", id="txn-clear-override")

    def on_mount(self) -> None:
        self._populate_filter_options()
        self.refresh_data()

    def _populate_filter_options(self) -> None:
        account_filter = self.query_one("#txn-account-filter", Select)
        account_filter.set_options(
            [(f"{acct.name}", str(acct.id)) for acct in list_accounts(self.session_key)]
        )

        category_filter = self.query_one("#txn-category-filter", Select)
        category_filter.set_options([(cat, cat) for cat in list_plaid_categories(self.session_key)])

        budget_names = sorted({b.name for b in list_budgets(self.session_key)})
        budget_filter = self.query_one("#txn-budget-filter", Select)
        budget_filter.set_options(
            [("Unassigned", "__unassigned__"), *[(name, name) for name in budget_names]]
        )

        budget_assign = self.query_one("#txn-budget-assign", Select)
        budget_assign.set_options([(name, name) for name in budget_names])

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "txn-search":
            self.refresh_data()

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id in _FILTER_SELECT_IDS:
            self.refresh_data()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "txn-clear-filters":
            self._clear_filters()
        elif event.button.id == "txn-assign-budget":
            self._assign_budget()
        elif event.button.id == "txn-rule-merchant":
            self._create_rule(MATCH_TYPE_MERCHANT)
        elif event.button.id == "txn-rule-category":
            self._create_rule(MATCH_TYPE_PLAID_CATEGORY)
        elif event.button.id == "txn-clear-override":
            self._clear_override()

    def _clear_filters(self) -> None:
        self.query_one("#txn-search", Input).value = ""
        for select_id in (
            "#txn-account-filter",
            "#txn-category-filter",
            "#txn-budget-filter",
        ):
            self.query_one(select_id, Select).clear()
        self.query_one("#txn-sort", Select).value = TransactionSortField.DATE.value
        self.query_one("#txn-sort-dir", Select).value = "descending"
        self.refresh_data()

    def _current_filters(self) -> TransactionFilters:
        account_val = _select_value(self.query_one("#txn-account-filter", Select).value)
        category_val = _select_value(self.query_one("#txn-category-filter", Select).value)
        budget_val = _select_value(self.query_one("#txn-budget-filter", Select).value)

        return TransactionFilters(
            search=self.query_one("#txn-search", Input).value.strip(),
            account_id=int(account_val) if account_val is not None else None,
            plaid_category=str(category_val) if category_val is not None else None,
            budget_category=str(budget_val)
            if budget_val is not None and budget_val != "__unassigned__"
            else None,
            unassigned_only=budget_val == "__unassigned__",
        )

    def _current_sort(self) -> TransactionSort:
        sort_val = _select_value(self.query_one("#txn-sort", Select).value)
        dir_val = _select_value(self.query_one("#txn-sort-dir", Select).value)
        return TransactionSort(
            field=TransactionSortField(
                str(sort_val or TransactionSortField.DATE.value)
            ),
            descending=str(dir_val or "descending") == "descending",
        )

    def _selected_transaction_id(self) -> int | None:
        table = self.query_one("#transactions-table", DataTable)
        if table.cursor_row is None or table.cursor_row >= len(self._txn_ids):
            return None
        return self._txn_ids[table.cursor_row]

    def _selected_transaction(self):
        txn_id = self._selected_transaction_id()
        if txn_id is None:
            return None
        return self._txn_cache.get(txn_id)

    def _assign_budget(self) -> None:
        txn_id = self._selected_transaction_id()
        budget_val = self.query_one("#txn-budget-assign", Select).value
        if txn_id is None:
            self.notify("Select a transaction first.", severity="warning")
            return
        if _select_is_empty(budget_val):
            self.notify("Choose a budget category.", severity="warning")
            return

        set_transaction_budget_override(self.session_key, txn_id, str(budget_val))
        self.notify(f"Assigned to {budget_val}.")
        self._populate_filter_options()
        self.refresh_data()

    def _create_rule(self, match_type: str) -> None:
        txn = self._selected_transaction()
        budget_val = self.query_one("#txn-budget-assign", Select).value
        if txn is None:
            self.notify("Select a transaction first.", severity="warning")
            return
        if _select_is_empty(budget_val):
            self.notify("Choose a budget category for the rule.", severity="warning")
            return

        if match_type == MATCH_TYPE_MERCHANT:
            match_value = txn.merchant
            label = f"merchant containing '{match_value}'"
        else:
            match_value = txn.category
            label = f"category '{match_value}'"
            if not match_value:
                self.notify("Transaction has no Plaid category for a rule.", severity="warning")
                return

        create_budget_mapping(
            self.session_key,
            match_type=match_type,
            match_value=match_value,
            budget_name=str(budget_val),
        )
        self.notify(f"Created mapping rule: {label} → {budget_val}")

    def _clear_override(self) -> None:
        txn_id = self._selected_transaction_id()
        if txn_id is None:
            self.notify("Select a transaction first.", severity="warning")
            return
        set_transaction_budget_override(self.session_key, txn_id, None)
        self.notify("Budget override cleared. Auto-mapping applies again.")
        self.refresh_data()

    def refresh_data(self) -> None:
        if not self.is_mounted:
            return

        sort = self._current_sort()
        txns = list_transactions_detailed(
            self.session_key,
            filters=self._current_filters(),
            sort=sort,
        )
        if self.demo_mode:
            txns = sample_transactions(txns, 0.25)
            sort_transaction_details(txns, sort)
        sort_label = next(
            (label for label, value in _SORT_OPTIONS if value == sort.field.value),
            sort.field.value,
        )
        dir_label = "Descending" if sort.descending else "Ascending"
        demo_note = "  ·  demo sample" if self.demo_mode else ""
        self.query_one("#txn-summary", Static).update(
            f"[stat-label]{len(txns)}[/] transactions  ·  "
            f"{sort_label}, {dir_label}{demo_note}"
        )

        self._txn_ids = []
        self._txn_cache = {txn.id: txn for txn in txns}
        table = self.query_one("#transactions-table", DataTable)
        table.clear(columns=True)
        table.add_columns("Date", "Account", "Merchant", "Category", "Budget", "Amount", "Memo")
        for txn in txns:
            amount = display_cents(txn.amount_cents, demo_mode=self.demo_mode)
            if txn.amount_cents < 0:
                amount = f"[negative]{amount}[/]"
            elif txn.amount_cents > 0:
                amount = f"[stat-value]{amount}[/]"

            account_label = txn.account_name
            if txn.account_institution:
                account_label = f"{txn.account_name} ({txn.account_institution})"

            budget_label = txn.budget_category or "—"
            if txn.budget_override:
                budget_label = f"{budget_label}*"

            self._txn_ids.append(txn.id)
            table.add_row(
                str(txn.date),
                account_label,
                txn.merchant or "—",
                txn.category or "—",
                budget_label,
                amount,
                txn.memo or "—",
            )