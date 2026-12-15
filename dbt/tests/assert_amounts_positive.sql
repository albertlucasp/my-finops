-- Direction carries the sign; amounts themselves must always be > 0.
-- A zero or negative amount means a parser misread a number.
select transaction_id, amount
from {{ ref('fct_transactions') }}
where amount <= 0
