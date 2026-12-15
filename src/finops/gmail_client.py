"""Thin wrapper around the Gmail API.

Only two operations are needed: list message ids for a search query, and
fetch one message. Everything Gmail-specific (pagination, base64url
decoding, MIME walking) stays in this file, so the rest of the code works
with plain EmailMessage objects and can be tested with a fake client.
"""

from __future__ import annotations

import base64
from collections.abc import Iterator
from datetime import UTC, datetime
from email.utils import parseaddr
from typing import Any, Protocol

from finops.config import GmailSettings
from finops.models import EmailMessage

# Read-only is enough: the pipeline never sends, labels or deletes mail.
# Least privilege also limits the damage if the refresh token ever leaks.
SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
TOKEN_URI = "https://oauth2.googleapis.com/token"


class MailSource(Protocol):
    """What the pipeline needs from a mail provider (lets tests inject a fake)."""

    def list_message_ids(self, query: str) -> Iterator[str]: ...

    def get_message(self, message_id: str) -> EmailMessage: ...


class GmailClient:
    def __init__(self, settings: GmailSettings, num_retries: int = 3) -> None:
        # Imported lazily so unit tests don't need Google libraries configured.
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build

        creds = Credentials(
            token=None,  # no access token yet; it is minted from the refresh token
            refresh_token=settings.refresh_token,
            token_uri=TOKEN_URI,
            client_id=settings.client_id,
            client_secret=settings.client_secret,
            scopes=SCOPES,
        )
        self._service = build("gmail", "v1", credentials=creds, cache_discovery=False)
        self._num_retries = num_retries  # googleapiclient retries 5xx/429 with backoff

    def list_message_ids(self, query: str) -> Iterator[str]:
        """Yield every message id matching the query, following pagination."""
        page_token: str | None = None
        while True:
            resp = (
                self._service.users()
                .messages()
                .list(userId="me", q=query, maxResults=500, pageToken=page_token)
                .execute(num_retries=self._num_retries)
            )
            for item in resp.get("messages", []):
                yield item["id"]
            page_token = resp.get("nextPageToken")
            if not page_token:
                return

    def get_message(self, message_id: str) -> EmailMessage:
        msg = (
            self._service.users()
            .messages()
            .get(userId="me", id=message_id, format="full")
            .execute(num_retries=self._num_retries)
        )
        return message_from_api(msg)


def message_from_api(msg: dict[str, Any]) -> EmailMessage:
    """Convert a Gmail API `format=full` message resource into an EmailMessage."""
    payload = msg.get("payload", {})
    headers = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}
    html_parts: list[str] = []
    text_parts: list[str] = []
    _collect_bodies(payload, html_parts, text_parts)
    return EmailMessage(
        message_id=msg["id"],
        thread_id=msg.get("threadId", msg["id"]),
        internal_ts=datetime.fromtimestamp(int(msg["internalDate"]) / 1000, tz=UTC),
        sender=parseaddr(headers.get("from", ""))[1].lower(),
        subject=headers.get("subject", "").strip(),
        body_html="\n".join(html_parts) or None,
        body_text="\n".join(text_parts) or None,
    )


def _collect_bodies(part: dict[str, Any], html: list[str], text: list[str]) -> None:
    """Walk the MIME tree depth-first and decode text/html and text/plain bodies."""
    mime = part.get("mimeType", "")
    data = part.get("body", {}).get("data")
    if data and mime in ("text/html", "text/plain"):
        decoded = _decode(data, _charset(part))
        (html if mime == "text/html" else text).append(decoded)
    for child in part.get("parts", []) or []:
        _collect_bodies(child, html, text)


def _charset(part: dict[str, Any]) -> str:
    for h in part.get("headers", []) or []:
        if h["name"].lower() == "content-type" and "charset=" in h["value"].lower():
            return h["value"].lower().split("charset=")[1].split(";")[0].strip('" ')
    return "utf-8"


def _decode(data: str, charset: str) -> str:
    raw = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    try:
        return raw.decode(charset, errors="replace")
    except LookupError:  # unknown charset name in the header
        return raw.decode("utf-8", errors="replace")
