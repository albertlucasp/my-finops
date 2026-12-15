{#
  True when `column` contains any of the names in var('owner_name').
  Banks print the account holder's name on transfers, so a transfer whose
  counterparty is *you* is money moving between your own accounts, not
  income or spending. With no owner name configured this is always false,
  which is safe: those rows simply fall through to the normal rules.
#}
{% macro is_own_account(column) -%}
    {%- set names = [] -%}
    {%- for n in (var('owner_name') or '').split(',') -%}
        {%- if n | trim -%}{%- do names.append(n | trim | upper | replace("'", "''")) -%}{%- endif -%}
    {%- endfor -%}
    {%- if names | length == 0 -%}
        false
    {%- else -%}
        (
        {%- for n in names %}
            upper(coalesce({{ column }}, '')) like '%{{ n }}%'{% if not loop.last %} or{% endif %}
        {%- endfor %}
        )
    {%- endif -%}
{%- endmacro %}
