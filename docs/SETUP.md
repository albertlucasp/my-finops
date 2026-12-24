# Setup guide

This takes about 45 minutes. You'll create three things and connect them:

1. **Supabase**: the database where your transactions live.
2. **A Google Cloud OAuth client**: lets the pipeline read your Gmail, read-only.
3. **GitHub secrets**: where the passwords and tokens are kept so the daily
   job can use them without them ever being in the code.

You'll end up with 7 values. Collect them in a private note as you go and
delete the note at the end. **Never paste any of them into a file in this
repo, an issue or a commit.**

| Secret name | Where it comes from |
|---|---|
| `SUPABASE_DB_HOST` | Step 1 |
| `SUPABASE_DB_USER` | Step 1 |
| `SUPABASE_DB_PASSWORD` | Step 1 |
| `GMAIL_CLIENT_ID` | Step 3 |
| `GMAIL_CLIENT_SECRET` | Step 3 |
| `GMAIL_REFRESH_TOKEN` | Step 4 |
| `FINOPS_OWNER_NAME` | Step 5 (your name as the bank prints it) |

Menu names in Supabase and Google Cloud move around from time to time. If a
button isn't exactly where this guide says, look for the same words nearby.

---

## Step 1. Create the Supabase database

1. Go to supabase.com, sign in, and click **New project**.
2. Name it `finops`. For **Region**, choose Southeast Asia (Singapore), the
   closest to Jakarta.
3. Click **Generate a password**, copy it into your note as
   `SUPABASE_DB_PASSWORD`, then create the project. Wait a minute or two
   while it starts.
