"""The near-real-time path, offline: a fake Gmail with change history and an
in-memory repository. Each test is one situation the service will meet."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from finops.config import PipelineSettings
from finops.pipeline import SOURCE, renew_watch, run_push_sync
from tests.fakes import FakePushMail, FakeRepo
from tests.fixtures import emails as E

SETTINGS = PipelineSettings(initial_backfill_days=30)
NOW = datetime(2026, 12, 20, tzinfo=UTC)


def bank(i: int, template=E.ALL[0]):
    """A bank email with a unique id, received a little after 1 Dec."""
    return replace(template, message_id=f"b{i}", internal_ts=datetime(2026, 12, 1, tzinfo=UTC)
                   + timedelta(minutes=i))  # fmt: skip


def personal(i: int):
    return replace(E.ALL[0], message_id=f"p{i}", sender="friend@example.com",
                   subject="lunch?", internal_ts=datetime(2026, 12, 1, tzinfo=UTC))  # fmt: skip


def started(mail: FakePushMail) -> FakeRepo:
    """A repo whose watch was set up at the mailbox's current point."""
    repo = FakeRepo()
    renew_watch(mail, repo, "projects/p/topics/gmail", [])
    return repo


def test_new_bank_email_is_stored_from_one_notification():
    mail = FakePushMail()
    repo = started(mail)
    hid = mail.deliver(bank(1))

    stats = run_push_sync(mail, repo, SETTINGS, hid, now=NOW)

    assert stats["parsed"] == 1
    assert "b1" in repo.transactions
    assert repo.get_history_id(SOURCE) == hid
    assert repo.runs[-1]["command"] == "push"
    assert repo.runs[-1]["status"] == "succeeded"


def test_other_mail_is_ignored_without_downloading_the_body():
    mail = FakePushMail()
    repo = started(mail)
    mail.deliver(personal(1))
    hid = mail.deliver(bank(2))

    stats = run_push_sync(mail, repo, SETTINGS, hid, now=NOW)

    assert stats["ignored"] == 1 and stats["parsed"] == 1
    assert "p1" not in mail.fetched  # only its sender was looked up
    assert "p1" not in repo.messages


def test_duplicate_and_late_notifications_do_nothing():
    mail = FakePushMail()
    repo = started(mail)
    first = mail.deliver(bank(1))
    second = mail.deliver(bank(2))
    run_push_sync(mail, repo, SETTINGS, second, now=NOW)
    fetched = len(mail.fetched)

    # Pub/Sub delivers at least once, and not always in order.
    assert run_push_sync(mail, repo, SETTINGS, second, now=NOW)["already_processed"] == 1
    assert run_push_sync(mail, repo, SETTINGS, first, now=NOW)["already_processed"] == 1
    assert len(mail.fetched) == fetched


def test_one_notification_covers_several_emails():
    # Gmail sends at most one notification a second and drops the rest, so a
    # burst can arrive as a single notification. History catches them all.
    mail = FakePushMail()
    repo = started(mail)
    for i in range(5):
        hid = mail.deliver(bank(i))

    assert run_push_sync(mail, repo, SETTINGS, hid, now=NOW)["parsed"] == 5


def test_deleted_before_fetch_is_skipped():
    mail = FakePushMail()
    repo = started(mail)
    mail.deliver(bank(1))
    hid = mail.deliver(bank(2))
    mail.deleted.add("b1")

    stats = run_push_sync(mail, repo, SETTINGS, hid, now=NOW)

    assert stats["gone"] == 1 and stats["parsed"] == 1


def test_expired_history_falls_back_to_search():
    mail = FakePushMail()
    repo = started(mail)
    hid = mail.deliver(bank(1))
    mail.oldest_kept = hid + 1  # everything we know about is too old now

    stats = run_push_sync(mail, repo, SETTINGS, hid, now=NOW)

    assert stats["fallback_search"] == 1
    assert "b1" in repo.transactions
    assert repo.get_history_id(SOURCE) == hid


def test_first_notification_without_watch_state_catches_up_by_search():
    mail = FakePushMail([bank(1)])
    repo = FakeRepo()  # no watch recorded yet

    stats = run_push_sync(mail, repo, SETTINGS, mail.history_id, now=NOW)

    assert stats["fallback_search"] == 1 and "b1" in repo.transactions
    assert repo.get_history_id(SOURCE) == mail.history_id


def test_push_moves_the_time_watermark_too():
    # So the next daily batch run doesn't re-search what push already loaded.
    mail = FakePushMail()
    repo = started(mail)
    hid = mail.deliver(bank(3))

    run_push_sync(mail, repo, SETTINGS, hid, now=NOW)

    assert repo.get_watermark(SOURCE) == bank(3).internal_ts


def test_failure_keeps_history_id_so_the_retry_redoes_the_work():
    mail = FakePushMail()
    repo = started(mail)
    before = repo.get_history_id(SOURCE)
    hid = mail.deliver(bank(1))
    mail.fail_on = "b1"

    with pytest.raises(ConnectionError):
        run_push_sync(mail, repo, SETTINGS, hid, now=NOW)
    assert repo.get_history_id(SOURCE) == before
    assert repo.runs[-1]["status"] == "failed"

    mail.fail_on = None  # Pub/Sub retries the same notification
    assert run_push_sync(mail, repo, SETTINGS, hid, now=NOW)["parsed"] == 1


def test_sync_runs_under_the_lock():
    mail = FakePushMail()
    repo = started(mail)
    seen_depth = []
    original = mail.added_message_ids

    def spy(start):
        seen_depth.append(repo.lock_depth)
        return original(start)

    mail.added_message_ids = spy
    run_push_sync(mail, repo, SETTINGS, mail.deliver(bank(1)), now=NOW)
    assert seen_depth == [1]


def test_renewing_the_watch_never_moves_the_history_id_forward():
    mail = FakePushMail()
    repo = started(mail)
    start = repo.get_history_id(SOURCE)
    mail.deliver(bank(1))  # arrives, but its notification is lost

    renew_watch(mail, repo, "projects/p/topics/gmail", ["Label_7"])

    assert repo.get_history_id(SOURCE) == start  # so the next sync still finds b1
    assert repo.watch_info[SOURCE][1] == ["Label_7"]
