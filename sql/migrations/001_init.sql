-- 001_init.sql
-- The tables the Python loader owns. dbt owns everything in the
-- staging / intermediate / marts schemas and never writes here.
--
-- Every statement is idempotent (IF NOT EXISTS), so running the
-- migration twice is harmless.

create schema if not exists raw;
create schema if not exists ops;

-- ---------------------------------------------------------------------
-- raw.gmail_messages: one row per bank email, exactly as received.
-- Keeping the original body means we can re-parse history after fixing
-- a parser bug WITHOUT calling Gmail again ("replayability").
-- ---------------------------------------------------------------------
create table if not exists raw.gmail_messages (
    message_id      text primary key,          -- Gmail's immutable message id = idempotency key
    thread_id       text not null,
    internal_ts     timestamptz not null,      -- when Gmail received it; drives the watermark
    sender          text not null,
    subject         text not null,
    body_html       text,
    body_text       text,
    parse_status    text not null
        check (parse_status in ('parsed', 'skipped', 'unsupported', 'failed')),
    parse_note      text,                      -- skip reason or error message
    parser_version  text,
    first_seen_at   timestamptz not null default now(),
    last_seen_at    timestamptz not null default now()
);

create index if not exists gmail_messages_internal_ts_idx
    on raw.gmail_messages (internal_ts);

-- ---------------------------------------------------------------------
-- raw.bank_transactions: the structured result of parsing one email.
-- Keyed on message_id too, so re-parsing overwrites instead of
-- duplicating. Failed bank transactions are kept (status = 'failed')
-- and filtered out later in dbt: raw keeps the facts, models decide.
-- ---------------------------------------------------------------------
create table if not exists raw.bank_transactions (
    message_id           text primary key
        references raw.gmail_messages (message_id) on delete cascade,
    source_bank          text not null,        -- 'bca' | 'permata'
    txn_type             text not null,        -- qris_payment, transfer_out, ...
    status               text not null check (status in ('success', 'failed')),
    txn_ts               timestamptz not null,
    direction            text not null check (direction in ('debit', 'credit')),
    amount               numeric(18, 2) not null check (amount >= 0),
    fee                  numeric(18, 2) not null default 0 check (fee >= 0),
    counterparty         text,
    counterparty_detail  text,                 -- acquirer, destination bank, wallet ...
    reference_no         text,
    raw_fields           jsonb not null default '{}'::jsonb,
    parser_version       text not null,
    loaded_at            timestamptz not null default now()
);

-- ---------------------------------------------------------------------
-- raw.manual_transactions: money that never produces an email
-- (e-wallet spending, cash, a digital bank). Add rows in the Supabase
-- Table Editor, or import a CSV with `finops load-manual`.
-- ---------------------------------------------------------------------
create table if not exists raw.manual_transactions (
    manual_id     text primary key default gen_random_uuid()::text,
    txn_date      date not null,
    account       text not null,                -- e.g. gopay, ovo, cash, jago
    direction     text not null check (direction in ('debit', 'credit')),
    amount        numeric(18, 2) not null check (amount > 0),
    counterparty  text,
    category      text,                         -- optional; must match dbt/seeds/categories.csv
    note          text,
    created_at    timestamptz not null default now()
);

-- ---------------------------------------------------------------------
-- ops.*: pipeline bookkeeping (state + observability)
-- ---------------------------------------------------------------------
create table if not exists ops.ingestion_state (
    source           text primary key,          -- 'gmail'
    watermark_ts     timestamptz not null,      -- newest internal_ts fully processed
    last_message_id  text,
    updated_at       timestamptz not null default now()
);

create table if not exists ops.ingestion_runs (
    run_id            bigserial primary key,
    command           text not null,            -- ingest | reparse
    started_at        timestamptz not null default now(),
    finished_at       timestamptz,
    status            text not null default 'running'
        check (status in ('running', 'succeeded', 'failed')),
    gmail_query       text,
    messages_seen     integer not null default 0,
    messages_new      integer not null default 0,
    parsed            integer not null default 0,
    skipped           integer not null default 0,
    unsupported       integer not null default 0,
    failed            integer not null default 0,
    error             text
);
