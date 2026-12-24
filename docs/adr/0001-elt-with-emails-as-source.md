# 0001. ELT from bank emails into Postgres, transformed with dbt

**Status:** accepted (Dec 2026, the original build)

## Context
Indonesian banks offer no personal transactions API. BCA and Permata do email
a notification for almost every transaction.

## Decision
Python extracts and loads the emails into `raw` tables in Supabase Postgres;
dbt transforms them into staging, intermediate and marts. Raw email bodies
are kept so parsers can be fixed and re-run (`finops reparse`).

## Consequences
- Coverage depends on what each bank emails (BCA sends no incoming-transfer
  emails); the rest is entered manually.
- Email layout changes show up as `failed` rows and an alert, never as silent
  wrong numbers.
- Details: README, design decisions 1 to 12.
