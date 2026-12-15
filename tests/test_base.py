from datetime import datetime
from decimal import Decimal

import pytest

from finops.parsers.base import (
    JAKARTA,
    ParseError,
    extract_key_values,
    parse_amount,
    parse_datetime,
    parse_status,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("IDR 8,000.00", "8000.00"),
        ("IDR 15,000", "15000.00"),
        ("25,000", "25000.00"),
        ("IDR 1,500,000.00", "1500000.00"),
        ("0.00", "0.00"),
        ("IDR 100000.00", "100000.00"),
        ("Rp 1.250.000", "1250000.00"),  # Indonesian thousands separator
        ("Rp 1.250.000,50", "1250000.50"),  # Indonesian decimal comma
        ("-", "0.00"),
    ],
)
def test_parse_amount(raw, expected):
    assert parse_amount(raw) == Decimal(expected)


def test_parse_amount_rejects_garbage():
    with pytest.raises(ParseError):
        parse_amount("abc")
    with pytest.raises(ParseError):
        parse_amount(None)


@pytest.mark.parametrize(
    ("date", "time", "expected"),
    [
        ("15 Dec 2026 10:15:08", None, datetime(2026, 12, 15, 10, 15, 8)),
        ("13 Dec 2026", "11:55:46", datetime(2026, 12, 13, 11, 55, 46)),
        ("17/11/2026", "12:48:59", datetime(2026, 11, 17, 12, 48, 59)),
        ("25 Mei 2026", "18:38:01", datetime(2026, 5, 25, 18, 38, 1)),  # Indonesian month
        ("03 Okt 2026", None, datetime(2026, 10, 3)),
    ],
)
def test_parse_datetime(date, time, expected):
    assert parse_datetime(date, time) == expected.replace(tzinfo=JAKARTA)


def test_parse_datetime_is_jakarta_time():
    ts = parse_datetime("01 Jan 2026 07:00:00")
    assert ts.utcoffset().total_seconds() == 7 * 3600


def test_parse_datetime_rejects_unknown_month():
    with pytest.raises(ParseError):
        parse_datetime("01 Foo 2026")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("Successful", "success"), ("Berhasil", "success"), ("Sukses", "success"),
     ("Completed", "success"), ("Failed", "failed"), ("Gagal", "failed"), (None, "success")],
)  # fmt: skip
def test_parse_status(raw, expected):
    assert parse_status(raw) == expected


def test_parse_status_unknown_is_an_error():
    # Better to fail loudly than to count a reversed payment as spending.
    with pytest.raises(ParseError):
        parse_status("Pending review")


def test_extract_ignores_layout_rows_and_colon_cells():
    html = """<table><tr><td><table>
        <tr><td>Status</td><td>:</td><td>Successful</td></tr>
        <tr><td></td><td>Hello someone</td></tr>
      </table></td></tr></table>"""
    assert extract_key_values(html) == {"status": "Successful"}


def test_extract_falls_back_to_plain_text():
    text = "Tanggal : 13 Dec 2026\nJam : 11:57:12\n| Nominal | : IDR 1,000 |"
    assert extract_key_values(None, text) == {
        "tanggal": "13 Dec 2026",
        "jam": "11:57:12",
        "nominal": "IDR 1,000",
    }
