-- Income vs spending per month. Transfers are left out on purpose: moving
-- money from BCA to GoPay is neither earning nor spending.

with monthly as (

    select
        txn_month,
        sum(amount) filter (where flow_kind = 'income')    as income,
        sum(amount) filter (where flow_kind = 'expense')   as expense,
        count(*)    filter (where flow_kind <> 'transfer') as transaction_count
    from {{ ref('fct_transactions') }}
    group by txn_month
    -- A month with only transfers has nothing to report.
    having count(*) filter (where flow_kind <> 'transfer') > 0

)

select
    txn_month,
    coalesce(income, 0)                                    as income,
    coalesce(expense, 0)                                   as expense,
    coalesce(income, 0) - coalesce(expense, 0)             as net,
    -- Share of income you kept. Null when there was no income that month.
    round((coalesce(income, 0) - coalesce(expense, 0)) / nullif(income, 0), 4)
                                                           as savings_rate,
    transaction_count
from monthly
