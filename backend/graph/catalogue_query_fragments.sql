-- Reviewed static SQL expressions for the C serving view.

-- fragment: sql_01
(SELECT CASE WHEN count(*) = 0 OR count(l->>'{field}') <> count(*) THEN NULL ELSE sum((l->>'{field}')::double precision) END FROM {legs})

-- fragment: sql_02
CASE WHEN {known} / nullif({d},0) > {cap} THEN 'fail' WHEN {upper} / nullif({d},0) <= {cap} THEN 'pass' ELSE 'unknown' END

-- fragment: sql_03
(SELECT CASE WHEN count(*) = 0 THEN 'unknown' WHEN bool_or(({status}) = 'fail') THEN 'fail' WHEN bool_or(({status}) = 'unknown') THEN 'unknown' ELSE 'pass' END FROM {legs})

-- fragment: sql_04
EXISTS (SELECT 1 FROM jsonb_array_elements(f.facts->'trails') AS x(t) WHERE t->>'ref' = {value} AND (t->>'shared_m')::double precision >= 100)

-- fragment: sql_05
(SELECT CASE WHEN bool_or(({status}) = 'pass') THEN 'pass' WHEN bool_or(({status}) = 'unknown') THEN 'unknown' ELSE 'fail' END FROM jsonb_array_elements(f.facts->'start'->'parking') AS x(p))

-- fragment: sql_06
(SELECT CASE WHEN bool_or((l->>'{key}_max')::double precision > {cap}) THEN 'fail' WHEN count(*) = 0 OR count(l->>'{key}_max') <> count(*) OR bool_or((l->>'{key}_unknown_m')::double precision > 0) THEN 'unknown' ELSE 'pass' END FROM {legs})

-- fragment: compile_spec_02
(SELECT coalesce(jsonb_agg(x),'[]'::jsonb) FROM jsonb_array_elements(jsonb_build_array({rows})) AS t(x) WHERE x->>'status' <> 'pass') AS differences FROM serving.route_fit AS f WHERE

-- fragment: sql_07
(SELECT CASE WHEN sum({known}) / nullif(sum({d}),0) > {cap} THEN 'fail' WHEN sum({upper}) / nullif(sum({d}),0) <= {cap} THEN 'pass' ELSE 'unknown' END FROM {legs})

-- fragment: reviewed_002
SELECT l FROM jsonb_array_elements(f.facts->'legs') AS e(l){scope}

-- fragment: reviewed_004
CASE WHEN f.facts->>'shape' = {value_0} THEN 'pass' ELSE 'fail' END

-- fragment: reviewed_007
SELECT (v->>'itin_pos_m')::double precision AS pos FROM {legs} CROSS JOIN LATERAL jsonb_array_elements(l->'visits') AS e(v) WHERE v->>'poi_id' = {value} OR (v->'types') ? {value}

-- fragment: reviewed_008
(SELECT min(pos) FROM ({left}) AS x) < (SELECT min(pos) FROM ({right}) AS y)

-- fragment: reviewed_009
jsonb_build_object('id', {i}::text, 'status', ({s}), 'relaxable', {r}::boolean)

-- fragment: target_sql_poi
CASE WHEN f.facts->>'target' IS NULL THEN 'fail' WHEN f.facts->>'target'={value} THEN 'pass' ELSE 'fail' END

-- fragment: target_sql_type
CASE WHEN f.facts->>'target' IS NULL THEN 'fail' WHEN NOT EXISTS(SELECT 1 FROM jsonb_array_elements(coalesce(f.facts->'pois','[]'::jsonb)) p WHERE p->>'id'=f.facts->>'target') THEN 'unknown' WHEN EXISTS(SELECT 1 FROM jsonb_array_elements(coalesce(f.facts->'pois','[]'::jsonb)) p WHERE p->>'id'=f.facts->>'target' AND p->'types' ? {value}) THEN 'pass' ELSE 'fail' END
