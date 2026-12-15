-- The monthly mart must add up to the fact table it is built from.
with fact as (
    select sum(signed_amount) as net from {{ ref('fct_transactions') }}
),
mart as (
    select sum(net) as net from {{ ref('mart_monthly_cashflow') }}
)
select fact.net, mart.net
from fact, mart
where coalesce(fact.net, 0) <> coalesce(mart.net, 0)
