"""Shared parsing helpers: key/value extraction, amounts and dates.

Bank notification emails are, underneath the styling, a list of
"Label : Value" rows. So instead of writing one fragile regex per email,
we turn every email into a dict of normalised keys first, and each bank
parser just picks the keys it needs. A new bank or email type is then
mostly a matter of mapping keys.
"""

from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

JAKARTA = ZoneInfo("Asia/Jakarta")

# Both languages, because Permata sends bilingual emails and older emails
# use Indonesian month names ("25 Mei 2026").
_MONTHS = {
    "jan": 1, "januari": 1, "january": 1,
    "feb": 2, "februari": 2, "february": 2,
    "mar": 3, "maret": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5, "mei": 5,
    "jun": 6, "juni": 6, "june": 6,
    "jul": 7, "juli": 7, "july": 7,
    "aug": 8, "agu": 8, "ags": 8, "agustus": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "okt": 10, "oktober": 10, "october": 10,
    "nov": 11, "nop": 11, "november": 11, "nopember": 11,
    "dec": 12, "des": 12, "desember": 12, "december": 12,
}  # fmt: skip


class ParseError(ValueError):
    """The email is a transaction email, but we could not read it."""


class SkipMessage(Exception):  # noqa: N818  (it's a control-flow signal, not an error)
    """The email is known and intentionally not a transaction (e.g. a reservation)."""


class UnsupportedMessage(Exception):  # noqa: N818
    """The email comes from a bank we read, but it is a type we have no parser for yet."""


def normalize_key(key: str) -> str:
    key = key.replace("*", " ").replace("\xa0", " ")
    key = re.sub(r"\s+", " ", key).strip().strip(":").strip()
    return key.lower()


def _clean_value(value: str) -> str:
    value = value.replace("*", " ").replace("\xa0", " ")
    value = re.sub(r"\s+", " ", value).strip()
    return value.lstrip(":").strip()


def extract_key_values(html: str | None, text: str | None = None) -> dict[str, str]:
    """Return {normalised label: value} for every two-column row in the email.

    HTML is preferred. Bank emails nest tables for layout, so a row that
    *contains* a table is a layout wrapper and is ignored; only "leaf" rows
    are data. Cells that are just ":" (BCA puts the colon in its own cell)
    and empty cells are dropped, which makes BCA's 3-cell rows and Permata's
    2-cell rows look the same.

    Later rows overwrite earlier ones. Permata repeats the table in English
    after the Indonesian one, so English values win, which keeps parsing in
    one language where possible.
    """
    pairs: dict[str, str] = {}
    if html:
        soup = BeautifulSoup(html, "html.parser")
        for tr in soup.find_all("tr"):
            if tr.find("table"):
                continue
            cells = [
                c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"], recursive=False)
            ]
            cells = [c for c in cells if c and c.strip() != ":"]
            if len(cells) != 2:
                continue
            key, value = normalize_key(cells[0]), _clean_value(cells[1])
            if key:
                pairs[key] = value
    if not pairs and text:
        pairs = _extract_from_text(text)
    return pairs


# A label is letters/spaces/punctuation but no digits, so "Jam : 11:57:12"
# splits at the first colon after the label, not inside the time.
_TEXT_ROW = re.compile(r"^\s*([A-Za-z][A-Za-z ./()&-]{0,60}?)\s*:\s*(.+?)\s*$")


def _extract_from_text(text: str) -> dict[str, str]:
    pairs: dict[str, str] = {}
    for line in text.splitlines():
        line = line.replace("|", " ").replace("*", " ")
        m = _TEXT_ROW.match(line)
        if m:
            key, value = normalize_key(m.group(1)), _clean_value(m.group(2))
            if key and value:
                pairs[key] = value
    return pairs


def first(fields: dict[str, str], *keys: str) -> str | None:
    """Value of the first key present and non-empty (handles label variants)."""
    for k in keys:
        v = fields.get(k)
        if v and v != "-":
            return v
    return None


def parse_amount(value: str | None) -> Decimal:
    """Parse 'IDR 8,000.00', 'IDR 15,000', '25,000', '0.00', '8.000' -> Decimal.

    Indonesian banks mix conventions. Rule: if both ',' and '.' appear, the
    last one is the decimal point. If only one kind appears, it is a
    thousands separator when every group after the first has exactly three
    digits ('25,000', '1.250.000'), otherwise it is a decimal point ('0.00').
    """
    if value is None:
        raise ParseError("amount is missing")
    s = re.sub(r"[^0-9.,-]", "", value)
    if not s or s in {"-", ".", ","}:
        if value.strip() in {"-", ""}:
            return Decimal("0")
        raise ParseError(f"cannot read amount: {value!r}")
    if "," in s and "." in s:
        dec = "," if s.rfind(",") > s.rfind(".") else "."
        thou = "." if dec == "," else ","
        s = s.replace(thou, "").replace(dec, ".")
    elif "," in s or "." in s:
        sep = "," if "," in s else "."
        groups = s.split(sep)
        if len(groups) > 1 and all(len(g) == 3 for g in groups[1:]):
            s = "".join(groups)
        else:
            s = s.replace(sep, ".") if s.count(sep) == 1 else s.replace(sep, "")
    try:
        amount = Decimal(s)
    except InvalidOperation as exc:
        raise ParseError(f"cannot read amount: {value!r}") from exc
    return abs(amount).quantize(Decimal("0.01"))


def parse_datetime(date_value: str | None, time_value: str | None = None) -> datetime:
    """Parse bank date formats into an Asia/Jakarta aware datetime.

    Supported: '15 Dec 2026 10:15:08', '13 Dec 2026' + '11:55:46',
    '17/11/2026' + '12:48:59', '25 Mei 2026'.
    Bank emails print local (WIB) time, so we attach Asia/Jakarta here and
    let Postgres store it as an absolute instant (timestamptz).
    """
    if not date_value:
        raise ParseError("date is missing")
    s = re.sub(r"\s+", " ", date_value.strip())
    time_match = re.search(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", s)
    if time_match:
        s = s[: time_match.start()].strip()
    elif time_value:
        time_match = re.search(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", time_value)
    hh, mm, ss = (0, 0, 0)
    if time_match:
        hh, mm, ss = (int(time_match.group(1)), int(time_match.group(2)),
                      int(time_match.group(3) or 0))  # fmt: skip

    m = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})[/-](\d{4})", s)
    if m:
        day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        m = re.fullmatch(r"(\d{1,2}) ([A-Za-z]+)\.? (\d{4})", s)
        if not m or m.group(2).lower() not in _MONTHS:
            raise ParseError(f"cannot read date: {date_value!r}")
        day, month, year = int(m.group(1)), _MONTHS[m.group(2).lower()], int(m.group(3))
    try:
        return datetime(year, month, day, hh, mm, ss, tzinfo=JAKARTA)
    except ValueError as exc:
        raise ParseError(f"invalid date: {date_value!r}") from exc


_SUCCESS = {"successful", "success", "berhasil", "sukses", "completed", "complete"}
_FAILED = {"failed", "gagal", "unsuccessful", "rejected", "ditolak"}


def parse_status(value: str | None) -> str:
    """Map a bank's status wording to 'success' | 'failed'.

    A notification without a status line is a completed transaction, so
    the default is 'success'. Unknown wording is an error on purpose: we
    would rather fail loudly than count a failed payment as spending.
    """
    if value is None:
        return "success"
    v = value.strip().lower()
    if v in _SUCCESS:
        return "success"
    if v in _FAILED:
        return "failed"
    raise ParseError(f"unknown status: {value!r}")
