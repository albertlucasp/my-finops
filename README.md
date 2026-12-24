# my-finops

> **Branch `v2-realtime`: version 2 in development.** `main` stays as v1,
> the daily batch pipeline. v2 keeps every v1 piece working and adds
> near-real-time ingestion, a dashboard and the operations around them. See
> [CHANGELOG.md](CHANGELOG.md).

A personal spending and income tracker built the way a data team would build
a production pipeline: incremental ingestion, a layered warehouse, data tests,
CI, and a scheduler.

It reads the transaction notification emails that BCA and Permata send to
Gmail, stores them in Postgres (Supabase), and uses dbt to turn them into
clean monthly reports: income vs spending, and spending by category. A small
dashboard shows them. E-wallets, cash and banks that don't send emails are
added by hand.

Two ways in:

- **Near real time:** Gmail push notifications reach a small Cloud Run service
  through Pub/Sub, and a new transaction is stored within seconds
  ([docs/REALTIME.md](docs/REALTIME.md)).
- **Daily batch:** a GitHub Actions job searches Gmail once a day. It works on
  its own, and with push set up it's the safety net that catches anything a
  notification missed.

> **This repository is public.** It contains code only. Real transactions,
> names, account numbers and secrets live in Supabase and in GitHub secrets,
> never in git. Test emails are synthetic (the "owner" in them, ANDI PRATAMA,
> is made up).

Setup: **[docs/SETUP.md](docs/SETUP.md)** (batch), then
**[docs/REALTIME.md](docs/REALTIME.md)** (push). To try everything on your
laptop first with no accounts or secrets, see
[Try it with no secrets](#try-it-with-no-secrets).

---

## Architecture

```mermaid
flowchart LR
    subgraph Sources
        G[Gmail<br/>BCA + Permata<br/>notification emails]
        M[Manual entries<br/>e-wallet, cash,<br/>digital bank]
    end

    subgraph GCP["Google Cloud (near real time)"]
        PS[Pub/Sub topic]
        CR["Cloud Run<br/>finops-push"]
    end

    subgraph GHA["GitHub Actions (daily 06:00 WIB)"]
        W["finops watch<br/>renew push"]
        I["finops ingest<br/>(safety net)"]
        D["dbt build<br/>+ source freshness"]
    end

    subgraph SB["Supabase Postgres"]
        subgraph raw
            RM[gmail_messages<br/>raw email bodies]
            RB[bank_transactions<br/>parsed fields]
            RMan[manual_transactions]
        end
        subgraph ops
            WS[ingestion_state<br/>watermark]
            RL[ingestion_runs<br/>run log]
        end
        STG[staging views]
        INT[intermediate views<br/>union, fees, categories]
        MART[marts views<br/>fct_transactions<br/>monthly cashflow<br/>spend by category]
    end

    DASH[Streamlit dashboard<br/>on your laptop]

    G -- "push: historyId" --> PS --> CR
    CR -- "history since last id,<br/>upsert on message_id" --> RM & RB
    W -. "users.watch" .-> G
    G -- "Gmail API, read-only<br/>since watermark - 2 days" --> I
    I -- "upsert on message_id" --> RM & RB
    I <--> WS
    I --> RL
    M -- "Table Editor or<br/>finops load-manual" --> RMan
    RB & RMan --> D
    D --> STG --> INT --> MART
    MART --> DASH
```

The Python job does **extract and load** (E and L). dbt does **transform**
(T) inside the warehouse. This split is called ELT, and it is how most modern
data teams work.

### What runs where

| Step | Tool | What it does |
|---|---|---|
| Extract | `src/finops/gmail_client.py` | Lists and downloads emails from the two bank senders, read-only; reads Gmail history for push |
| Receive push | `src/finops/realtime/app.py` | FastAPI endpoint Pub/Sub calls for each Gmail notification |
| Parse | `src/finops/parsers/` | Turns one email into one structured transaction (or says why not) |
| Load | `src/finops/db.py`, `pipeline.py` | Upserts into `raw.*`, moves the watermarks, logs the run (batch and push share this code) |
| Transform | `dbt/models/` | staging, intermediate, marts |
| Test | `tests/`, `dbt/` | Parser unit tests, Postgres integration test, dbt data tests |
| Serve | `src/finops/dashboard/` | Read-only Streamlit dashboard on the marts |
| Schedule | `.github/workflows/daily.yml` | Renews the push watch, runs the safety-net ingest + dbt every morning |
| Heal | `.github/workflows/reconcile.yml` | Hourly search-based ingest: catches anything push missed, keeps Supabase awake |
| Back up | `.github/workflows/backup.yml` | Nightly dump of `raw` + `ops`, restore-tested, to a private bucket (30 days) |
| CI | `.github/workflows/ci.yml` | Lint, tests, demo data, a full dbt build, a dashboard render and a Terraform validate on every push |
| Infrastructure | `infra/` | Terraform for every Google Cloud resource |
| Alert | `finops health` | Last step of the daily job: red job + GitHub email when something needs you |

### Repository layout

```
src/finops/          Python package (installed as the `finops` command)
  parsers/           one module per bank, plus shared helpers in base.py
  realtime/          the Pub/Sub push receiver (FastAPI), deployed to Cloud Run
  dashboard/         Streamlit page + the SQL it runs (queries.py)
sql/migrations/      DDL for the raw and ops schemas, applied by `finops migrate`
dbt/                 dbt project: models, seeds (categories, rules), tests, macros
tests/               pytest: synthetic email fixtures, fakes, unit + integration tests
scripts/             get_refresh_token.py (one-time Gmail OAuth), load_demo_data.py
Dockerfile           the push receiver's container
infra/               Terraform: Pub/Sub, Cloud Run, IAM, secrets, budget
data/                manual_transactions.example.csv (your real CSVs are git-ignored)
docs/SETUP.md        step-by-step setup (batch)
docs/REALTIME.md     push setup, its design decisions, and the watch-scope choice
docs/RUNBOOK.md      what to do when an alert fires; deploys and secret rotation
docs/adr/            one short page per architecture decision
```

---

## Data model

**raw** (written by Python, never edited by dbt)

- `raw.gmail_messages`: one row per email, including the original HTML and
  text body, plus `parse_status` (`parsed`, `skipped`, `unsupported`,
  `failed`) and `parser_version`.
- `raw.bank_transactions`: one row per email that parsed into a transaction.
  Its primary key is the same Gmail `message_id`.
- `raw.manual_transactions`: your own entries.

**ops** (pipeline bookkeeping)

- `ops.ingestion_state`: the watermark (newest email time successfully loaded).
- `ops.gmail_sync_state`: the push path's watermark (last Gmail `historyId`
  processed) and when the Gmail watch expires.
