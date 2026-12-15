-- Where the money went, per month and category.

with spend as (

    select
        txn_month,
        category,
        sum(amount) as amount,
        count(*)    as transaction_count
    from {{ ref('fct_transactions') }}
    where flow_kind = 'expense'
    group by txn_month, category

)

select
    txn_month,
    category,
    amount,
    transaction_count,
    round(amount / sum(amount) over (partition by txn_month), 4) as share_of_month
from spend
