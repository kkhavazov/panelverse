-- depends_on: {{ ref('work_snapshot') }}
-- depends_on: {{ ref('work_item_link') }}
-- Inputs: work_snapshot(run_id, work_id, ...), work_item_link(run_id, work_id, item_uri)
-- Output columns: total_works, linked_works, coverage (a fraction or NULL)
SELECT COUNT(DISTINCT(t1.work_id)) as total_works, COUNT(DISTINCT(t2.work_id)) as linked_works, COALESCE(
        linked_works
        / NULLIF(COUNT(DISTINCT(t1.work_id)), 0),
        NULL
    ) AS coverage 
FROM work_snapshot as t1
LEFT JOIN work_item_link as t2 ON t1.work_id = t2.work_id
