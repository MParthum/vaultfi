from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

APP_NAME = "vaultfi"
SERVICE_NAME = "vaultfi"
PROJECT_ROOT = Path(__file__).resolve().parents[2]

load_dotenv(PROJECT_ROOT / ".env")

DATA_DIR = Path(os.environ.get("VAULTFI_DATA_DIR", Path.home() / ".vaultfi"))
DB_PATH = DATA_DIR / "vault.db"
SALT_PATH = DATA_DIR / "salt"
KDF_PARAMS_PATH = DATA_DIR / "kdf.json"
CONFIG_PATH = DATA_DIR / "config.json"

PLAID_ENV = os.environ.get("PLAID_ENV", "sandbox")
PLAID_CLIENT_ID = os.environ.get("PLAID_CLIENT_ID", "")
PLAID_SECRET = os.environ.get("PLAID_SECRET", "")
PLAID_LINK_PORT = int(os.environ.get("PLAID_LINK_PORT", "8765"))

IDLE_TIMEOUT_SECONDS = int(os.environ.get("VAULTFI_IDLE_TIMEOUT", "900"))
UNLOCK_MAX_ATTEMPTS = int(os.environ.get("VAULTFI_UNLOCK_MAX_ATTEMPTS", "5"))
UNLOCK_BASE_DELAY_SECONDS = float(os.environ.get("VAULTFI_UNLOCK_BASE_DELAY", "2"))


def ensure_data_dir() -> Path:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(DATA_DIR, 0o700)
    return DATA_DIR