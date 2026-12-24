"""Pub/Sub push endpoint for Gmail notifications.

    Gmail --(watch)--> Pub/Sub topic --(push subscription, HTTPS)--> POST /pubsub/push

Run locally:   uvicorn finops.realtime.app:app --port 8080
In the cloud:  the Dockerfile runs the same command on Cloud Run.

How Pub/Sub push works, in short: Pub/Sub POSTs each message to this URL and
treats any 2xx answer as "acknowledged". Anything else (or a timeout) means
"try again later", with backoff. So this handler returns 2xx only once the
email is safely stored, and an error when it isn't: the retry is our
safety net, and the idempotent upserts make retries harmless.

Which errors should NOT be retried? A malformed message will be malformed
forever, so it's acknowledged (204) and logged instead of being retried
until Pub/Sub gives up.
"""

from __future__ import annotations

import base64
import json
import logging
from functools import lru_cache
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request, Response

from finops.config import DbSettings, GmailSettings, PipelineSettings, PushSettings
from finops.db import PostgresRepository, connect
from finops.logs import setup_logging
from finops.pipeline import run_push_sync

setup_logging()
log = logging.getLogger("finops.realtime")

app = FastAPI(title="finops push receiver", docs_url=None, redoc_url=None)


@lru_cache(maxsize=1)
def _settings() -> tuple[PushSettings, PipelineSettings]:
    return PushSettings.from_env(), PipelineSettings.from_env()


def _gmail():
    # Separate function so tests can swap in a fake Gmail.
    from finops.gmail_client import GmailClient

    return GmailClient(GmailSettings.from_env())


def verify_pubsub_token(authorization: str | None, push: PushSettings) -> None:
    """Check the request really comes from OUR Pub/Sub subscription.

    The service URL is public, so anyone could POST to it. Pub/Sub attaches
    a Google-signed OIDC token (a JWT) naming the service account it acts as.
    We check Google's signature, that the token was minted for this URL (the
    audience), and that it was minted for our push service account. Only
    then do we act on the request.
    """
    if not push.verify_token:
        return  # local development only; refused at startup in the cloud
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token

    try:
        claims = id_token.verify_oauth2_token(
            authorization.removeprefix("Bearer "), google_requests.Request(), push.audience
        )
    except ValueError as exc:  # bad signature, expired, wrong audience
        raise HTTPException(status_code=401, detail="invalid token") from exc
    if claims.get("email") != push.service_account or not claims.get("email_verified"):
        raise HTTPException(status_code=403, detail="unexpected caller")


def decode_notification(envelope: dict[str, Any]) -> dict[str, Any] | None:
    """Pub/Sub envelope -> Gmail's {"emailAddress": ..., "historyId": ...}, or None."""
    try:
        data = envelope["message"]["data"]
        payload = json.loads(base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)))
        payload["historyId"] = int(payload["historyId"])
        return payload
    except (KeyError, TypeError, ValueError):
        return None


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/pubsub/push", status_code=204)
async def pubsub_push(request: Request, authorization: str | None = Header(None)) -> Response:
    push, pipeline_settings = _settings()
    verify_pubsub_token(authorization, push)

    try:
        envelope = await request.json()
    except ValueError:
        envelope = None
    note = decode_notification(envelope) if isinstance(envelope, dict) else None
    if note is None:
        log.error("Dropping malformed Pub/Sub message")
        return Response(status_code=204)  # retrying can't fix it
    if push.email_address and note.get("emailAddress", "").lower() != push.email_address:
        log.error("Dropping notification for a mailbox this service doesn't own")
        return Response(status_code=204)

    # Pub/Sub counts deliveries when a dead-letter policy is set. A rising
    # count means the same notification keeps failing: worth a warning
    # before it is parked in the dead-letter topic.
    attempt = int(envelope.get("deliveryAttempt") or 1)
    fields = {"history_id": note["historyId"], "delivery_attempt": attempt,
              "pubsub_message_id": envelope.get("message", {}).get("messageId")}  # fmt: skip
    if attempt > 3:
        log.warning("Notification is being retried", extra={"fields": fields})

    # Plain `def` work inside an async endpoint would block the event loop;
    # FastAPI runs sync code in a worker thread when we hand it over like this.
    from starlette.concurrency import run_in_threadpool

    try:
        stats = await run_in_threadpool(_sync, note["historyId"], pipeline_settings)
    except Exception:
        log.exception("Sync failed; Pub/Sub will retry", extra={"fields": fields})
        raise
    log.info("Sync done", extra={"fields": fields | {"stats": dict(stats)}})
    return Response(status_code=204)


def _sync(history_id: int, pipeline_settings: PipelineSettings):
    # One short-lived connection per notification. At a few notifications an
    # hour that's simpler than a pool, and Supabase's pooler absorbs the cost.
    # Schema changes are NOT applied here: `finops migrate` runs them once, from
    # the daily job or your laptop, so a web request never does DDL.
    with connect(DbSettings.from_env().conninfo()) as conn:
        return run_push_sync(_gmail(), PostgresRepository(conn), pipeline_settings, history_id)
