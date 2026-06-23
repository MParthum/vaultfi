from __future__ import annotations

import time

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, Vertical
from textual.events import Key
from textual.widgets import Footer, Header, Static

from finance.config import IDLE_TIMEOUT_SECONDS
from finance.db.database import is_initialized
from finance.ui.auth_types import AuthResult
from finance.ui.screens import (
    AccountsPanel,
    AuthScreen,
    BudgetsPanel,
    DashboardPanel,
    SyncPanel,
    TransactionsPanel,
)


class VaultFiApp(App):
    TITLE = "VaultFi"
    SUB_TITLE = "Secure Terminal Finance"
    CSS_PATH = "theme.tcss"

    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("d", "show_dashboard", "Dashboard"),
        Binding("a", "show_accounts", "Accounts"),
        Binding("t", "show_transactions", "Transactions"),
        Binding("b", "show_budgets", "Budgets"),
        Binding("s", "show_sync", "Sync"),
        Binding("r", "refresh", "Refresh"),
        Binding("l", "lock", "Lock"),
    ]

    session_key: bytes = b""
    demo_mode: bool = False
    _panels: dict[str, Static] = {}
    _nav_items: dict[str, Static] = {}
    _last_activity: float = 0.0
    _idle_timer = None

    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal(id="main-layout"):
            with Vertical(id="sidebar"):
                for nav_id, label in [
                    ("dashboard", "◆ Dashboard"),
                    ("accounts", "◇ Accounts"),
                    ("transactions", "◇ Transactions"),
                    ("budgets", "◇ Budgets"),
                    ("sync", "◇ Bank Sync"),
                ]:
                    classes = "nav-item -active" if nav_id == "dashboard" else "nav-item"
                    yield Static(label, id=f"nav-{nav_id}", classes=classes)
            yield Container(id="content")
        yield Footer()

    def on_mount(self) -> None:
        self.push_screen(
            AuthScreen(is_setup=not is_initialized()),
            self._on_authenticated,
        )

    def _touch_activity(self) -> None:
        if self.session_key:
            self._last_activity = time.time()

    def _start_idle_timer(self) -> None:
        self._last_activity = time.time()
        if self._idle_timer is not None:
            self._idle_timer.stop()
        self._idle_timer = self.set_interval(30, self._check_idle)

    def _check_idle(self) -> None:
        if not self.session_key:
            return
        if time.time() - self._last_activity >= IDLE_TIMEOUT_SECONDS:
            self._lock_vault("Vault locked due to inactivity.")

    def _clear_session(self) -> None:
        self.session_key = b""
        self.demo_mode = False
        self._panels = {}
        self._nav_items = {}
        self.sub_title = "Secure Terminal Finance"
        content = self.query_one("#content", Container)
        content.remove_children()

    def _lock_vault(self, message: str) -> None:
        if not self.session_key:
            return
        self._clear_session()
        self.notify(message)
        self.push_screen(AuthScreen(is_setup=False), self._on_authenticated)

    def _on_authenticated(self, result: AuthResult | None) -> None:
        if result is None:
            self.exit()
            return

        self.session_key = result.session_key
        self.demo_mode = result.demo_mode
        if self.demo_mode:
            self.sub_title = "Demo Mode — Amounts Masked"
        else:
            self.sub_title = "Secure Terminal Finance"

        panel_kwargs = {"demo_mode": self.demo_mode}
        self._panels = {
            "dashboard": DashboardPanel(self.session_key, **panel_kwargs),
            "accounts": AccountsPanel(self.session_key, **panel_kwargs),
            "transactions": TransactionsPanel(self.session_key, **panel_kwargs),
            "budgets": BudgetsPanel(self.session_key, **panel_kwargs),
            "sync": SyncPanel(self.session_key, **panel_kwargs),
        }
        self._nav_items = {
            name: self.query_one(f"#nav-{name}", Static)
            for name in self._panels
        }
        content = self.query_one("#content", Container)
        for panel in self._panels.values():
            content.mount(panel)
            panel.display = False
        self._show_panel("dashboard")
        self._start_idle_timer()

    def on_key(self, event: Key) -> None:
        self._touch_activity()

    def _show_panel(self, name: str) -> None:
        if not self.session_key or not self._panels:
            return
        for nav_name, nav in self._nav_items.items():
            nav.set_class(nav_name == name, "-active")

        for panel_name, panel in self._panels.items():
            if panel_name == name:
                panel.display = True
                self._schedule_refresh(panel)
            else:
                panel.display = False

    def _schedule_refresh(self, panel: Static) -> None:
        if hasattr(panel, "refresh_data"):
            self.call_after_refresh(panel.refresh_data)

    def refresh_all_panels(self) -> None:
        for panel in self._panels.values():
            if panel.is_mounted:
                self._schedule_refresh(panel)

    def refresh_visible_panel(self) -> None:
        for panel in self._panels.values():
            if panel.is_mounted and panel.display:
                self._schedule_refresh(panel)

    def action_lock(self) -> None:
        if self.session_key:
            self._lock_vault("Vault locked.")

    def action_show_dashboard(self) -> None:
        if self.session_key:
            self._show_panel("dashboard")

    def action_show_accounts(self) -> None:
        if self.session_key:
            self._show_panel("accounts")

    def action_show_transactions(self) -> None:
        if self.session_key:
            self._show_panel("transactions")

    def action_show_budgets(self) -> None:
        if self.session_key:
            self._show_panel("budgets")

    def action_show_sync(self) -> None:
        if self.session_key:
            self._show_panel("sync")

    def action_refresh(self) -> None:
        if self.session_key:
            self.refresh_visible_panel()
            self.notify("Refreshed.")


def run_app() -> None:
    VaultFiApp().run()