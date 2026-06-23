from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker

from finance.config import DB_PATH, ensure_data_dir
from finance.db.models import AppSettings, Base


def get_engine():
    ensure_data_dir()
    engine = create_engine(f"sqlite:///{DB_PATH}", echo=False)
    return engine


def _migrate_schema(engine) -> None:
    inspector = inspect(engine)
    table_names = set(inspector.get_table_names())

    if "plaid_items" in table_names:
        columns = {col["name"] for col in inspector.get_columns("plaid_items")}
        if "plaid_env" not in columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE plaid_items ADD COLUMN plaid_env VARCHAR(32) DEFAULT ''"))

    if "transactions" in table_names:
        columns = {col["name"] for col in inspector.get_columns("transactions")}
        if "budget_override_enc" not in columns:
            with engine.begin() as conn:
                conn.execute(
                    text("ALTER TABLE transactions ADD COLUMN budget_override_enc TEXT DEFAULT ''")
                )


def init_db() -> None:
    engine = get_engine()
    Base.metadata.create_all(engine)
    _migrate_schema(engine)
    os.chmod(DB_PATH, 0o600)


def is_initialized() -> bool:
    if not DB_PATH.exists():
        return False
    engine = get_engine()
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        return session.scalar(select(AppSettings.id).limit(1)) is not None


@contextmanager
def get_session() -> Iterator[Session]:
    engine = get_engine()
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()