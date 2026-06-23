from __future__ import annotations

import secrets
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from urllib.parse import urlparse

from plaid.api import plaid_api
from plaid.api_client import ApiClient
from plaid.configuration import Configuration
from plaid.model.accounts_get_request import AccountsGetRequest
from plaid.model.country_code import CountryCode
from plaid.model.item_public_token_exchange_request import ItemPublicTokenExchangeRequest
from plaid.model.link_token_create_hosted_link import LinkTokenCreateHostedLink
from plaid.model.link_token_create_request import LinkTokenCreateRequest
from plaid.model.link_token_create_request_user import LinkTokenCreateRequestUser
from plaid.model.link_token_get_request import LinkTokenGetRequest
from plaid.model.products import Products
from plaid.exceptions import ApiException
from plaid.model.transactions_sync_request import TransactionsSyncRequest

from finance.config import (
    PLAID_CLIENT_ID,
    PLAID_ENV,
    PLAID_LINK_PORT,
    PLAID_SECRET,
)
from finance.db.database import get_session
from finance.db.models import Account, PlaidItem, Transaction
from finance.security.keychain import delete_secret, get_secret, plaid_token_key, store_secret
from finance.security.crypto import encrypt_field
from finance.services.accounts import upsert_plaid_account
from finance.services.transactions import upsert_plaid_transaction

PLAID_HOSTS = {
    "sandbox": "https://sandbox.plaid.com",
    "development": "https://development.plaid.com",
    "production": "https://production.plaid.com",
}

_CALLBACK_SUCCESS_HTML = """
<html><body style="font-family: system-ui; background:#0d1117; color:#58a6ff;
display:flex; align-items:center; justify-content:center; height:100vh;">
<div style="text-align:center;">
<h1>Bank linked successfully</h1>
<p>You can close this window and return to VaultFi.</p>
</div></body></html>
"""


class PlaidEnvironmentMismatchError(RuntimeError):
    """Raised when stored Plaid tokens belong to a different environment."""


@dataclass
class PlaidConfig:
    client_id: str
    secret: str
    env: str

    @property
    def is_configured(self) -> bool:
        return bool(self.client_id and self.secret)


def _token_env(access_token: str) -> str:
    for env in ("sandbox", "production", "development"):
        if access_token.startswith(f"access-{env}-"):
            return env
    return ""


def _plaid_token_env(token: str, kind: str) -> str:
    for env in ("sandbox", "production", "development"):
        if token.startswith(f"{kind}-{env}-"):
            return env
    return ""


def _validate_token_env(access_token: str, expected_env: str) -> None:
    token_env = _token_env(access_token)
    if token_env and token_env != expected_env:
        raise PlaidEnvironmentMismatchError(
            f"Stored bank link uses Plaid '{token_env}' but your .env is set to "
            f"'{expected_env}'. Click 'Clear Linked Banks', then link again."
        )


def _validate_link_token_env(link_token: str, expected_env: str) -> None:
    token_env = _plaid_token_env(link_token, "link")
    if token_env and token_env != expected_env:
        raise PlaidEnvironmentMismatchError(
            f"Plaid returned a '{token_env}' link token but .env is '{expected_env}'. "
            "Check that PLAID_SECRET matches your PLAID_ENV in .env."
        )


def _validate_public_token_env(public_token: str, expected_env: str) -> None:
    token_env = _plaid_token_env(public_token, "public")
    if token_env and token_env != expected_env:
        raise PlaidEnvironmentMismatchError(
            f"Bank login completed in Plaid '{token_env}' but .env is '{expected_env}'. "
            "Close any old Plaid browser tabs, restart VaultFi, and use Link Bank Account again."
        )


def count_linked_banks() -> int:
    from sqlalchemy import func, select

    with get_session() as session:
        return session.scalar(select(func.count()).select_from(PlaidItem)) or 0


@dataclass
class _CallbackState:
    expected_path: str
    received: bool = False


def get_plaid_config() -> PlaidConfig:
    return PlaidConfig(
        client_id=PLAID_CLIENT_ID,
        secret=PLAID_SECRET,
        env=PLAID_ENV,
    )


def _get_client(config: PlaidConfig) -> plaid_api.PlaidApi:
    host = PLAID_HOSTS.get(config.env, PLAID_HOSTS["sandbox"])
    configuration = Configuration(
        host=host,
        api_key={
            "clientId": config.client_id,
            "secret": config.secret,
        },
    )
    return plaid_api.PlaidApi(ApiClient(configuration))


def _plaid_val(obj: object, key: str, default: object = "") -> object:
    if hasattr(obj, key):
        return getattr(obj, key)
    if isinstance(obj, dict):
        return obj.get(key, default)
    return default


def _map_account_type(plaid_type: str, subtype: str | None) -> str:
    subtype = (subtype or "").lower()
    plaid_type = (plaid_type or "").lower()
    if plaid_type == "credit":
        return "credit"
    if plaid_type == "investment":
        return "investment"
    if subtype in {"checking", "paypal"}:
        return "checking"
    if subtype in {"savings", "money market", "cd"}:
        return "savings"
    if subtype == "cash management":
        return "checking"
    return "other"


