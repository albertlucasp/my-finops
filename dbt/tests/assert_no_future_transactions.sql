-- A transaction dated in the future means a date was parsed wrongly
-- (e.g. day and month swapped).
select transaction_id, txn_date
from {{ ref('fct_transactions') }}
where txn_date > (now() at time zone '{{ var("timezone") }}')::date + 1
