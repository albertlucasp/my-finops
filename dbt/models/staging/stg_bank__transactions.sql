-- One clean row per successful bank transaction from email.
-- Staging only renames, casts and filters. No business rules here.

with source as (

    select * from {{ source('raw', 'bank_transactions') }}

),

renamed as (

    select
        'gmail:' || message_id                                   as transaction_id,
        message_id,
        'gmail'                                                  as source_system,
        source_bank                                              as account,
        txn_type,
        txn_ts,
        (txn_ts at time zone '{{ var("timezone") }}')::date      as txn_date,
        direction,
        amount,
        coalesce(fee, 0)                                         as fee,
        counterparty,
        counterparty_detail,
        reference_no,
        loaded_at
    from source
    -- A failed transfer still sends an email, but no money moved.
    where status = 'success'

),

deduplicated as (

    -- Defensive: if a bank ever sends the same transaction twice (two emails,
    -- two message ids, same reference number), keep the first one we loaded.
    select *
    from (
        select
            *,
            row_number() over (
                partition by account, coalesce(reference_no, message_id)
                order by loaded_at, message_id
            ) as rn
        from renamed
    ) ranked
    where rn = 1

)

select
    transaction_id, message_id, source_system, account, txn_type, txn_ts, txn_date,
    direction, amount, fee, counterparty, counterparty_detail, reference_no
from deduplicated
