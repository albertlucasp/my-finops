{#
  dbt's default would name schemas "analytics_staging", "analytics_marts"...
  We want clean names (staging, intermediate, marts, reference), so a custom
  schema is used as-is. Models without one land in the profile's schema.
#}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {%- if custom_schema_name is none -%}
        {{ target.schema }}
    {%- else -%}
        {{ custom_schema_name | trim }}
    {%- endif -%}
{%- endmacro %}