4. Click **Connect** at the top of the project page.
5. Find the **Session pooler** connection (not "Direct connection", not
   "Transaction pooler"). Its parameters look like:
   - host: `aws-0-ap-southeast-1.pooler.supabase.com` → `SUPABASE_DB_HOST`
   - port: `5432`
   - user: `postgres.abcdefghijklmnop` → `SUPABASE_DB_USER`
     (the part after the dot is your project's ID; include it)

**Why the session pooler?** GitHub's machines connect over IPv4. Supabase's
direct connection only speaks IPv6 on the free plan, so it would fail with a
"network unreachable" error. The session pooler accepts IPv4 and behaves
like a normal Postgres connection.

You don't need to create any tables. The pipeline does that on its first run.

## Step 2. Create a Google Cloud project and turn on the Gmail API

1. Go to console.cloud.google.com and sign in with **the Gmail account that
   receives your bank emails**.
2. Use the project picker at the top, click **New project**, name it
   `finops`, and create it. Make sure it's selected afterwards.
3. Go to **APIs & Services → Library**, search for **Gmail API**, open it,
   and click **Enable**.

## Step 3. Create the OAuth client (Personal audience)

OAuth is how Google lets an app read your mail without knowing your
password. You create a "client" that represents this pipeline, then give it
permission once.

1. Open **Google Auth Platform** (search for it in the console's top search
   bar). If it asks you to **Get started**, fill in:
   - App name: `finops`
   - Support email: your own email
   - Contact information: your own email
2. Open **Audience** and choose **Personal**.
   - Personal means only you, the account that made it, can use this app.
     Google doesn't need to review it, and its tokens don't expire after
     7 days.
   - The choice is made once, when the app is set up. An app that already
     exists as **External** can't be switched to Personal afterwards: if
     yours is External, create a new OAuth app (in a new Google Cloud project
     if the console won't offer Personal) and use its client from here on.
   - If you only see **Testing / In production**, choose **In production**
     (you'll get an "unverified app" warning that you can click through for
     your own account). Avoid **Testing**: its refresh tokens stop working
     after 7 days and the pipeline would start failing a week from now.
3. Open **Data access → Add or remove scopes**, find
   `https://www.googleapis.com/auth/gmail.readonly` (it reads "View your
   email messages and settings"), tick it, and save. Read-only means the
   pipeline can never send, delete or change anything in your mailbox.
4. Open **Clients → Create client**.
   - Application type: **Desktop app**
   - Name: `finops-pipeline`
5. Click **Create**. Copy the **Client ID** into your note as
   `GMAIL_CLIENT_ID` and the **Client secret** as `GMAIL_CLIENT_SECRET`.
6. Click **Download JSON** and save the file somewhere outside the repo
   folder, for example `~/Downloads/client_secret_finops.json`.

## Step 4. Get the refresh token (once, on your laptop)

The daily job runs on a machine with no browser, so it can't click "Allow".
You do that once on your laptop. Google then gives you a long-lived
**refresh token**, and the job uses it every day to get a fresh one-hour
access key.

```bash
git clone https://github.com/<your-github-username>/my-finops.git
cd my-finops
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e .
python scripts/get_refresh_token.py ~/Downloads/client_secret_finops.json
```

1. A browser tab opens. Choose the Gmail account with your bank emails.
2. If Google warns that the app isn't verified, that's expected: it's your
   own app. Continue.
3. Allow "View your email messages and settings".
4. Back in the terminal, the script prints `GMAIL_REFRESH_TOKEN=...`. Copy
   the value after the `=` into your note.

Treat the refresh token like a password: with it, anyone could read your
email. After this step you can delete the downloaded JSON file.

## Step 5. Work out FINOPS_OWNER_NAME

This is your name as the banks print it on transfers, used only to recognise
money moving between your own accounts (so it isn't counted as income or
spending). Open a recent transfer email from each bank and look at how your
name is written, for example `BUDI S WIJAYA` in one and
`BUDI SANTOSO WIJAYA` in another. Use capitals, and separate different
spellings with commas:

```
BUDI SANTOSO WIJAYA,BUDI S WIJAYA
```

(That name is an example. Use the spellings your own banks show.)

## Step 6. Add the 7 secrets to GitHub

1. Open the repository on GitHub → **Settings → Secrets and variables →
   Actions**.
2. Click **New repository secret** for each row of the table at the top of
   this guide. The name must match exactly; paste the value with no quotes
   or spaces around it.

Secrets are encrypted, hidden from anyone who views this public repo, and
masked as `***` in the workflow logs.

## Step 7. Run the pipeline for the first time

1. Open the repository's **Actions** tab. If GitHub asks whether to enable
   workflows, enable them.
2. Click **Daily pipeline** in the left list, then **Run workflow → Run
   workflow**.
3. Open the run and watch the steps:
   - **Apply database migrations** creates the `raw` and `ops` tables.
   - **Ingest bank emails** loads the last 120 days of BCA and Permata
     emails (`FINOPS_INITIAL_BACKFILL_DAYS`). The log ends with counts like
     `{'messages_seen': ..., 'parsed': ..., 'skipped': ...}`.
   - **Build models and run data tests** creates the reports.
4. In Supabase, open **Table Editor**, switch the schema dropdown to
   `marts`, and open `mart_monthly_cashflow` and `fct_transactions`.

From now on it runs by itself every day at 06:00 Jakarta time.

If the last step says some emails failed to parse, the rest of the data is
still loaded. Find the problem emails with:

```sql
select internal_ts, subject, parse_note
from raw.gmail_messages
where parse_status = 'failed'
order by internal_ts desc;
```

## Step 8. Add e-wallet, cash and digital-bank spending

Banks only email about their own accounts, so GoPay, OVO, cash and your
digital bank are entered by hand. Two ways:

- **Quick:** Supabase **Table Editor → schema `raw` → `manual_transactions`
  → Insert row**. Fill `txn_date`, `account` (e.g. `gopay`), `direction`
  (`debit` = money out, `credit` = money in), `amount` (positive),
  `counterparty`, and optionally `category` and `note`.
- **Batch:** keep a CSV shaped like `data/manual_transactions.example.csv`
  in the `data/` folder (git ignores it, so it stays private), then run
  `finops load-manual data/your_file.csv` with your `.env` filled in.

`category` must be one of the names in `dbt/seeds/categories.csv`. The next
daily run (or a manual **Run workflow**) puts the entries into the reports.

## Step 9 (optional). Run things from your laptop

```bash
cp .env.example .env     # then fill in the same 7 values, plus the defaults
finops ingest -v
pip install -e ".[dbt]"
cd dbt && set -a && source ../.env && set +a && dbt build
```

`.env` is git-ignored. Double-check with `git status` that it never shows up
as a file to commit.

## Step 10. Open the dashboard

```bash
pip install -e ".[dashboard]"
streamlit run src/finops/dashboard/app.py
```

It opens in your browser, reads the same `.env`, and refreshes every minute.
It runs on your laptop only, because it shows your real money.

## Next: near real time

Once the daily pipeline works, [REALTIME.md](REALTIME.md) adds Gmail push
notifications, so transactions arrive within seconds instead of once a day.

---

## Troubleshooting

| What you see | Likely cause | Fix |
|---|---|---|
| `Configuration error: Missing required environment variable: X` | A secret is missing or misspelled | Check the name in Settings → Secrets |
| `Network is unreachable` or a timeout connecting to Supabase | The direct connection host was used | Use the **Session pooler** host and the `postgres.<id>` user |
| `password authentication failed` | Wrong database password or user without the `.<id>` part | Reset the password in Supabase → Database settings and update the secret |
| `invalid_grant` from Google | The refresh token was revoked or expired (app left in Testing, password change, or access removed) | Check the audience is Personal, rerun Step 4, update `GMAIL_REFRESH_TOKEN` |
| The daily run stopped appearing | GitHub disables schedules in public repos after 60 days with no repo activity | Actions tab → Daily pipeline → **Enable workflow**, or push any commit |
| A transfer between your own accounts shows as income or spending | `FINOPS_OWNER_NAME` doesn't match how the bank writes your name | Add that spelling to the secret, comma-separated |
| Lots of `Uncategorized` | No rule matches those merchants | Add a manual category, or a generic rule in `dbt/seeds/category_rules.csv` |