- `ops.ingestion_runs`: one row per run (`ingest`, `push`, `reparse`) with counts and any error. This is
  your audit log: "what did yesterday's run actually do?"
- `ops.schema_migrations`: which SQL migration files have been applied.

**dbt layers**

| Layer | Schema | Materialized | Purpose |
|---|---|---|---|
| staging | `staging` | view | Rename, cast, filter failed transactions. No business rules |
| intermediate | `intermediate` | view | Union bank + manual, split fees, assign categories |
| marts | `marts` | view | What you query: `fct_transactions`, `mart_monthly_cashflow`, `mart_monthly_spend_by_category`, `mart_possible_own_transfers` |
| seeds | `reference` | table | `categories` and `category_rules`, edited as CSV in git |

Example queries:

```sql
-- How did each month go?
select * from marts.mart_monthly_cashflow order by txn_month desc;

-- Where did the money go this month?
select category, amount, share_of_month
from marts.mart_monthly_spend_by_category
where txn_month = date_trunc('month', current_date)
order by amount desc;

-- What still needs a category rule?
select counterparty, count(*), sum(amount)
from marts.fct_transactions
where category = 'Uncategorized'
group by 1 order by 3 desc;
```

---

## Design decisions (and why)

Each choice below says what was done, why, and what it costs. This is the
part worth understanding before rebuilding the project yourself.

### 1. Emails as the source

Indonesian banks don't offer a personal transactions API, but they do email
a notification for almost every transaction. Email is a semi-structured
source: reliable to receive, annoying to parse. Most of the engineering here
is about making parsing safe to get wrong (see 4 and 5).

**Cost:** coverage depends on what each bank emails. BCA doesn't email
incoming transfers, and a debit card email from Permata doesn't name the
merchant.

### 2. Incremental loads with a watermark and an overlap

