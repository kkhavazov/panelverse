{{ config(materialized='table') }}

select '{{ selected_run() }}' as run_id, total_works, linked_works, coverage
from {{ ref('coverage') }}
