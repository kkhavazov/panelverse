-- Return only links missing a same-run snapshot work.
-- Return run_id, work_id and item_uri for every offending link.
select t1.run_id, t1.work_id, t1.item_uri FROM {{ ref('work_item_link') }} AS t1
LEFT JOIN {{ ref('work_snapshot') }} AS t2 ON t1.run_id = t2.run_id AND t1.work_id = t2.work_id
WHERE t2.work_id IS NULL
