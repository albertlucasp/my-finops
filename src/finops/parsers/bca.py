"""BCA (myBCA) notification emails.

Seen formats (all from bca@bca.co.id, HTML with 'Label | : | Value' rows):
  subject "Internet Transaction Journal"
    - Transaction Type "QRIS Payment"              -> qris_payment
    - Transaction Type "e-Wallet - <WALLET>"       -> ewallet_transfer
    - Transfer Type "Transfer to BCA Virtual Account" -> va_payment
      (also used for e-wallet top-ups, e.g. "... / GOPAY TOPUP")
    - Transfer Type "Transfer to ..." (account, other bank, BI-FAST) -> transfer_out
  subject "Cash Withdrawal Successful" (cardless)  -> cash_withdrawal
All of these are money leaving the account, so direction is always 'debit'.
BCA does not email incoming transfers, so BCA income has to come from
another source (see manual entries).
"""

from __future__ import annotations

from finops.models import EmailMessage, ParsedTransaction
from finops.parsers.base import (
    ParseError,
    SkipMessage,
    UnsupportedMessage,
    extract_key_values,
    first,
    parse_amount,
    parse_datetime,
    parse_status,
)

SENDER = "bca@bca.co.id"
TRANSACTION_SUBJECTS = {"internet transaction journal", "cash withdrawal successful"}
# Known non-transaction emails from the same sender (security notices etc.).
_NOT_TRANSACTIONS = ("biometric", "new device", "login", "password", "activation")


class BcaParser:
    source_bank = "bca"

    def can_parse(self, sender: str, subject: str) -> bool:
        return sender == SENDER

    def parse(self, msg: EmailMessage) -> ParsedTransaction:
        subject = msg.subject.strip().lower()
        if subject not in TRANSACTION_SUBJECTS:
            if any(word in subject for word in _NOT_TRANSACTIONS):
                raise SkipMessage(f"BCA email is not a transaction notice: {msg.subject!r}")
            raise UnsupportedMessage(f"no BCA parser for subject {msg.subject!r}")

        f = extract_key_values(msg.body_html, msg.body_text)
        if not f:
            raise ParseError("no label/value rows found in BCA email")

        txn_type_label = (first(f, "transaction type") or "").lower()
        transfer_label = (first(f, "transfer type") or "").lower()
        common = dict(
            source_bank=self.source_bank,
            status=parse_status(first(f, "status")),
            txn_ts=parse_datetime(first(f, "transaction date")),
            direction="debit",
            reference_no=first(f, "reference no.", "reference no", "reference number"),
            raw_fields=f,
        )

        if subject == "cash withdrawal successful" or "withdraw" in transfer_label:
            return ParsedTransaction(
                txn_type="cash_withdrawal",
                amount=parse_amount(first(f, "amount", "total payment")),
                counterparty="Cash withdrawal",
                counterparty_detail=first(f, "transfer type"),
                **common,
            )

        if txn_type_label.startswith("qris"):
            return ParsedTransaction(
                txn_type="qris_payment",
                amount=parse_amount(first(f, "total payment", "amount")),
                counterparty=first(f, "payment to", "merchant name"),
                counterparty_detail=first(f, "acquirer"),
                **common,
            )

        if txn_type_label.startswith("e-wallet"):
            wallet = first(f, "transaction type") or ""
            return ParsedTransaction(
                txn_type="ewallet_transfer",
                amount=parse_amount(first(f, "amount", "total payment")),
                fee=parse_amount(first(f, "admin fee") or "0"),
                counterparty=first(f, "name"),
                counterparty_detail=wallet.split(" - ", 1)[-1].strip() or None,
                **common,
            )

        if "virtual account" in transfer_label:
            return ParsedTransaction(
                txn_type="va_payment",
                amount=parse_amount(first(f, "pay amount", "amount", "total payment")),
                fee=parse_amount(first(f, "admin fee") or "0"),
                counterparty=first(f, "company/product name", "name"),
                counterparty_detail=first(f, "transfer type"),
                **common,
            )

        if transfer_label.startswith("transfer"):
            return ParsedTransaction(
                txn_type="transfer_out",
                amount=parse_amount(first(f, "transfer amount", "amount")),
                fee=parse_amount(first(f, "transfer fee", "admin fee") or "0"),
                counterparty=first(f, "beneficiary name"),
                counterparty_detail=first(f, "transfer type"),
                **common,
            )

        raise ParseError(
            f"unknown BCA transaction type: {first(f, 'transaction type', 'transfer type')!r}"
        )
