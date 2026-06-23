from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import Button, Static

from finance.services.plaid_sync import (
    PlaidEnvironmentMismatchError,
    clear_linked_banks,
    count_linked_banks,
    get_plaid_config,
    link_bank,
    sync_all,
)


class SyncPanel(Static):
    def __init__(self, session_key: bytes, *, demo_mode: bool = False) -> None:
        super().__init__()
        self.session_key = session_key
        self.demo_mode = demo_mode

    def compose(self) -> ComposeResult:
        yield Static("Bank Sync", classes="section-title")
        yield Static("", id="plaid-status")
        with Vertical():
            yield Button("Link Bank Account", id="link-bank", classes="-primary")
            yield Button("Sync All Accounts", id="sync-all")
            yield Button("Clear Linked Banks", id="clear-banks", classes="-danger")
        yield Static(
            "Plaid Hosted Link opens in your browser for secure authentication. "
            "When finished, you'll be redirected back to VaultFi automatically. "
            "Access tokens are stored in your OS keychain — never in plaintext on disk.",
            id="plaid-hint",
        )
        yield Static("", id="sync-result")

    def on_mount(self) -> None:
        self._update_status()
        self._apply_demo_state()

    def _apply_demo_state(self) -> None:
        if not self.demo_mode:
            return
        for button in (
            self.query_one("#link-bank", Button),
            self.query_one("#sync-all", Button),
            self.query_one("#clear-banks", Button),
        ):
            button.disabled = True
        self.query_one("#sync-result", Static).update(
            "[status-warn]Demo mode — bank sync actions are disabled.[/]"
        )

    def _update_status(self) -> None:
        config = get_plaid_config()
        status = self.query_one("#plaid-status", Static)
        if config.is_configured:
            linked = count_linked_banks()
            if config.env == "production":
                env_note = (
                    f"{linked} bank(s) linked. Use Link Bank Account for real institutions."
                    if linked
                    else "No banks linked yet. Use Link Bank Account (not Sync)."
                )
            else:
                env_note = "Sandbox mode — use user_good / pass_good to test."
            status.update(
                f"[status-ok]Plaid configured[/] (env: {config.env})\n{env_note}"
            )
        else:
            status.update(
                "[status-warn]Plaid not configured[/]\n"
                "Add PLAID_CLIENT_ID and PLAID_SECRET to your .env file."
            )

    def _show_error(self, message: str) -> None:
        self.query_one("#sync-result", Static).update(f"[status-error]{message}[/]")
        self.notify(message, severity="error")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if self.demo_mode:
            self.notify("Bank sync is disabled in demo mode.", severity="warning")
            return

        result = self.query_one("#sync-result", Static)
        if event.button.id == "link-bank":
            try:
                self.notify("Opening Plaid Link in your browser...")
                item_id = link_bank(self.session_key)
                result.update(f"[status-ok]Linked bank item: {item_id}[/]")
                self.notify("Bank linked successfully.")
                self.app.refresh_all_panels()
            except PlaidEnvironmentMismatchError as exc:
                self._show_error(str(exc))
            except TimeoutError as exc:
                self._show_error(str(exc))
            except RuntimeError as exc:
                self._show_error(str(exc))
            except Exception as exc:
                self._show_error(
                    f"Bank linking failed: {exc}"
                )
        elif event.button.id == "sync-all":
            try:
                self.notify("Syncing accounts and transactions...")
                totals = sync_all(self.session_key)
                result.update(
                    f"[status-ok]Synced {totals['items']} institution(s): "
                    f"{totals['accounts']} accounts, {totals['transactions']} transactions[/]"
                )
                self.notify("Sync complete.")
                self.app.refresh_all_panels()
            except PlaidEnvironmentMismatchError as exc:
                self._show_error(str(exc))
            except RuntimeError as exc:
                self._show_error(str(exc))
            except Exception as exc:
                self._show_error(f"Sync failed: {exc}")
        elif event.button.id == "clear-banks":
            try:
                removed = clear_linked_banks()
                result.update(
                    f"[status-ok]Cleared {removed} linked bank(s). "
                    "Use Link Bank Account to connect again.[/]"
                )
                self.notify("Linked banks cleared.")
                self.app.refresh_all_panels()
            except Exception:
                self._show_error("Could not clear linked banks.")