# 0004. Marts are views, not tables

**Status:** accepted (Dec 2026), replaces "marts are tables" from the original build

## Context
With push, a transaction lands in `raw` within seconds. As tables, the marts
would only show it after the next `dbt build`.

## Decision
Materialise every dbt layer as a view.

## Alternatives considered
- **Run dbt after every sync:** puts dbt (and its dependencies) in the
  receiver and adds seconds to every notification.
- **Incremental table for fct_transactions:** the right move at large volume,
  more machinery than thousands of rows need.

## Consequences
- Reports are always current; queries recompute on read, in milliseconds at
  this size.
- `dbt build` still runs daily, for the tests and any model change.
- Revisit if the dashboard ever feels slow: switch `fct_transactions` to
  incremental and run it after each sync.
