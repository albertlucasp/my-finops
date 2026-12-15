-- Gives every transaction a category, and through it a flow_kind:
--   income   money that is really yours to spend (salary, side income)
--   expense  money that left you for good
--   transfer money that only moved (own accounts, e-wallet top-ups, cash)
--
-- Decision order, first match wins:
--   1. a category you typed yourself (manual rows, and fee rows)
--   2. structure: cash withdrawals, e-wallet top-ups, transfers to/from
--      your own name
--   3. the first matching pattern in the category_rules seed
--   4. a safe default: unknown income, money sent to a person, or Uncategorized

with txns as (

    select * from {{ ref('int_transactions__unioned') }}

),

rules as (

    select priority, pattern, applies_to, category
    from {{ ref('category_rules') }}

),

rule_match as (

    -- For each transaction, the single best rule (lowest priority number).
    select distinct on (t.transaction_id)
        t.transaction_id,
        r.category
    from txns t
    join rules r
        on (coalesce(t.counterparty, '') || ' ' || coalesce(t.counterparty_detail, ''))
            ilike r.pattern
       and r.applies_to in (t.direction, 'any')
    order by t.transaction_id, r.priority, r.pattern

),

decided as (

    select
        t.*,
        case
            when t.manual_category is not null              then t.manual_category
            when t.txn_type = 'cash_withdrawal'             then 'Cash withdrawal'
            when t.txn_type in ('ewallet_topup', 'ewallet_transfer')
                                                            then 'E-wallet top-up'
            when t.txn_type in ('transfer_in', 'transfer_out')
                 and {{ is_own_account('t.counterparty') }} then 'Own account transfer'
            when rm.category is not null                    then rm.category
            when t.direction = 'credit'                     then 'Other income'
            when t.txn_type = 'transfer_out'                then 'People & transfers'
            else 'Uncategorized'
        end as category,
        case
            when t.is_fee                      then 'structure'
            when t.manual_category is not null then 'manual'
            when t.txn_type in ('cash_withdrawal', 'ewallet_topup', 'ewallet_transfer')
              or (t.txn_type in ('transfer_in', 'transfer_out')
                  and {{ is_own_account('t.counterparty') }}) then 'structure'
            when rm.category is not null then 'rule'
            else 'default'
        end as category_source
    from txns t
    left join rule_match rm using (transaction_id)

)

select
    d.*,
    c.flow_kind
from decided d
left join {{ ref('categories') }} c using (category)
