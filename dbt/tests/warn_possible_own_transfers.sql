-- A WARNING, not a failure: same-amount pairs between your own accounts that
-- may be counted as both spending and income. The daily job's log lists them;
-- the dashboard shows them under "Possible transfers between your accounts".
{{ config(severity='warn') }}

select * from {{ ref('mart_possible_own_transfers') }}
