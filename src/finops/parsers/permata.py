"""Permata Bank (Permata ME) notification emails.

Seen formats (all from contact.center@permatabank.co.id). The HTML holds
an Indonesian table followed by the same table in English; rows look like
'Label | : Value' (the colon sits inside the value cell).

  subject contains...            -> txn_type          direction
  "incoming transfer"            -> transfer_in        credit
  "qr pay"                       -> qris_payment       debit
  "mobile cash reservation"      -> SKIPPED: a reservation, not money moving.
                                    The "Mobile Cash" email that follows is
                                    the real withdrawal; counting both would
                                    double-count it.
  "mobile cash" / "cash withdrawal" -> cash_withdrawal debit
  "debit card transaction"       -> debit_card         debit (no merchant name in email)
  "bi-fast" / "transfer"         -> transfer_out       debit
  "top up"                       -> ewallet_topup      debit

Order matters: "mobile cash reservation" is checked before "mobile cash".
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

SENDER = "contact.center@permatabank.co.id"

# Non-transaction emails from the same sender. Listing them explicitly lets
# us tell "known, ignore" apart from "new email type we should support".
_NOT_TRANSACTIONS = ("security alert", "registration", "fingerprint", "password", "new device")

_DATE_KEYS = ("date", "tanggal")
_TIME_KEYS = ("time", "jam")
_STATUS_KEYS = ("status", "transaction status", "status transaksi")
_REF_KEYS = (
    "transaction reference number",
    "nomor referensi transaksi",
    "no. referensi transaksi",
)


class PermataParser:
    source_bank = "permata"

    def can_parse(self, sender: str, subject: str) -> bool:
        return sender == SENDER

    def parse(self, msg: EmailMessage) -> ParsedTransaction:
        subject = msg.subject.strip().lower()
        if "mobile cash reservation" in subject:
            raise SkipMessage("mobile cash reservation (the withdrawal email is the transaction)")
        if any(word in subject for word in _NOT_TRANSACTIONS):
            raise SkipMessage(f"Permata email is not a transaction notice: {msg.subject!r}")

        f = extract_key_values(msg.body_html, msg.body_text)
        if not f:
            raise ParseError("no label/value rows found in Permata email")

        common = dict(
            source_bank=self.source_bank,
            status=parse_status(first(f, *_STATUS_KEYS)),
            txn_ts=parse_datetime(first(f, *_DATE_KEYS), first(f, *_TIME_KEYS)),
            reference_no=first(f, *_REF_KEYS),
            raw_fields=f,
        )

        if "incoming transfer" in subject:
            return ParsedTransaction(
                txn_type="transfer_in",
                direction="credit",
                amount=parse_amount(first(f, "amount", "nominal")),
                counterparty=first(f, "sender name", "nama pengirim"),
                counterparty_detail=first(f, "sender bank", "bank pengirim"),
                **common,
            )

        if "qr pay" in subject:
            return ParsedTransaction(
                txn_type="qris_payment",
                direction="debit",
                amount=parse_amount(first(f, "total amount", "total nominal", "amount")),
                counterparty=first(f, "merchant name", "nama merchant"),
                counterparty_detail=first(f, "acquiring name", "nama acquirer"),
                **common,
            )

        if "mobile cash" in subject or "cash withdrawal" in subject:
            return ParsedTransaction(
                txn_type="cash_withdrawal",
                direction="debit",
                amount=parse_amount(first(f, "amount", "nominal")),
                counterparty="Cash withdrawal",
                counterparty_detail=first(f, "category", "kategori"),
                **common,
            )

        if "debit card" in subject:
            return ParsedTransaction(
                txn_type="debit_card",
                direction="debit",
                amount=parse_amount(first(f, "amount", "nominal")),
                counterparty="Debit card purchase",
                counterparty_detail=None,
                **common,
            )

        if "top up" in subject:
            return ParsedTransaction(
                txn_type="ewallet_topup",
                direction="debit",
                amount=parse_amount(first(f, "top up amount", "nominal isi ulang", "amount")),
                fee=parse_amount(first(f, "transaction fee", "biaya transaksi") or "0"),
                counterparty=first(f, "category top up", "kategori isi ulang", "category"),
                counterparty_detail=first(f, "category", "kategori"),
                **common,
            )

        if "bi-fast" in subject or "transfer" in subject:
            return ParsedTransaction(
                txn_type="transfer_out",
                direction="debit",
                amount=parse_amount(first(f, "amount", "nominal")),
                fee=parse_amount(first(f, "transaction fee", "biaya transaksi") or "0"),
                counterparty=first(f, "beneficiary name", "nama penerima"),
                counterparty_detail=first(f, "destination bank", "bank tujuan"),
                **common,
            )

        raise UnsupportedMessage(f"no Permata parser for subject {msg.subject!r}")
