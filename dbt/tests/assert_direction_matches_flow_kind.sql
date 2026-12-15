-- Income must be money coming in, expenses money going out.
-- A failure here usually means a category rule has the wrong applies_to.
select transaction_id, direction, flow_kind, category
from {{ ref('fct_transactions') }}
where (flow_kind = 'income'  and direction <> 'credit')
   or (flow_kind = 'expense' and direction <> 'debit')
