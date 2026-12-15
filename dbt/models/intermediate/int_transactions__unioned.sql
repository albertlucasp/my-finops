-- Bank and manual transactions in one shape, plus fees split out.
--
-- Why split fees? "Paid 50,000 + 1,000 admin fee" is two different facts:
-- 50,000 went to an e-wallet (a transfer) and 1,000 was lost to the bank
-- (an expense). Keeping them on one row would hide the fee inside a transfer
-- that the reports exclude.

with bank as (

    select
        transaction_id, source_system, account, txn_type, txn_ts, txn_date,
        direction, amount, counterparty, counterparty_detail,
        null::text as manual_category,
        false      as is_fee
    from {{ ref('stg_bank__transactions') }}

),

bank_fees as (

    select
        transaction_id || ':fee'      as transaction_id,
        source_system, account,
        'fee'                         as txn_type,
        txn_ts, txn_date,
        'debit'                       as direction,
        fee                           as amount,
        account                       as counterparty,
        'Fee on ' || transaction_id   as counterparty_detail,
        'Bank fees'                   as manual_category,
        true                          as is_fee
    from {{ ref('stg_bank__transactions') }}
    where fee > 0

),

manual as (

    select
        transaction_id, source_system, account, txn_type, txn_ts, txn_date,
        direction, amount, counterparty, counterparty_detail, manual_category,
        false as is_fee
    from {{ ref('stg_manual__transactions') }}

)

select * from bank
union all
select * from bank_fees
union all
select * from manual
