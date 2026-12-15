{#
  A small generic test so we don't need the dbt_utils package for one check:
  fails if any combination of the given columns appears more than once.
#}
{% test dbt_utils_free_unique_combination(model, columns) %}
select {{ columns | join(', ') }}, count(*) as n
from {{ model }}
group by {{ columns | join(', ') }}
having count(*) > 1
{% endtest %}
