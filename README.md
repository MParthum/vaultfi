# VaultFi

Secure terminal personal finance tracker with encrypted local storage, net worth tracking, budgeting, and optional Plaid bank sync.

Built with [Textual](https://textual.textualize.io/) — a full TUI that runs in your terminal.

## Features

- **Encrypted vault** — accounts, balances, transactions, and budgets encrypted at rest with AES-256-GCM
- **Net worth dashboard** — assets, liabilities, and recent activity at a glance
- **Manual accounts** — add checking, savings, credit, investment, and other accounts without bank sync
- **Transactions** — search, filter, sort, and assign budget overrides per transaction
- **Budgets** — monthly limits, auto-generation from spending history, and merchant/category mapping rules
- **Bank sync (optional)** — link institutions via Plaid Hosted Link; balances and transactions sync locally
- **Demo mode** — mask amounts and limit visible transactions when unlocking (useful for screen sharing)
- **Auto-lock** — vault locks after idle timeout; manual lock with `l`

## Requirements

- Python 3.11+
- macOS (Plaid tokens stored in Keychain via `keyring`; other platforms may work but are untested)

## Quick Start

```bash
git clone <repo-url> finance
cd finance
python -m venv .venv
source .venv/bin/activate
pip install -e .
vaultfi
```

On first launch, create a master password (minimum 12 characters). This cannot be recovered if lost.

## Keyboard Shortcuts

| Key | Action |
|-----|--------|
| `d` | Dashboard |
| `a` | Accounts |
| `t` | Transactions |
| `b` | Budgets |
| `s` | Bank Sync |
| `r` | Refresh current panel |
| `l` | Lock vault |
| `q` | Quit |

## CLI Commands

Running `vaultfi` with no arguments launches the TUI. Additional commands:

```bash
# Preview suggested budget limits from spending history
vaultfi budgets generate --dry-run

# Create or update budgets from the last 3 months of transactions
vaultfi budgets generate

# Analyze a longer history window
vaultfi budgets generate --months 6
```

Budget generation uses actual spending patterns (peak and average monthly spend per category), not income estimates.

## Bank Sync (Plaid)

Plaid is optional. Manual accounts work without any API credentials.

1. Create a free [Plaid developer account](https://dashboard.plaid.com/signup)
2. Copy `.env.example` to `.env` and add your Client ID and Secret
3. In VaultFi, go to **Bank Sync** → **Link Bank Account**
4. Plaid opens in your browser for secure authentication
5. Use **Sync All Accounts** to pull balances and transactions

**Sandbox testing:** set `PLAID_ENV=sandbox` and use test credentials `user_good` / `pass_good`.

**Moving to real banks:** request Production access in the Plaid dashboard, update `PLAID_SECRET` to your production secret, and set `PLAID_ENV=production`. If you previously linked sandbox institutions, use **Clear Linked Banks** before linking real accounts — tokens from different environments are not interchangeable.

Access tokens are stored in your OS keychain, never in plaintext on disk.

## Security

- All sensitive fields encrypted at rest with AES-256-GCM
- Master password hashed with Argon2id; encryption key derived via Argon2id
- Plaid access tokens stored in macOS Keychain (via `keyring`)
- Database and config stored in `~/.vaultfi/` with restrictive file permissions (`0700`)
- Failed unlock attempts are rate-limited with exponential backoff
- Vault auto-locks after configurable idle period (default 15 minutes)

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `VAULTFI_DATA_DIR` | `~/.vaultfi` | Data storage location |
| `PLAID_CLIENT_ID` | — | Plaid API client ID |
| `PLAID_SECRET` | — | Plaid API secret |
| `PLAID_ENV` | `sandbox` | `sandbox`, `development`, or `production` |
| `PLAID_LINK_PORT` | `8765` | Local callback port for Plaid Link |
| `VAULTFI_IDLE_TIMEOUT` | `900` | Auto-lock after idle seconds (15 min) |
| `VAULTFI_UNLOCK_MAX_ATTEMPTS` | `5` | Failed unlock attempts before lockout |
| `VAULTFI_UNLOCK_BASE_DELAY` | `2` | Base delay in seconds for unlock backoff |

## Project Layout

```
src/finance/
├── cli.py              # Entry point and CLI subcommands
├── config.py           # Paths and environment configuration
├── db/                 # SQLAlchemy models and database layer
├── security/           # Encryption, keychain, rate limiting
├── services/           # Business logic (accounts, budgets, plaid sync, etc.)
└── ui/                 # Textual TUI screens and theme
```