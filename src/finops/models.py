"""Plain data objects passed between the pipeline stages.

Keeping these as small frozen dataclasses (no I/O, no logic) makes every
stage easy to test: a parser takes an EmailMessage and returns a
ParsedTransaction, nothing else.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal


@dataclass(frozen=True)
class EmailMessage:
    message_id: str
    thread_id: str
    internal_ts: datetime  # timezone-aware, UTC
    sender: str  # bare, lower-cased address
    subject: str
    body_html: str | None
    body_text: str | None


@dataclass(frozen=True)
class ParsedTransaction:
    source_bank: str  # 'bca' | 'permata'
    txn_type: str  # qris_payment, transfer_out, transfer_in, ...
    status: str  # 'success' | 'failed'
    txn_ts: datetime  # timezone-aware, Asia/Jakarta
    direction: str  # 'debit' (money out) | 'credit' (money in)
    amount: Decimal  # principal, always >= 0
    fee: Decimal = Decimal("0")
    counterparty: str | None = None
    counterparty_detail: str | None = None
    reference_no: str | None = None
    raw_fields: dict[str, str] = field(default_factory=dict)
