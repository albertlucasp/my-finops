"""Synthetic bank emails for tests.

These copy the STRUCTURE of real BCA and Permata notifications (nested
layout tables, 'Label | : | Value' rows, bilingual Permata tables) but every
value is invented: names, merchants, amounts, account and reference numbers.
Never paste a real email into this repo; write a new fake in the same shape.
"""

from __future__ import annotations

from datetime import UTC, datetime

from finops.models import EmailMessage

OWNER = "ANDI PRATAMA"


def bca_html(rows: list[tuple[str, str]], greeting: str = "Hello") -> str:
    """BCA: data rows are 3 cells (label, ':', value) inside nested layout tables."""
    data = "\n".join(f"<tr><td>{k}</td><td>:</td><td>{v}</td></tr>" for k, v in rows)
    return f"""<html><body>
<table><tr><td>
  <table><tr><td><img src="logo.png"></td></tr></table>
  <table><tr><td></td><td>{greeting} {OWNER},<br>You just made a transaction through myBCA.
    <br>Here are the details of your transaction :</td></tr></table>
  <table>{data}</table>
  <table><tr><td>Please save this email as your transaction reference.</td></tr></table>
</td></tr></table>
<table><tr><td></td></tr><tr><td> </td><td></td></tr></table>
</body></html>"""


def permata_html(id_rows: list[tuple[str, str]], en_rows: list[tuple[str, str]]) -> str:
    """Permata: an Indonesian table, a divider, then the same table in English.
    Rows are 2 cells and the colon lives inside the value cell."""

    def table(rows: list[tuple[str, str]], lang: str) -> str:
        body = "\n".join(f"<tr><td>{k}</td><td>: {v}</td></tr>" for k, v in rows)
        return f'<table class="notification-content-table-{lang}">{body}</table>'

    return f"""<html><body><div class="notification-email">
<p>Terima kasih Anda telah bertransaksi dengan Permata Bank.</p>
{table(id_rows, "id")}
<hr>
<p>Thank you for transacting with Permata Bank.</p>
{table(en_rows, "en")}
</div></body></html>"""


def msg(message_id: str, sender: str, subject: str, html: str | None = None,
        text: str | None = None, ts: datetime | None = None) -> EmailMessage:  # fmt: skip
    return EmailMessage(
        message_id=message_id,
        thread_id=f"t-{message_id}",
        internal_ts=ts or datetime(2026, 12, 1, 3, 0, tzinfo=UTC),
        sender=sender,
        subject=subject,
        body_html=html,
        body_text=text,
    )


BCA = "bca@bca.co.id"
PERMATA = "contact.center@permatabank.co.id"

BCA_QRIS = bca_html([
    ("Status", "Successful"),
    ("Transaction Date", "01 Dec 2026 10:15:08"),
    ("Transaction Type", "QRIS Payment"),
    ("Payment to", "KOPI CONTOH NUSANTARA"),
    ("Merchant Location", "JAKARTA SELATAN, 12345, ID"),
    ("Acquirer", "GOPAY"),
    ("Source of Fund", "TAHAPAN - 1234****99"),
    ("Total Payment", "IDR 18,500.00"),
    ("Reference No.", "TESTQRS0001"),
])  # fmt: skip

BCA_QRIS_FAILED = BCA_QRIS.replace("Successful", "Failed").replace("TESTQRS0001", "TESTQRS0002")

BCA_TRANSFER = bca_html([
    ("Status", "Successful"),
    ("Transaction Date", "02 Dec 2026 12:10:44"),
    ("Transfer Type", "Transfer to BCA Account"),
    ("Source of Fund", "1234xxxx99"),
    ("Beneficiary Account", "0000000001"),
    ("Beneficiary Name", "SITI RAHAYU"),
    ("Transfer Amount", "IDR 75,000.00"),
    ("Remarks", "-"),
    ("Reference No.", "TESTTRF0001"),
], greeting="Hi")  # fmt: skip

