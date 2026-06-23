from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, DataTable, Input, Select, Static

from finance.db.models import AccountType
from finance.services.accounts import create_account, delete_account, list_accounts
from finance.ui.demo import display_cents


def _select_is_empty(value: object) -> bool:
    return value is None or value is Select.NULL


class AccountsPanel(Static):
    def __init__(self, session_key: bytes, *, demo_mode: bool = False) -> None:
        super().__init__()
        self.session_key = session_key
        self.demo_mode = demo_mode
        self._account_ids: list[int] = []

    def compose(self) -> ComposeResult:
        yield Static("Accounts", classes="section-title")
        yield DataTable(id="accounts-table", zebra_stripes=True, cursor_type="row")
        with Horizontal(id="accounts-toolbar"):
            yield Button("Add Account", id="toggle-add-acct", classes="-primary")
            yield Button("Remove Account", id="remove-acct", classes="-danger", disabled=True)
            yield Button("Refresh", id="refresh-accts")
        with Vertical(id="add-acct-form"):
            yield Static("New Account", classes="section-title")
            yield Input(placeholder="Account name *", id="acct-name")
            yield Input(placeholder="Institution (optional)", id="acct-institution")
            yield Input(placeholder="Balance (e.g. 1234.56) *", id="acct-balance")
            yield Select(
                [(t.value.replace("_", " ").title(), t.value) for t in AccountType],
                prompt="Account type *",
                id="acct-type",
                allow_blank=True,
            )
            with Horizontal():
                yield Button("Save", id="save-acct", classes="-primary", disabled=True)
                yield Button("Cancel", id="cancel-add-acct")

    def on_mount(self) -> None:
        self.query_one("#add-acct-form", Vertical).display = False
        self.refresh_data()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id in {"acct-name", "acct-balance"}:
            self._update_save_state()

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "acct-type":
            self._update_save_state()

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.data_table.id == "accounts-table":
            self._update_remove_state()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "toggle-add-acct":
            self._show_add_form()
        elif event.button.id == "save-acct":
            self._save_account()
        elif event.button.id == "cancel-add-acct":
            self._hide_add_form()
        elif event.button.id == "remove-acct":
            self._remove_account()
        elif event.button.id == "refresh-accts":
            self.refresh_data()

    def _selected_account_id(self) -> int | None:
        table = self.query_one("#accounts-table", DataTable)
        if table.cursor_row is None or table.cursor_row >= len(self._account_ids):
            return None
        return self._account_ids[table.cursor_row]

    def _update_remove_state(self) -> None:
        self.query_one("#remove-acct", Button).disabled = self._selected_account_id() is None

    def _show_add_form(self) -> None:
        form = self.query_one("#add-acct-form", Vertical)
        form.display = True
        self.query_one("#toggle-add-acct", Button).disabled = True
        self._update_save_state()
        self.query_one("#acct-name", Input).focus()

    def _hide_add_form(self) -> None:
        form = self.query_one("#add-acct-form", Vertical)
        form.display = False
        self.query_one("#toggle-add-acct", Button).disabled = False
        self.query_one("#acct-name", Input).value = ""
        self.query_one("#acct-institution", Input).value = ""
        self.query_one("#acct-balance", Input).value = ""
        self.query_one("#acct-type", Select).clear()
        self.query_one("#save-acct", Button).disabled = True

    def _update_save_state(self) -> None:
        if not self.query_one("#add-acct-form", Vertical).display:
            return
        name = self.query_one("#acct-name", Input).value.strip()
        balance_str = self.query_one("#acct-balance", Input).value.strip()
        acct_type = self.query_one("#acct-type", Select).value
        is_valid = bool(name) and bool(balance_str) and not _select_is_empty(acct_type)
        self.query_one("#save-acct", Button).disabled = not is_valid

    def _save_account(self) -> None:
        name = self.query_one("#acct-name", Input).value.strip()
        institution = self.query_one("#acct-institution", Input).value.strip()
        balance_str = self.query_one("#acct-balance", Input).value.strip()
        acct_type = self.query_one("#acct-type", Select).value

        if not name:
            self.notify("Account name is required.", severity="error")
            return
        if not balance_str:
            self.notify("Balance is required.", severity="error")
            return
        if _select_is_empty(acct_type):
            self.notify("Account type is required.", severity="error")
            return
        try:
            balance_cents = int(round(float(balance_str) * 100))
        except ValueError:
            self.notify("Invalid balance amount.", severity="error")
            return

        is_asset = str(acct_type) != AccountType.CREDIT
        create_account(
            self.session_key,
            name=name,
            institution=institution,
            account_type=str(acct_type),
            balance_cents=balance_cents if is_asset else -abs(balance_cents),
            is_asset=is_asset,
        )
        self.notify("Account added.")
        self._hide_add_form()
        self.refresh_data()

    def _remove_account(self) -> None:
        account_id = self._selected_account_id()
        if account_id is None:
            self.notify("Select an account to remove.", severity="warning")
            return

        accounts = {acct.id: acct for acct in list_accounts(self.session_key)}
        account = accounts.get(account_id)
        if account is None:
            self.notify("Account not found.", severity="error")
            self.refresh_data()
            return

        name, txn_count = delete_account(self.session_key, account_id)
        txn_note = f" and {txn_count} transaction(s)" if txn_count else ""
        plaid_note = " It may reappear after the next Plaid sync." if account.plaid_account_id else ""
        self.notify(f"Removed {name}{txn_note}.{plaid_note}")
        self.refresh_data()

    def refresh_data(self) -> None:
        if not self.is_mounted:
            return
        self._account_ids = []
        table = self.query_one("#accounts-table", DataTable)
        table.clear(columns=True)
        table.add_columns("Name", "Institution", "Type", "Balance", "Source")
        for acct in list_accounts(self.session_key):
            source = "Plaid" if acct.plaid_account_id else "Manual"
            self._account_ids.append(acct.id)
            table.add_row(
                acct.name,
                acct.institution or "—",
                acct.account_type,
                display_cents(acct.balance_cents, demo_mode=self.demo_mode),
                source,
            )
        self._update_remove_state()