Re-reading the whole mailbox every day would be slow and wasteful. Instead
`ops.ingestion_state` stores a **watermark**: the time of the newest email
loaded so far. Each run asks Gmail only for emails after
`watermark - 2 days` (`FINOPS_LOOKBACK_DAYS`).

Why the 2-day overlap? Gmail's `after:` filter works at day level, emails can
arrive late, and clocks differ. Re-reading a small window costs almost
nothing and means nothing falls into a gap between two runs.

The watermark only moves forward **after** every message in the run has been
stored, and `GREATEST()` in the SQL stops it from ever moving backwards. If
a run crashes halfway, the next run simply starts from the old watermark.

### 3. Idempotent loads keyed on the Gmail message ID

The overlap means the same email is seen more than once, so loading has to be
**idempotent**: running it twice gives the same result as running it once.
Every write is an `INSERT ... ON CONFLICT (message_id) DO UPDATE`, and Gmail
message IDs never change. Emails already stored aren't even downloaded again
(`known_message_ids`), unless you pass `--reprocess-known`.

Watermark + overlap + idempotent upsert is the standard recipe for
"effectively exactly-once" loading from a source that can't guarantee it.
The integration test proves it: it loads the same emails twice and checks
the tables are identical.

### 4. Keep the raw email, not just the parsed result

Every email body is stored in `raw.gmail_messages`. When a bank changes its
email layout, or a parser has a bug, you fix the parser and run
`finops reparse`. That re-parses from the database without calling Gmail,
so even emails that Gmail has since deleted can be recovered.

**Cost:** storage and privacy. Email bodies contain names and amounts, which
is why they live only in your private Supabase database. The tables sit in
the `raw` schema, not `public`, so by default Supabase's auto-generated web
API doesn't expose them.

### 5. Parse failures never stop the pipeline

Each email ends up in exactly one state:

| Status | Meaning | Example |
|---|---|---|
| `parsed` | A transaction was extracted | QRIS payment |
| `skipped` | A bank email that is deliberately not a transaction | New device login, cash reservation (duplicate of the withdrawal) |
| `unsupported` | No parser knows this kind of email yet | A new transaction type |
| `failed` | A parser should handle it but couldn't | Layout changed, amount unreadable |

One bad email is recorded and the run carries on, so one strange email can't
block a month of good data. But failures must be noticed, so `finops ingest`
exits with code 2 when anything failed, and the daily workflow runs dbt
anyway and then turns red at the end.

### 6. Ingest per message, not per thread

Gmail groups emails with the same subject into one thread. BCA sends every
transaction with the subject "Internet Transaction Journal", so one thread can
hold dozens of transactions. The pipeline lists and stores individual
messages, so each transaction is its own row.

### 7. One parser per bank, behind a common interface

`parsers/base.py` holds the shared, bank-agnostic pieces: reading
label/value rows out of HTML tables, parsing `IDR 1,234,567.00` and
`25.000`, English and Indonesian month names, and Jakarta timestamps. Each
bank module only maps that bank's labels to the common `ParsedTransaction`.
Adding a bank means adding one module and its tests, without touching the
pipeline. `PARSER_VERSION` is stored on every row, so you can tell which code
produced which data.

### 8. Layered transformations in dbt

Raw data is never edited. Each layer has one job, so when a number looks wrong
you can find the layer that broke it:

- **staging** answers "what did the source say?" (renamed and typed)
- **intermediate** answers "what does it mean?" (categories, fees, flow kind)
- **marts** answer "what do I want to know?" (monthly reports)

Every layer is a view, so a transaction that arrives by push is in every
report the moment it's stored, with no dbt run in between. At personal scale
that costs milliseconds. (Marts used to be tables; the trade-off is in
docs/REALTIME.md, decision 8.)

### 9. Transfers are neither income nor spending

Moving 500,000 from BCA to Permata, topping up GoPay, or withdrawing cash
doesn't change how much money you have. If those counted, your "spending"
would be inflated and your "income" would include your own money. Every row
gets a `flow_kind`:

- `income`: salary, side income, refunds
- `expense`: money that left you for good
- `transfer`: own-account transfers, e-wallet top-ups, cash withdrawals

The monthly cashflow mart excludes transfers. Cash and e-wallet spending is
then counted when you log it manually, so nothing is counted twice.

**Fees are split into their own rows.** "Top up 100,000 + 1,000 admin fee" is
a 100,000 transfer and a 1,000 expense. Without the split, fees would vanish
inside excluded transfers.

