"""The push receiver over HTTP, with the database and Gmail swapped out."""

from __future__ import annotations

import base64
import json
from collections import Counter

import pytest

pytest.importorskip("fastapi")
from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from finops.config import ConfigError, PipelineSettings, PushSettings  # noqa: E402
from finops.realtime import app as service  # noqa: E402


def envelope(payload: dict) -> dict:
    data = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode()
    return {"message": {"data": data, "messageId": "1"}, "subscription": "s"}


@pytest.fixture
def client(monkeypatch):
    calls: list[int] = []
    push = PushSettings(email_address="me@example.com", verify_token=False)
    monkeypatch.setattr(service, "_settings", lambda: (push, PipelineSettings()))
    monkeypatch.setattr(service, "_sync", lambda hid, _s: calls.append(hid) or Counter(parsed=1))
    c = TestClient(service.app)
    c.calls = calls
    return c


def test_valid_notification_triggers_one_sync(client):
    r = client.post("/pubsub/push", json=envelope({"emailAddress": "me@example.com",
                                                   "historyId": "12345"}))  # fmt: skip
    assert r.status_code == 204
    assert client.calls == [12345]


def test_malformed_message_is_acknowledged_not_retried(client):
    for body in ({"message": {"data": "not base64 json"}}, {"nope": 1}, []):
        assert client.post("/pubsub/push", json=body).status_code == 204
    assert client.calls == []


def test_notification_for_another_mailbox_is_dropped(client):
    r = client.post("/pubsub/push", json=envelope({"emailAddress": "x@y.com", "historyId": 1}))
    assert r.status_code == 204
    assert client.calls == []


def test_sync_failure_returns_error_so_pubsub_retries(monkeypatch, client):
    def boom(*_):
        raise ConnectionError("db down")

    monkeypatch.setattr(service, "_sync", boom)
    c = TestClient(service.app, raise_server_exceptions=False)
    r = c.post("/pubsub/push", json=envelope({"emailAddress": "me@example.com", "historyId": 9}))
    assert r.status_code == 500


def test_missing_token_is_rejected():
    push = PushSettings(audience="https://svc", service_account="sa@p.iam.gserviceaccount.com")
    with pytest.raises(HTTPException) as exc:
        service.verify_pubsub_token(None, push)
    assert exc.value.status_code == 401


def test_token_for_another_caller_is_rejected(monkeypatch):
    from google.oauth2 import id_token

    push = PushSettings(audience="https://svc", service_account="sa@p.iam.gserviceaccount.com")
    monkeypatch.setattr(id_token, "verify_oauth2_token", lambda *a: {
        "email": "someone-else@p.iam.gserviceaccount.com", "email_verified": True})  # fmt: skip
    with pytest.raises(HTTPException) as exc:
        service.verify_pubsub_token("Bearer x", push)
    assert exc.value.status_code == 403

    monkeypatch.setattr(id_token, "verify_oauth2_token", lambda *a: {
        "email": push.service_account, "email_verified": True})  # fmt: skip
    service.verify_pubsub_token("Bearer x", push)  # accepted


def test_unauthenticated_mode_is_refused_on_cloud_run(monkeypatch):
    monkeypatch.setenv("PUSH_VERIFY_TOKEN", "false")
    monkeypatch.setenv("K_SERVICE", "finops-push")
    with pytest.raises(ConfigError):
        PushSettings.from_env()


def test_receiver_requires_auth_settings(monkeypatch):
    for name in ("PUSH_VERIFY_TOKEN", "PUSH_AUDIENCE", "PUSH_SERVICE_ACCOUNT", "K_SERVICE"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ConfigError):
        PushSettings.from_env()
