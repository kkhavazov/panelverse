{% macro selected_run() %}
    {% set run_id = var('run_id') | string %}
    {% if not modules.re.fullmatch('[A-Za-z0-9_-]+', run_id) %}
        {{ exceptions.raise_compiler_error('Expected a single run ID') }}
    {% endif %}
    {{ return(run_id) }}
{% endmacro %}

{% macro silver_partition(dataset) %}
    {% set root = env_var('PANELVERSE_SILVER', 'data/silver') | replace("'", "''") %}
    select *
    from read_parquet(
        '{{ root }}/{{ dataset }}/run_id={{ selected_run() }}/part.parquet',
        hive_partitioning = false
    )
    where case when run_id = '{{ selected_run() }}' then true
               else error('Unexpected run ID in {{ dataset }}') end
{% endmacro %}