### 10. Categories as data (seeds), not code

`dbt/seeds/categories.csv` lists the categories and their flow kind.
`dbt/seeds/category_rules.csv` holds `ILIKE` patterns with a priority.
Changing how something is categorised is a CSV edit and a commit, reviewed
like code, with no SQL to touch. The decision order in
`int_transactions__classified` is:

1. a category you set yourself (manual entries)
2. structure: cash withdrawal, e-wallet top-up, or a transfer to/from your own name
3. the best matching rule
4. a safe default (`Other income`, `People & transfers`, `Uncategorized`)

`category_source` records which step decided, so you can audit it.

**Because this repo is public, the rules contain only generic public merchant
names** (Indomaret, Pertamina, Tokopedia...). Your own regular merchants can
go in a manual category, or in rules if you're comfortable with them being
public. Grab and Gojek are left out on purpose: the same name covers rides
and food, so a rule would be wrong half the time.

### 11. Your name comes from a secret

Detecting own-account transfers needs your name as the bank prints it. It is
passed in as `FINOPS_OWNER_NAME` (comma-separate several spellings) and read
by the `is_own_account` macro, so it never appears in the code.

### 12. Tests at three levels

- **Parser unit tests** run on synthetic emails built in the same HTML shape
  as the real ones (nested tables, bilingual Permata layout, Indonesian
  dates). Fast, and no personal data in git.
- **Integration test** runs the real loader against a real Postgres and checks
  idempotency end to end.
- **dbt data tests** run on every build: unique and not-null keys, accepted
  values, every category exists, amounts are positive, income is always a
  credit and expenses a debit, no future dates, and the monthly mart adds up
  to the fact table. **Source freshness** warns if no new bank transaction
  has arrived for 3 days, which usually means the job broke rather than that
  you stopped spending.

CI runs all three on a throwaway Postgres, so a change that breaks the models
fails before it reaches your real data.

### 13. GitHub Actions as the scheduler

The daily safety net needs a scheduler, not a streaming system (the fast
path is event-driven instead, see 17). GitHub Actions
is free, already where the code lives, keeps logs, and has a "Run workflow"
button for manual runs. Airflow or Dagster would be the next step at work,
but they need a server running all the time.

**Costs to know about:**
- GitHub automatically disables scheduled workflows in a public repo after
  60 days without any repository activity. A commit, or re-enabling it in the
  Actions tab, brings it back.
- Scheduled runs can start some minutes late.
- `concurrency` stops two runs from overlapping, because both would read the
  same watermark.

### 14. Supabase via the session pooler

GitHub's runners connect over IPv4. Supabase's direct database host is
IPv6-only on the free plan, so the pipeline uses the **session pooler**
(port 5432, user `postgres.<project-ref>`), which supports IPv4 and behaves
like a normal Postgres connection.

### 15. Gmail access: read-only, Personal audience

The OAuth scope is `gmail.readonly`: the pipeline can never send, delete or
change mail. The OAuth app uses Google's **Personal** audience, meant for
apps only their creator uses. In "Testing" mode refresh tokens expire after
7 days, which would break the daily job a week after setup.

### 16. The first commit went straight to `main`

The repo was empty, so there was nothing to review a change against. From
here on, work on a branch and open a pull request: CI runs on it, and
`main` only receives changes that pass.

### 17. Near real time: push as a doorbell, batch as the safety net

Gmail can notify Pub/Sub the moment a mailbox changes. The notification only
carries a change counter, so the receiver treats it as a doorbell and asks
Gmail's history API what arrived. Notifications can be late, duplicated or
dropped, which is why the handler is idempotent and why the daily search
still runs. This "fast path plus reconciliation" shape is common in
event-driven systems. The full reasoning (locking, two watermarks, token
checks, cost caps) is in [docs/REALTIME.md](docs/REALTIME.md).

### 18. Transfers that slip past the name check

Own-account transfers are found by your name (decision 9). When that misses
(a manual entry for money arriving in an e-wallet, a different spelling),
`mart_possible_own_transfers` lists same-amount pairs out of one account and
into another within a day. It only flags them, on the dashboard and as a dbt
warning, because "paid a friend and got paid back the same day" looks the
same.

### 19. A dashboard that can't write