def _make_callback_handler(state: _CallbackState) -> type[BaseHTTPRequestHandler]:
    class _LinkCallbackHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:
            return

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path != state.expected_path:
                self.send_response(404)
                self.end_headers()
                return

            state.received = True
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(_CALLBACK_SUCCESS_HTML.encode("utf-8"))

    return _LinkCallbackHandler


def _open_browser(url: str) -> None:
    if sys.platform == "darwin":
        subprocess.run(["open", url], check=False)  # nosec B603 B607
        return
    import webbrowser

    if not webbrowser.open(url):
        raise RuntimeError(f"Could not open browser. Open this URL manually:\n{url}")


def _extract_public_token(link_get_resp: object) -> str | None:
    sessions = _plaid_val(link_get_resp, "link_sessions", []) or []
    for session in sessions:
        if not _plaid_val(session, "finished_at"):
            continue
        results = _plaid_val(session, "results")
        if results:
            for item in _plaid_val(results, "item_add_results", []) or []:
                token = _plaid_val(item, "public_token")
                if token:
                    return str(token)
        on_success = _plaid_val(session, "on_success")
        if on_success:
            token = _plaid_val(on_success, "public_token")
            if token:
                return str(token)
    return None


def _poll_public_token(client: plaid_api.PlaidApi, link_token: str, timeout: int = 120) -> str:
    deadline = time.time() + timeout
    while time.time() < deadline:
        response = client.link_token_get(LinkTokenGetRequest(link_token=link_token))
        token = _extract_public_token(response)
        if token:
            return token
        time.sleep(2)
    raise TimeoutError("Timed out waiting for Plaid to finish linking. Try again.")


def _wait_for_link_completion(
    client: plaid_api.PlaidApi,
    hosted_link_url: str,
    link_token: str,
    port: int,
    callback_token: str,
) -> str:
    state = _CallbackState(expected_path=f"/callback/{callback_token}")
    handler = _make_callback_handler(state)
    server = HTTPServer(("127.0.0.1", port), handler)

    def serve() -> None:
        while not state.received:
            server.handle_request()
        server.server_close()

    thread = Thread(target=serve, daemon=True)
    thread.start()

    _open_browser(str(hosted_link_url))
    thread.join(timeout=300)
    if not state.received:
        raise TimeoutError(
            "Timed out waiting for Plaid Link callback. "
            f"Open this URL manually and complete the flow:\n{hosted_link_url}"
        )

    return _poll_public_token(client, str(link_token))


def link_bank(key: bytes) -> str:
    config = get_plaid_config()
    if not config.is_configured:
        raise RuntimeError(
            "Plaid is not configured. Set PLAID_CLIENT_ID and PLAID_SECRET environment variables."
        )

    client = _get_client(config)
    callback_token = secrets.token_urlsafe(32)
    redirect_uri = f"http://127.0.0.1:{PLAID_LINK_PORT}/callback/{callback_token}"
    request = LinkTokenCreateRequest(
        products=[Products("transactions")],
        client_name="VaultFi",
        country_codes=[CountryCode("US")],
        language="en",
        user=LinkTokenCreateRequestUser(client_user_id="vaultfi-user"),
        hosted_link=LinkTokenCreateHostedLink(
            completion_redirect_uri=redirect_uri,
        ),
    )
    response = client.link_token_create(request)
    link_token = str(_plaid_val(response, "link_token"))
    _validate_link_token_env(link_token, config.env)
    hosted_link_url = _plaid_val(response, "hosted_link_url")
    if not hosted_link_url:
        raise RuntimeError("Plaid did not return a Hosted Link URL.")

    public_token = _wait_for_link_completion(
        client,
        str(hosted_link_url),
        link_token,
        PLAID_LINK_PORT,
        callback_token,
    )

    _validate_public_token_env(str(public_token), config.env)

    exchange_request = ItemPublicTokenExchangeRequest(public_token=public_token)
    exchange = client.item_public_token_exchange(exchange_request)
    access_token = str(_plaid_val(exchange, "access_token"))
    item_id = _plaid_val(exchange, "item_id")
    _validate_token_env(access_token, config.env)

    store_secret(plaid_token_key(item_id), access_token)

    institution_name = ""
    try:
        accounts_resp = client.accounts_get(AccountsGetRequest(access_token=access_token))
        item = _plaid_val(accounts_resp, "item", {})
        institution_name = str(_plaid_val(item, "institution_name", "") or "")
    except ApiException:
        pass

    from sqlalchemy import select

    with get_session() as session:
        existing = session.scalar(select(PlaidItem).where(PlaidItem.item_id == item_id))
        if existing:
            existing.plaid_env = config.env
            if institution_name:
                existing.institution_enc = encrypt_field(key, institution_name)
        else:
            session.add(
                PlaidItem(
                    item_id=item_id,
                    institution_enc=encrypt_field(key, institution_name),
                    plaid_env=config.env,
                )
            )

    return item_id


