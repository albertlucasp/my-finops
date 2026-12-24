from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from finops.config import PipelineSettings
from finops.pipeline import SOURCE, build_query, run_ingest, run_reparse
from tests.fakes import FakeMail, FakeRepo
from tests.fixtures import emails as E

NOW = datetime(2026, 12, 15, 0, 0, tzinfo=UTC)
SETTINGS = PipelineSettings(lookback_days=2, initial_backfill_days=30)


def dated(messages, start=datetime(2026, 12, 1, tzinfo=UTC)):
    """Give each fixture a distinct, increasing received time."""
    return [replace(m, internal_ts=start + timedelta(hours=i)) for i, m in enumerate(messages)]


def test_build_query_uses_epoch_seconds():
    q = build_query(("a@x.com", "b@y.com"), datetime(2026, 1, 1, tzinfo=UTC))
    assert q == "from:(a@x.com OR b@y.com) after:1767225600"


def test_build_query_finds_archived_and_labelled_mail():
    # Bank emails may be filtered out of the inbox into a label. The query must
    # search all mail (sender + date only), or archived transactions go missing.
    q = build_query(("a@x.com",), datetime(2026, 1, 1, tzinfo=UTC))
    assert "in:" not in q and "label:" not in q


def test_first_run_backfills_and_sets_watermark():
    msgs = dated(E.ALL)
    mail, repo = FakeMail(msgs), FakeRepo()
    stats = run_ingest(mail, repo, SETTINGS, now=NOW)

    assert stats["seen"] == stats["new"] == len(msgs)
    assert stats["parsed"] == 13 and stats["skipped"] == 2 and stats["unsupported"] == 1
    newest = max(msgs, key=lambda m: m.internal_ts)
    assert repo.watermarks[SOURCE] == (newest.internal_ts, newest.message_id)
    assert repo.runs[-1]["status"] == "succeeded"


def test_rerun_is_idempotent_and_skips_known_fetches():
    msgs = dated(E.ALL)
    mail, repo = FakeMail(msgs), FakeRepo()
    run_ingest(mail, repo, SETTINGS, now=NOW)
    before = dict(repo.transactions)
    mail.fetched.clear()

    stats = run_ingest(mail, repo, SETTINGS, now=NOW)

    # The lookback window re-lists recent emails, but none are fetched again
    # and the stored data is unchanged: no duplicates.
    assert stats["seen"] > 0 and stats["new"] == 0
    assert mail.fetched == []
    assert repo.transactions == before


def test_second_run_only_queries_from_watermark_minus_lookback():
    msgs = dated(E.ALL)
    mail, repo = FakeMail(msgs), FakeRepo()
    run_ingest(mail, repo, SETTINGS, now=NOW)
    wm = repo.get_watermark(SOURCE)
    run_ingest(mail, repo, SETTINGS, now=NOW)
    assert f"after:{int((wm - timedelta(days=2)).timestamp())}" in mail.queries[-1]


def test_new_email_is_picked_up_incrementally():
    msgs = dated(E.ALL)
    mail, repo = FakeMail(msgs), FakeRepo()
    run_ingest(mail, repo, SETTINGS, now=NOW)

    late = replace(E.ALL[0], message_id="new1",
                   internal_ts=max(m.internal_ts for m in msgs) + timedelta(hours=5))  # fmt: skip
    mail.messages[late.message_id] = late
    stats = run_ingest(mail, repo, SETTINGS, now=NOW)

    assert stats["new"] == 1 and "new1" in repo.transactions
    assert repo.get_watermark(SOURCE) == late.internal_ts


def test_crash_does_not_advance_watermark_and_rerun_recovers():
    msgs = dated(E.ALL)
    mail, repo = FakeMail(msgs), FakeRepo()
    mail.fail_on = msgs[5].message_id

    with pytest.raises(ConnectionError):
        run_ingest(mail, repo, SETTINGS, now=NOW)
    assert repo.get_watermark(SOURCE) is None  # nothing promised
    assert repo.runs[-1]["status"] == "failed"

    mail.fail_on = None
    run_ingest(mail, repo, SETTINGS, now=NOW)
    assert len(repo.messages) == len(msgs)  # every email exactly once


def test_reparse_fixes_failed_rows_without_gmail():
    repo = FakeRepo()
    broken = E.msg("b1", E.BCA, "Internet Transaction Journal", "<p>nothing</p>")
    repo.save_message(broken, "failed", "no rows", "old", None)
    # Simulate "parser was fixed" by giving the stored email a readable body.
    repo.messages["b1"] = (replace(broken, body_html=E.BCA_QRIS), "failed", "no rows")

    stats = run_reparse(repo, ("failed",))

    assert stats["parsed"] == 1
    assert repo.messages["b1"][1] == "parsed"
    assert "b1" in repo.transactions


def test_cli_reports_missing_config_without_traceback(monkeypatch, capsys):
    from finops import cli

    for name in ("SUPABASE_DB_HOST", "SUPABASE_DB_USER", "SUPABASE_DB_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(cli, "load_dotenv", lambda *a, **k: None, raising=False)
    monkeypatch.setattr("finops.config.load_dotenv", lambda *a, **k: None, raising=False)
    assert cli.main(["migrate"]) == 1
    assert "Configuration error" in capsys.readouterr().err
