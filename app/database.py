"""Storage for password accounts."""
import os
from functools import lru_cache
from pathlib import Path

from sqlalchemy import Column, LargeBinary, MetaData, String, Table, create_engine, insert, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from app.config import settings

metadata = MetaData()
accounts = Table(
    "accounts",
    metadata,
    Column("id", String(32), primary_key=True),
    Column("email", String(254), nullable=False, unique=True),
    Column("name", String(120), nullable=False),
    Column("education", String(120), nullable=False),
    Column("password_salt", LargeBinary(16), nullable=False),
    Column("password_hash", LargeBinary(32), nullable=False),
)


def account_database_url() -> str | None:
    hosted = os.environ.get("VERCEL") == "1" or os.environ.get("RENDER") == "true"
    configured = settings.ACCOUNT_DATABASE_URL
    if configured:
        url = configured.get_secret_value()
        if url.startswith(("postgres://", "postgresql://")):
            return "postgresql+psycopg://" + url.split("://", 1)[1]
        if url.startswith("postgresql+psycopg://"):
            return url
        if not hosted and url.startswith("sqlite:///") and ":memory:" not in url:
            return url
        return None
    return None if hosted else "sqlite:///issuepilot-accounts.db"


@lru_cache(maxsize=1)
def account_engine(url: str) -> Engine:
    if url.startswith("sqlite:///"):
        Path(url.removeprefix("sqlite:///")).touch(mode=0o600, exist_ok=True)
    engine = create_engine(url, pool_pre_ping=True, hide_parameters=True)
    metadata.create_all(engine)
    return engine


def add_account(url: str, **fields) -> bool:
    try:
        with account_engine(url).begin() as connection:
            connection.execute(insert(accounts).values(**fields))
        return True
    except IntegrityError:
        return False


def find_account(url: str, email: str):
    statement = select(accounts.c.id, accounts.c.password_salt, accounts.c.password_hash).where(
        accounts.c.email == email
    )
    with account_engine(url).connect() as connection:
        return connection.execute(statement).one_or_none()
