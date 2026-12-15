"""Configuration, read from environment variables (or a local .env file).

Why env vars? The same code runs on your laptop (values from .env) and in
GitHub Actions (values from repository secrets) without any change. Secrets
never live in the code or in git.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

# Gmail senders we treat as transaction sources. Anything else is ignored at
# query time, so promo mail from the same banks never reaches the pipeline.
DEFAULT_SENDERS = ("bca@bca.co.id", "contact.center@permatabank.co.id")


class ConfigError(RuntimeError):
    """Raised when a required setting is missing."""


def _require(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ConfigError(f"Missing required environment variable: {name}")
    return value


@dataclass(frozen=True)
class DbSettings:
    host: str
    port: int
    dbname: str
    user: str
    password: str
    sslmode: str = "require"

    @classmethod
    def from_env(cls) -> DbSettings:
        load_dotenv()
        return cls(
            host=_require("SUPABASE_DB_HOST"),
            port=int(os.environ.get("SUPABASE_DB_PORT", "5432")),
            dbname=os.environ.get("SUPABASE_DB_NAME", "postgres"),
            user=_require("SUPABASE_DB_USER"),
            password=_require("SUPABASE_DB_PASSWORD"),
            # Local test databases (CI service container) run without TLS.
            sslmode=os.environ.get("SUPABASE_DB_SSLMODE", "require"),
        )

    def conninfo(self) -> str:
        # psycopg accepts keyword/value strings; values with spaces must be quoted.
        def q(v: object) -> str:
            s = str(v).replace("\\", "\\\\").replace("'", "\\'")
            return f"'{s}'"

        parts = {
            "host": self.host,
            "port": self.port,
            "dbname": self.dbname,
            "user": self.user,
            "password": self.password,
            "sslmode": self.sslmode,
            "application_name": "finops",
        }
        return " ".join(f"{k}={q(v)}" for k, v in parts.items())


@dataclass(frozen=True)
class GmailSettings:
    client_id: str
    client_secret: str
    refresh_token: str

    @classmethod
    def from_env(cls) -> GmailSettings:
        load_dotenv()
        return cls(
            client_id=_require("GMAIL_CLIENT_ID"),
            client_secret=_require("GMAIL_CLIENT_SECRET"),
            refresh_token=_require("GMAIL_REFRESH_TOKEN"),
        )


@dataclass(frozen=True)
class PipelineSettings:
    senders: tuple[str, ...] = DEFAULT_SENDERS
    lookback_days: int = 2
    initial_backfill_days: int = 120

    @classmethod
    def from_env(cls) -> PipelineSettings:
        load_dotenv()
        senders = os.environ.get("FINOPS_SENDERS")
        return cls(
            senders=tuple(s.strip() for s in senders.split(",")) if senders else DEFAULT_SENDERS,
            lookback_days=int(os.environ.get("FINOPS_LOOKBACK_DAYS", "2")),
            initial_backfill_days=int(os.environ.get("FINOPS_INITIAL_BACKFILL_DAYS", "120")),
        )
