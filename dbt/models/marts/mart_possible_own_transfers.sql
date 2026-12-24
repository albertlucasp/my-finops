-- Pairs that look like money moving between two of YOUR accounts but were
-- counted as spending and income: the same amount leaving one account and
-- arriving in another within a day.
--
-- Transfers are normally caught by name (your name as the receiving or
-- sending party, see is_own_account). This catches the ones that slip
-- through: a manual entry for money arriving in an e-wallet, a bank that
-- prints your name differently. If both sides counted, your spending AND
-- your income would be inflated by the same amount.
--
-- It only FLAGS pairs; it never reclassifies them, because "paid a friend
-- 50,000 and got 50,000 back the same day" looks identical. Fix a real one
-- by setting its category to 'Own account transfer' (manual entries) or by
-- adding a spelling of your name to FINOPS_OWNER_NAME.

with candidates as (

    select transaction_id, txn_date, txn_ts, account, direction, amount, flow_kind,
           category, counterparty
    from {{ ref('fct_transactions') }}
    where not is_fee
      -- A category you set yourself is a decision already made: don't second-guess it.
      and category_source <> 'manual'

)

select
    o.transaction_id   as out_transaction_id,
    i.transaction_id   as in_transaction_id,
    o.amount,
    o.txn_date         as out_date,
    i.txn_date         as in_date,
    o.account          as from_account,
    i.account          as to_account,
    o.category         as out_category,
    i.category         as in_category
from candidates o
join candidates i
    on  o.direction = 'debit'
    and i.direction = 'credit'
    and o.amount = i.amount
    and o.account <> i.account
    and abs(i.txn_date - o.txn_date) <= 1
-- At least one side is being counted as spending or income.
where o.flow_kind <> 'transfer' or i.flow_kind <> 'transfer'