BCA_VA_TOPUP = bca_html([
    ("Status", "Successful"),
    ("Transaction Date", "03 Dec 2026 22:29:04"),
    ("Transfer Type", "Transfer to BCA Virtual Account"),
    ("BCA Virtual Account No.", "00000000000000001"),
    ("Company/Product Name", "PT DOMPET ANAK BANGSA / GOPAY TOPUP"),
    ("Pay Amount", "IDR 100,000.00"),
    ("Admin Fee", "IDR 1,000.00"),
    ("Total Payment", "IDR 101,000.00"),
    ("Reference No.", "TESTTVA0001"),
])  # fmt: skip

BCA_EWALLET = bca_html([
    ("Status", "Successful"),
    ("Transaction Date", "04 Dec 2026 12:09:01"),
    ("Transaction Type", "e-Wallet - OVO"),
    ("Name", "RUDI HARTONO"),
    ("Amount", "IDR 20,000.00"),
    ("Admin Fee", "IDR 0.00"),
    ("Total Payment", "IDR 20,000.00"),
    ("Reference No.", "TESTTPP0001"),
])  # fmt: skip

BCA_CASH = bca_html([
    ("Status", "Successful"),
    ("Transaction Date", "05 Dec 2026 17:14:10"),
    ("Transfer Type", "Cardless - Withdraw Cash"),
    ("Amount", "IDR 200,000.00"),
    ("Reference No.", "TEST-CASH-0001"),
])  # fmt: skip

PERMATA_INCOMING = permata_html(
    [("Tanggal", "06 Dec 2026"), ("Jam", "11:55:46"), ("Bank Pengirim", "BANK CONTOH"),
     ("Nama Pengirim", "PT CONTOH SEJAHTERA"), ("Nominal", "IDR 1,500,000.00"),
     ("Nomor Referensi Transaksi", "TESTIN0001")],
    [("Date", "06 Dec 2026"), ("Time", "11:55:46"), ("Sender Bank", "BANK CONTOH"),
     ("Sender Name", "PT CONTOH SEJAHTERA"), ("Amount", "IDR 1,500,000.00"),
     ("Transaction Reference Number", "TESTIN0001")],
)  # fmt: skip

PERMATA_SELF_IN = PERMATA_INCOMING.replace("PT CONTOH SEJAHTERA", OWNER).replace(
    "TESTIN0001", "TESTIN0002"
)

PERMATA_QR = permata_html(
    [("Tanggal", "17/11/2026"), ("Jam", "12:48:59"), ("Kategori", "QR Pay"),
     ("Nama Merchant", "WARUNG CONTOH"), ("Nama Acquirer", "GOPAY"),
     ("Total Nominal", "25,000"), ("No. Referensi Transaksi", "TESTQR0001"),
     ("Status Transaksi", "Sukses")],
    [("Date", "17/11/2026"), ("Time", "12:48:59"), ("Category", "QR Pay"),
     ("Merchant Name", "WARUNG CONTOH"), ("Acquiring Name", "GOPAY"),
     ("Total Amount", "25,000"), ("Transaction Reference Number", "TESTQR0001"),
     ("Transaction Status", "Success")],
)  # fmt: skip

PERMATA_MOBILE_CASH = permata_html(
    [("Tanggal", "07 Dec 2026"), ("Jam", "11:57:12"), ("Kategori", "Mobile Cash"),
     ("Nominal", "IDR 100,000.00"), ("Nomor Referensi Transaksi", "TESTMC0001"),
     ("Status Transaksi", "Berhasil")],
    [("Date", "07 Dec 2026"), ("Time", "11:57:12"), ("Category", "Mobile Cash"),
     ("Amount", "IDR 100,000.00"), ("Transaction Reference Number", "TESTMC0001"),
     ("Status", "Success")],
)  # fmt: skip

