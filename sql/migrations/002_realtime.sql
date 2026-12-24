-- 002_realtime.sql
-- State for the near-real-time path (Gmail push notifications).
--
-- Gmail numbers every change in a mailbox with an increasing historyId.
-- A push notification only says "the mailbox changed, it is now at
-- historyId N". To find out WHAT changed, we ask Gmail for the history
-- since the last historyId we fully processed, which lives here.
--
-- This is a second kind of watermark: ops.ingestion_state tracks time
-- (for the search-based batch path), this tracks Gmail's change counter
-- (for the push path). Both only ever move forward.

create table if not exists ops.gmail_sync_state (
    source            text primary key,          -- 'gmail'
    history_id        bigint not null,           -- last Gmail historyId fully processed
    watch_expiration  timestamptz,               -- when the Gmail watch stops unless renewed
    watch_label_ids   text,                      -- labels the watch filters on; null = all mail
    updated_at        timestamptz not null default now()
);

comment on column ops.ingestion_runs.command is 'ingest | reparse | push';
