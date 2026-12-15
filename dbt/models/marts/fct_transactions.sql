-- The one table to query for "what happened to my money".
-- Grain: one row per money movement (a bank fee is its own row).

select
    transaction_id,
    txn_date,
    date_trunc('month', txn_date)::date            as txn_month,
    txn_ts,
    source_system,
    account,
    txn_type,
    direction,
    amount,
    -- +income, -expense, 0 for transfers: sum(signed_amount) = net cash flow.
    case flow_kind
        when 'income'  then amount
        when 'expense' then -amount
        else 0
    end                                            as signed_amount,
    flow_kind,
    category,
    category_source,
    counterparty,
    counterparty_detail,
    is_fee
from {{ ref('int_transactions__classified') }}