PERMATA_DEBIT_CARD = permata_html(
    [("Tanggal", "08 Nov 2026"), ("Jam", "13:24:24"), ("Kategori", "Transaksi Kartu Debit"),
     ("Nominal", "IDR 250,000.00"), ("Nomor Referensi Transaksi", "TESTDC0001"),
     ("Status Transaksi", "Berhasil")],
    [("Date", "08 Nov 2026"), ("Time", "13:24:24"), ("Category", "Debit Card Transaction"),
     ("Amount", "IDR 250,000.00"), ("Transaction Reference Number", "TESTDC0001"),
     ("Status", "Success")],
)  # fmt: skip

PERMATA_BIFAST = permata_html(
    [("Tanggal", "24 Sep 2026"), ("Jam", "17:44:22"), ("Kategori", "Transfer BI-FAST"),
     ("Bank Tujuan", "BCA"), ("Nama Penerima", OWNER), ("Nominal", "IDR 50,000"),
     ("Biaya Transaksi", "IDR 0"), ("Nomor referensi transaksi", "TESTBF0001"),
     ("Status Transaksi", "Berhasil")],
    [("<i>Date</i>", "<i>24 Sep 2026</i>"), ("Time", "17:44:22"),
     ("Category", "BI-FAST Transfer"), ("Destination Bank", "BCA"),
     ("Beneficiary Name", OWNER), ("Amount", "IDR 50,000"), ("Transaction Fee", "IDR 0"),
     ("Transaction Reference Number", "TESTBF0001"), ("Status", "Completed")],
)  # fmt: skip

PERMATA_TOPUP = permata_html(
    [("Tanggal", "25 Mei 2026"), ("Jam", "18:38:01"), ("Kategori", "Isi Ulang Gojek"),
     ("Kategori Isi Ulang", "Go-Pay Customer"), ("Nominal Isi Ulang", "IDR 50,000"),
     ("Biaya Transaksi", "IDR 0"), ("Nomor Referensi Transaksi", "TESTTU0001"),
     ("Status Transaksi", "Berhasil")],
    [("Date", "25 May 2026"), ("Time", "18:38:01"), ("Category", "Gojek Top Up"),
     ("Category Top Up", "Go-Pay Customer"), ("Top Up Amount", "IDR 50,000"),
     ("Transaction Fee", "IDR 0"), ("Transaction Reference Number", "TESTTU0001"),
     ("Status", "Success")],
)  # fmt: skip

# Every synthetic email with its subject, used by the parser and pipeline tests.
ALL = [
    msg("m01", BCA, "Internet Transaction Journal", BCA_QRIS),
    msg("m02", BCA, "Internet Transaction Journal", BCA_QRIS_FAILED),
    msg("m03", BCA, "Internet Transaction Journal", BCA_TRANSFER),
    msg("m04", BCA, "Internet Transaction Journal", BCA_VA_TOPUP),
    msg("m05", BCA, "Internet Transaction Journal", BCA_EWALLET),
    msg("m06", BCA, "Cash Withdrawal Successful", BCA_CASH),
    msg("m07", PERMATA, "Permata Bank: Incoming Transfer", PERMATA_INCOMING),
    msg("m08", PERMATA, "Permata Bank: Incoming Transfer", PERMATA_SELF_IN),
    msg("m09", PERMATA, "Permata ME : QR Pay", PERMATA_QR),
    msg("m10", PERMATA, "Permata Bank: Mobile Cash", PERMATA_MOBILE_CASH),
    msg("m11", PERMATA, "Permata ME : Mobile Cash Reservation", PERMATA_MOBILE_CASH),
    msg("m12", PERMATA, "Permata Bank: Debit Card Transaction", PERMATA_DEBIT_CARD),
    msg("m13", PERMATA, "Transfer - Other Bank BI-FAST", PERMATA_BIFAST),
    msg("m14", PERMATA, "Permata ME : Top Up - GoPay", PERMATA_TOPUP),
    msg("m15", BCA, "New Device Accessing myBCA", "<p>security notice</p>"),
    msg("m16", PERMATA, "Permata ME : Bill Payment", PERMATA_DEBIT_CARD),
]
