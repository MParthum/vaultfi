from __future__ import annotations

from datetime import date

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import DataTable, Static

from finance.services.accounts import list_accounts
from finance.services.budget import list_budgets
from finance.services.networth import compute_net_worth
from finance.services.transactions import list_transactions, sort_transaction_views
from finance.ui.demo import display_cents, sample_transactions


class DashboardPanel(Vertical):
    def __init__(self, session_key: bytes, *, demo_mode: bool = False) -> None:
        super().__init__()
        self.session_key = session_key
        self.demo_mode = demo_mode

    def compose(self) -> ComposeResult:
        yield Static("", id="dash-header", classes="dash-header")
        with Horizontal(classes="dash-stats"):
            yield Static("", id="assets-card", classes="stat-card stat-card-assets")
            yield Static("", id="liabilities-card", classes="stat-card stat-card-liabilities")
            yield Static("", id="networth-card", classes="stat-card stat-card-networth")
        yield Static("", id="dash-insights", classes="dash-insights")
        yield Static("Recent Transactions", classes="section-title")
        yield DataTable(id="recent-txns", zebra_stripes=True)

    def on_mount(self) -> None:
        self.refresh_data()

    def refresh_data(self) -> None:
        if not self.is_mounted:
            return

        today = date.today().strftime("%A, %B %d").replace(" 0", " ")
        demo_note = "  [status-warn]·  Demo mode[/]" if self.demo_mode else ""
        self.query_one("#dash-header", Static).update(
            f"[bold]VaultFi Overview[/]  [stat-label]·  {today}[/]{demo_note}"
        )

        summary = compute_net_worth(self.session_key)
        assets = display_cents(summary.total_assets_cents, demo_mode=self.demo_mode)
        liabilities = display_cents(
            summary.total_liabilities_cents,
            demo_mode=self.demo_mode,
        )
        net_worth = display_cents(summary.net_worth_cents, demo_mode=self.demo_mode)
        nw_class = "stat-value" if summary.net_worth_cents >= 0 else "stat-value negative"

        self.query_one("#assets-card", Static).update(
            "[stat-label]▲ TOTAL ASSETS[/]\n"
            f"[stat-value]{assets}[/]\n"
            f"[stat-label]{len(summary.accounts)} account(s)[/]"
        )
        self.query_one("#liabilities-card", Static).update(
            "[stat-label]▼ LIABILITIES[/]\n"
            f"[stat-value negative]{liabilities}[/]\n"
            "[stat-label]Credit & loans[/]"
        )
        self.query_one("#networth-card", Static).update(
            "[stat-label]◆ NET WORTH[/]\n"
            f"[{nw_class}]{net_worth}[/]\n"
            "[stat-label]Assets − liabilities[/]"
        )

        budgets = list_budgets(self.session_key)
        if budgets:
            top_budget = max(budgets, key=lambda b: b.percent_used)
            over_budget = [b for b in budgets if b.percent_used >= 100]
            insight = (
                f"[stat-label]{len(budgets)} budget categories[/]  ·  "
                f"Highest use: [bold]{top_budget.name}[/] ({top_budget.percent_used:.0f}%)"
            )
            if over_budget:
                names = ", ".join(b.name for b in over_budget[:3])
                insight += f"  ·  [status-warn]Over: {names}[/]"
        else:
            insight = "[stat-label]No budgets yet — open Budgets to generate from spending.[/]"

        accounts = list_accounts(self.session_key)
        plaid_count = sum(1 for acct in accounts if acct.plaid_account_id)
        insight += (
            f"\n[stat-label]{len(accounts)} accounts[/]"
            f"  ·  {plaid_count} linked via Plaid"
        )
        self.query_one("#dash-insights", Static).update(insight)

        txns = list_transactions(self.session_key, limit=500)
        if self.demo_mode:
            txns = sample_transactions(txns, 0.25)
            sort_transaction_views(txns, descending=True)
        txns = txns[:12]

        table = self.query_one("#recent-txns", DataTable)
        table.clear(columns=True)
        table.add_columns("Date", "Merchant", "Category", "Amount")
        for txn in txns:
            amount = display_cents(txn.amount_cents, demo_mode=self.demo_mode)
            if txn.amount_cents < 0:
                amount = f"[negative]{amount}[/]"
            elif txn.amount_cents > 0:
                amount = f"[stat-value]{amount}[/]"
            category = txn.category or "—"
            if len(category) > 28:
                category = f"{category[:25]}…"
            table.add_row(
                str(txn.date),
                txn.merchant or "—",
                category,
                amount,
            )