def clear_linked_banks() -> int:
    from sqlalchemy import delete, select

    removed = 0
    with get_session() as session:
        items = session.scalars(select(PlaidItem)).all()
        for item in items:
            delete_secret(plaid_token_key(item.item_id))
            removed += 1

        plaid_account_ids = session.scalars(
            select(Account.id).where(Account.plaid_account_id.isnot(None))
        ).all()
        if plaid_account_ids:
            session.execute(
                delete(Transaction).where(Transaction.account_id.in_(plaid_account_ids))
            )
            session.execute(delete(Account).where(Account.id.in_(plaid_account_ids)))

        session.execute(delete(PlaidItem))

    return removed


def sync_item(key: bytes, item_id: str) -> dict[str, int]:
    config = get_plaid_config()
    if not config.is_configured:
        raise RuntimeError("Plaid is not configured.")

    access_token = get_secret(plaid_token_key(item_id))
    if not access_token:
        raise RuntimeError(f"No access token found for item {item_id}. Re-link the bank.")

    _validate_token_env(access_token, config.env)

    client = _get_client(config)
    try:
        accounts_resp = client.accounts_get(AccountsGetRequest(access_token=access_token))
    except ApiException as exc:
        body = str(getattr(exc, "body", exc))
        if "wrong Plaid environment" in body:
            raise PlaidEnvironmentMismatchError(
                f"Stored bank link uses a different Plaid environment than '{config.env}'. "
                "Click 'Clear Linked Banks', then link again."
            ) from exc
        raise
    item = _plaid_val(accounts_resp, "item", {})
    institution_name = str(_plaid_val(item, "institution_name", "") or "")

    if institution_name:
        from sqlalchemy import select

        with get_session() as session:
            plaid_item = session.scalar(select(PlaidItem).where(PlaidItem.item_id == item_id))
            if plaid_item:
                plaid_item.institution_enc = encrypt_field(key, institution_name)

    account_id_map: dict[str, int] = {}
    accounts_synced = 0

    for acct in _plaid_val(accounts_resp, "accounts", []):
        balances = _plaid_val(acct, "balances", {})
        balance = _plaid_val(balances, "current") or 0
        balance_cents = int(round(float(balance) * 100))
        acct_type = _map_account_type(
            str(_plaid_val(acct, "type", "")),
            str(_plaid_val(acct, "subtype", "") or ""),
        )
        is_asset = acct_type != "credit"
        if acct_type == "credit" and balance_cents > 0:
            balance_cents = -balance_cents

        view = upsert_plaid_account(
            key,
            name=str(_plaid_val(acct, "name", "Account")),
            institution=institution_name,
            account_type=acct_type,
            balance_cents=balance_cents,
            plaid_account_id=str(_plaid_val(acct, "account_id")),
            plaid_item_id=item_id,
            is_asset=is_asset,
        )
        account_id_map[str(_plaid_val(acct, "account_id"))] = view.id
        accounts_synced += 1

    txns_synced = 0
    cursor: str | None = None
    has_more = True
    while has_more:
        if cursor is None:
            sync_request = TransactionsSyncRequest(access_token=access_token)
        else:
            sync_request = TransactionsSyncRequest(
                access_token=access_token,
                cursor=cursor,
            )
        sync_resp = client.transactions_sync(sync_request)
        added = _plaid_val(sync_resp, "added", []) or []
        modified = _plaid_val(sync_resp, "modified", []) or []
        for txn in list(added) + list(modified):
            plaid_acct_id = str(_plaid_val(txn, "account_id"))
            local_acct_id = account_id_map.get(plaid_acct_id)
            if local_acct_id is None:
                continue
            amount_cents = int(round(float(_plaid_val(txn, "amount", 0)) * -100))
            category = ""
            pfc = _plaid_val(txn, "personal_finance_category")
            if pfc:
                detailed = str(_plaid_val(pfc, "detailed", "") or "")
                primary = str(_plaid_val(pfc, "primary", "") or "")
                category = detailed or primary
            else:
                cat_list = _plaid_val(txn, "category", []) or []
                category = str(cat_list[0]) if cat_list else ""

            upsert_plaid_transaction(
                key,
                account_id=local_acct_id,
                txn_date=date.fromisoformat(str(_plaid_val(txn, "date"))),
                amount_cents=amount_cents,
                merchant=str(_plaid_val(txn, "merchant_name") or _plaid_val(txn, "name", "")),
                category=category,
                plaid_transaction_id=str(_plaid_val(txn, "transaction_id")),
            )
            txns_synced += 1

        cursor = _plaid_val(sync_resp, "next_cursor")
        has_more = bool(_plaid_val(sync_resp, "has_more", False))

    return {"accounts": accounts_synced, "transactions": txns_synced}


def sync_all(key: bytes) -> dict[str, int]:
    from sqlalchemy import select

    with get_session() as session:
        items = session.scalars(select(PlaidItem)).all()
    totals = {"accounts": 0, "transactions": 0, "items": 0}
    for item in items:
        result = sync_item(key, item.item_id)
        totals["accounts"] += result["accounts"]
        totals["transactions"] += result["transactions"]
        totals["items"] += 1
    return totals