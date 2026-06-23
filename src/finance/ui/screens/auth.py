from __future__ import annotations

import math

from textual.app import ComposeResult
from textual.containers import Container, Vertical
from textual.screen import Screen
from textual.widgets import Button, Checkbox, Input, Static

from finance.config import UNLOCK_BASE_DELAY_SECONDS, UNLOCK_MAX_ATTEMPTS
from finance.security.rate_limit import UnlockRateLimiter
from finance.ui.auth_types import AuthResult


class AuthScreen(Screen):
    """Master password setup or unlock."""

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, is_setup: bool = False) -> None:
        super().__init__()
        self.is_setup = is_setup
        self.session_key = None
        self._rate_limiter = UnlockRateLimiter(
            max_attempts=UNLOCK_MAX_ATTEMPTS,
            base_delay_seconds=UNLOCK_BASE_DELAY_SECONDS,
        )

    def compose(self) -> ComposeResult:
        title = "Create Master Password" if self.is_setup else "Unlock Vault"
        subtitle = (
            "Your data is encrypted locally. This password cannot be recovered."
            if self.is_setup
            else "Enter your master password to decrypt your vault."
        )
        with Container(id="auth-panel"):
            yield Static(title, id="auth-title")
            yield Static(subtitle, id="auth-subtitle")
            with Vertical():
                yield Input(placeholder="Master password", password=True, id="password")
                if not self.is_setup:
                    yield Checkbox("Demo mode", id="demo-mode")
                    yield Static(
                        "Mask balances and show limited transactions.",
                        classes="auth-hint",
                    )
                if self.is_setup:
                    yield Input(placeholder="Confirm password", password=True, id="confirm")
                yield Static("", id="auth-error")
                yield Button(
                    "Create Vault" if self.is_setup else "Unlock",
                    id="submit",
                    variant="primary",
                    classes="-primary",
                )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id != "submit":
            return
        self._submit()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._submit()

    def _submit(self) -> None:
        from finance.services.auth import setup_vault, unlock_vault

        password = self.query_one("#password", Input).value
        error = self.query_one("#auth-error", Static)

        if not password:
            error.update("[status-error]Password is required.[/]")
            return

        if not self.is_setup and self._rate_limiter.is_locked():
            wait = math.ceil(self._rate_limiter.seconds_remaining())
            error.update(
                f"[status-error]Too many failed attempts. Try again in {wait} seconds.[/]"
            )
            return

        if self.is_setup:
            confirm = self.query_one("#confirm", Input).value
            if password != confirm:
                error.update("[status-error]Passwords do not match.[/]")
                return
            if len(password) < 12:
                error.update("[status-error]Use at least 12 characters.[/]")
                return
            try:
                session = setup_vault(password)
            except RuntimeError:
                error.update("[status-error]Vault is already initialized.[/]")
                return
            self.dismiss(AuthResult(session_key=session.key, demo_mode=False))
            return

        try:
            session = unlock_vault(password)
            self._rate_limiter.record_success()
        except ValueError:
            self._rate_limiter.record_failure()
            if self._rate_limiter.is_locked():
                wait = math.ceil(self._rate_limiter.seconds_remaining())
                error.update(
                    f"[status-error]Too many failed attempts. Try again in {wait} seconds.[/]"
                )
            else:
                remaining = UNLOCK_MAX_ATTEMPTS - self._rate_limiter.failed_attempts
                error.update(
                    f"[status-error]Invalid password. {remaining} attempt(s) remaining.[/]"
                )
            self.query_one("#password", Input).value = ""
            return
        except RuntimeError:
            error.update("[status-error]Vault not initialized.[/]")
            return

        demo_mode = self.query_one("#demo-mode", Checkbox).value
        self.dismiss(AuthResult(session_key=session.key, demo_mode=demo_mode))

    def action_cancel(self) -> None:
        self.app.exit()