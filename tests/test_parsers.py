from decimal import Decimal

import pytest

from finops.parsers import parse_message
from tests.fixtures import emails as E

BY_ID = {m.message_id: m for m in E.ALL}


def parsed(message_id):
    outcome = parse_message(BY_ID[message_id])
    assert outcome.status == "parsed", outcome.note
    return outcome.transaction


def test_bca_qris():
    t = parsed("m01")
    assert (t.source_bank, t.txn_type, t.direction, t.status) == (
        "bca", "qris_payment", "debit", "success")  # fmt: skip
    assert t.amount == Decimal("18500.00")
    assert t.counterparty == "KOPI CONTOH NUSANTARA"
    assert t.counterparty_detail == "GOPAY"
    assert t.reference_no == "TESTQRS0001"
    assert t.txn_ts.isoformat() == "2026-12-01T10:15:08+07:00"


def test_bca_failed_payment_is_parsed_but_marked_failed():
    # Kept in raw (it's a fact that it happened), filtered out in dbt staging.
    assert parsed("m02").status == "failed"


def test_bca_transfer():
    t = parsed("m03")
    assert t.txn_type == "transfer_out"
    assert t.counterparty == "SITI RAHAYU"
    assert t.amount == Decimal("75000.00")


def test_bca_virtual_account_topup_splits_fee():
    t = parsed("m04")
    assert t.txn_type == "va_payment"
    assert t.amount == Decimal("100000.00")  # principal only
    assert t.fee == Decimal("1000.00")  # fee kept separately
    assert "GOPAY TOPUP" in t.counterparty


def test_bca_ewallet_transfer():
    t = parsed("m05")
    assert t.txn_type == "ewallet_transfer"
    assert t.counterparty == "RUDI HARTONO"
    assert t.counterparty_detail == "OVO"


def test_bca_cash_withdrawal():
    t = parsed("m06")
    assert t.txn_type == "cash_withdrawal"
    assert t.amount == Decimal("200000.00")


def test_permata_incoming_transfer_is_credit():
    t = parsed("m07")
    assert (t.source_bank, t.txn_type, t.direction) == ("permata", "transfer_in", "credit")
    assert t.counterparty == "PT CONTOH SEJAHTERA"
    assert t.amount == Decimal("1500000.00")
    assert t.txn_ts.isoformat() == "2026-12-06T11:55:46+07:00"


def test_permata_qr_pay_amount_without_currency():
    t = parsed("m09")
    assert t.txn_type == "qris_payment"
    assert t.amount == Decimal("25000.00")
    assert t.counterparty == "WARUNG CONTOH"
    assert t.txn_ts.isoformat() == "2026-11-17T12:48:59+07:00"


def test_permata_mobile_cash():
    assert parsed("m10").txn_type == "cash_withdrawal"


def test_permata_mobile_cash_reservation_is_skipped():
    # Otherwise every cash withdrawal would be counted twice.
    assert parse_message(BY_ID["m11"]).status == "skipped"


def test_permata_debit_card():
    t = parsed("m12")
    assert t.txn_type == "debit_card"
    assert t.amount == Decimal("250000.00")


def test_permata_bifast_with_italic_markup():
    t = parsed("m13")
    assert t.txn_type == "transfer_out"
    assert t.counterparty == E.OWNER
    assert t.counterparty_detail == "BCA"


def test_permata_topup_uses_english_table():
    t = parsed("m14")
    assert t.txn_type == "ewallet_topup"
    assert t.amount == Decimal("50000.00")
    assert t.counterparty == "Go-Pay Customer"
    assert t.txn_ts.month == 5


def test_known_security_email_is_skipped():
    assert parse_message(BY_ID["m15"]).status == "skipped"


def test_new_email_type_is_unsupported_not_failed():
    outcome = parse_message(BY_ID["m16"])
    assert outcome.status == "unsupported"
    assert "Bill Payment" in outcome.note


def test_unknown_sender_is_unsupported():
    m = E.msg("x1", "promo@example.com", "Big sale", "<p>hi</p>")
    assert parse_message(m).status == "unsupported"


def test_transaction_email_without_rows_fails():
    m = E.msg("x2", E.BCA, "Internet Transaction Journal", "<p>empty</p>")
    outcome = parse_message(m)
    assert outcome.status == "failed"


@pytest.mark.parametrize("m", [m for m in E.ALL], ids=lambda m: m.message_id)
def test_every_fixture_has_a_definite_outcome(m):
    assert parse_message(m).status in {"parsed", "skipped", "unsupported"}
