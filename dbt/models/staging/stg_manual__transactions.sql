-- Entries you add yourself for accounts that don't send emails
-- (e-wallets, cash, a digital bank).

select
    'manual:' || manual_id                     as transaction_id,
    'manual'                                   as source_system,
    lower(trim(account))                       as account,
    'manual'                                   as txn_type,
    null::timestamptz                          as txn_ts,
    txn_date,
    direction,
    amount,
    0::numeric(18, 2)                          as fee,
    nullif(trim(counterparty), '')             as counterparty,
    nullif(trim(note), '')                     as counterparty_detail,
    nullif(trim(category), '')                 as manual_category
from {{ source('raw', 'manual_transactions') }}
