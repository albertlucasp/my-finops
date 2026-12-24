"""Thin wrapper around the Gmail API.

The batch path needs two operations: list message ids for a search query,
and fetch one message. The near-real-time path adds three: list messages
added since a historyId, read just a message's sender, and (re)start the
push watch. Everything Gmail-specific (pagination, base64url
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


class HistoryExpiredError(RuntimeError):
    """Gmail no longer has history that old (it keeps roughly a week).

    The push path then falls back to the search-based batch ingest, which
    works from a time watermark and doesn't need history at all."""


class MessageGoneError(RuntimeError):
    """The message was deleted between the notification and our fetch."""


class PushMailSource(MailSource, Protocol):
    """What the near-real-time path needs, on top of MailSource."""

    def added_message_ids(self, start_history_id: int) -> tuple[list[str], int]: ...

    def get_sender(self, message_id: str) -> str: ...

    def list_labels(self) -> list[tuple[str, str]]:
        """(id, name) of every label. The watch takes label IDs, not names."""
        resp = (
            self._service.users().labels().list(userId="me").execute(num_retries=self._num_retries)
        )
        return sorted((lb["id"], lb["name"]) for lb in resp.get("labels", []))

    def watch(self, topic: str, label_ids: list[str]) -> tuple[int, datetime]: ...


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

    # -- near-real-time path --------------------------------------------
    def added_message_ids(self, start_history_id: int) -> tuple[list[str], int]:
        """Ids of messages ADDED to the mailbox since `start_history_id`, oldest
        first, plus the mailbox's newest historyId.

        Only messageAdded is asked for: label changes (reading a mail, archiving
        it) also create history, but they never mean a new transaction.
        """
        from googleapiclient.errors import HttpError

        ids: list[str] = []
        latest = start_history_id
        page_token: str | None = None
        while True:
            try:
                resp = (
                    self._service.users()
                    .history()
                    .list(
                        userId="me",
                        startHistoryId=start_history_id,
                        historyTypes=["messageAdded"],
                        maxResults=500,
                        pageToken=page_token,
                    )  # fmt: skip
                    .execute(num_retries=self._num_retries)
                )
            except HttpError as exc:
                if exc.resp.status == 404:
                    raise HistoryExpiredError(str(start_history_id)) from exc
                raise
            ids.extend(added_ids_from_history(resp))
            latest = max(latest, int(resp.get("historyId", latest)))
            page_token = resp.get("nextPageToken")
            if not page_token:
                return list(dict.fromkeys(ids)), latest

    def get_sender(self, message_id: str) -> str:
        """Just the From address, without downloading the body.

        The push watch may cover the whole mailbox, so most messages it reports
        aren't from a bank. Asking for metadata only keeps those bodies out of
        this program entirely: least data, not just least privilege.
        """
        from googleapiclient.errors import HttpError

        try:
            msg = (
                self._service.users()
                .messages()
                .get(userId="me", id=message_id, format="metadata", metadataHeaders=["From"])
                .execute(num_retries=self._num_retries)
            )
        except HttpError as exc:
            if exc.resp.status == 404:
                raise MessageGoneError(message_id) from exc
            raise
        headers = {h["name"].lower(): h["value"] for h in msg.get("payload", {}).get("headers", [])}
        return parseaddr(headers.get("from", ""))[1].lower()

    def list_labels(self) -> list[tuple[str, str]]:
        """(id, name) of every label. The watch takes label IDs, not names."""
        resp = (
            self._service.users().labels().list(userId="me").execute(num_retries=self._num_retries)
        )
        return sorted((lb["id"], lb["name"]) for lb in resp.get("labels", []))

    def watch(self, topic: str, label_ids: list[str]) -> tuple[int, datetime]:
        """Start (or renew) Gmail push notifications to a Pub/Sub topic.

        With no label ids, every new message triggers a notification and the
        service filters by sender. With label ids, only messages that get one
        of those labels do. Gmail stops a watch after 7 days, so this is
        called daily.
        """
        body: dict[str, Any] = {"topicName": topic}
        if label_ids:
            body |= {"labelIds": label_ids, "labelFilterBehavior": "INCLUDE"}
        resp = (
            self._service.users()
            .watch(userId="me", body=body)
            .execute(num_retries=self._num_retries)
        )
        expiration = datetime.fromtimestamp(int(resp["expiration"]) / 1000, tz=UTC)
        return int(resp["historyId"]), expiration


def added_ids_from_history(resp: dict[str, Any]) -> list[str]:
    """Pull message ids out of one page of a history.list response."""
    out: list[str] = []
    for record in resp.get("history", []):
        for added in record.get("messagesAdded", []):
            msg = added.get("message", {})
            # Drafts and sent mail are "added" too; a bank never writes those.
            if "DRAFT" in msg.get("labelIds", []) or "SENT" in msg.get("labelIds", []):
                continue
            out.append(msg["id"])
    return out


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