The dashboard opens its database session with
`default_transaction_read_only = on`, so Postgres itself rejects any write,
whatever the code does. Its SQL lives in `dashboard/queries.py`, apart from
the page layout, so CI can test the queries without a browser. Streamlit was
chosen because it's Python (no second language), one dependency, and fine for
one user; Metabase or Evidence would suit a team.

---

## Try it with no secrets

Everything except Gmail and Supabase runs on your laptop against a
throwaway Postgres, with synthetic emails and six months of made-up entries:

```bash
docker run -d --name finops-pg -p 5432:5432 -e POSTGRES_PASSWORD=postgres postgres:16
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,dbt,realtime,dashboard]"
export SUPABASE_DB_HOST=localhost SUPABASE_DB_USER=postgres SUPABASE_DB_PASSWORD=postgres \
       SUPABASE_DB_SSLMODE=disable FINOPS_OWNER_NAME="ANDI PRATAMA"
python scripts/load_demo_data.py      # refuses anything but a local database
(cd dbt && dbt build)
streamlit run src/finops/dashboard/app.py
```

To poke the push receiver locally (`PUSH_VERIFY_TOKEN=false` skips the
token check; it's refused on Cloud Run):

```bash
PUSH_VERIFY_TOKEN=false uvicorn finops.realtime.app:app --port 8080
curl localhost:8080/healthz
```

---

## Running locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,dbt]"
cp .env.example .env          # fill in your values

finops migrate                # create raw + ops tables
finops ingest -v              # load new emails
finops load-manual data/my_manual.csv
cd dbt && set -a && source ../.env && set +a && dbt build
```

`finops` reads `.env` automatically; dbt reads plain environment variables,
hence the `set -a` line.

Tests:

```bash
pytest                         # unit tests (integration tests skip)

# Integration tests TRUNCATE the raw tables: use a throwaway local Postgres,
# never your Supabase database.
docker run -d -p 5432:5432 -e POSTGRES_PASSWORD=postgres postgres:16
SUPABASE_DB_HOST=localhost SUPABASE_DB_USER=postgres SUPABASE_DB_PASSWORD=postgres \
SUPABASE_DB_SSLMODE=disable FINOPS_INTEGRATION=1 FINOPS_OWNER_NAME="ANDI PRATAMA" pytest
```

Commands:

| Command | What it does |
|---|---|
| `finops migrate` | Apply new files in `sql/migrations/` |
| `finops ingest [--reprocess-known]` | Incremental load from Gmail |
| `finops reparse [--status failed]` | Re-run parsers on stored emails, no Gmail calls |
| `finops load-manual FILE.csv` | Upsert manual entries |
| `finops watch` | Start or renew the Gmail push watch (daily job does this) |
| `finops labels` | List Gmail label ids, for `GMAIL_WATCH_LABEL_IDS` |
| `finops health` | Exit 1 if a run failed or got stuck, an email failed to parse, or push needs attention |

## Adding manual entries

Columns: `txn_date, account, direction, amount, counterparty, category, note`.
`direction` is `debit` (money out) or `credit` (money in). `amount` is always
positive. `category` is optional but must match a name in
`dbt/seeds/categories.csv`. Either insert rows in the Supabase Table Editor
(`raw.manual_transactions`) or keep a CSV and run `finops load-manual`.
Loading the same CSV twice doesn't duplicate rows. Give a row a `manual_id`
column if you want to edit it later and have the edit replace the old row.

## Adding a new bank or email type

1. Read a few real emails and note the labels (keep real values out of git).
2. Add synthetic fixtures with the same HTML shape to `tests/fixtures/emails.py`.
3. Add or extend a parser in `src/finops/parsers/`, register it in `parsers/__init__.py`, bump `PARSER_VERSION`.
4. Add the sender to `DEFAULT_SENDERS` in `config.py` (or set `FINOPS_SENDERS`).
5. Run `pytest`, push, then `finops reparse --status unsupported` to pick up emails already stored.

## Known limitations

- Only BCA and Permata emails are parsed. Other accounts (including blu by
  BCA) need manual entries until a parser is added.
- BCA doesn't email incoming transfers, so income into BCA (for example a
  salary) won't appear unless entered manually.
- Permata debit card emails have no merchant name, so those land in
  `Uncategorized` until you set a category.
- Parsers were written against the email layouts as of December 2026. A
  layout change shows up as `failed` rows and a red run, never as silently
  wrong numbers.
