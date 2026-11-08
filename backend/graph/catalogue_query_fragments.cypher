// Reviewed static Cypher and common CASE expressions.

// fragment: comparison_01
CASE WHEN {expression} IS NULL THEN 'unknown' WHEN {predicate} THEN 'pass' ELSE 'fail' END

// fragment: compile_spec_01
WITH rv, [{nodes}] AS statuses WITH rv, [x IN statuses WHERE x.status <> 'pass'] AS differences WHERE size(differences) = 0 OR ($alternatives AND size(differences) = 1 AND differences[0].relaxable) RETURN rv.route_id AS route_id, rv.version AS version, differences ORDER BY size(differences), route_id LIMIT $limit

// fragment: group_01
CASE ({value_0}) WHEN 'pass' THEN 'fail' WHEN 'fail' THEN 'pass' ELSE 'unknown' END

// fragment: comparison_02
{expression} >= {value_1} AND {expression} <= {value_2}

// fragment: graph_01
CASE WHEN size({legs}) = 0 OR any(l IN {legs} WHERE l.{field} IS NULL) THEN null ELSE reduce(total = 0.0, l IN {legs} | total + l.{field}) END

// fragment: graph_02
[l IN {legs} | CASE WHEN l.{known} > {cap} THEN 'fail' WHEN l.{field} <= {cap} THEN 'pass' ELSE 'unknown' END]

// fragment: graph_03
CASE WHEN size({legs}) = 0 THEN 'unknown' WHEN 'fail' IN {statuses} THEN 'fail' WHEN 'unknown' IN {statuses} THEN 'unknown' ELSE 'pass' END

// fragment: graph_04
CASE WHEN EXISTS {{ MATCH (rv)-[u:USES_TRAIL]->(t:Trail) WHERE t.ref = {value} AND u.shared_m >= 100 }} THEN 'pass' ELSE 'fail' END

// fragment: graph_05
CASE WHEN 'pass' IN {statuses} THEN 'pass' WHEN 'unknown' IN {statuses} THEN 'unknown' ELSE 'fail' END

// fragment: graph_06
CASE WHEN any(l IN {legs} WHERE l.{key}_max > {cap}) THEN 'fail' WHEN size({legs}) = 0 OR any(l IN {legs} WHERE l.{key}_max IS NULL OR l.{key}_unknown_m > 0) THEN 'unknown' ELSE 'pass' END

// fragment: graph_07
CASE WHEN rv.{known} > {cap} THEN 'fail' WHEN rv.{field} <= {cap} THEN 'pass' ELSE 'unknown' END

// fragment: reviewed_001
CASE WHEN {one} THEN '{first}' WHEN {two} THEN '{second}' ELSE '{default}' END

// fragment: reviewed_003
CASE WHEN rv.shape = {value_0} THEN 'pass' ELSE 'fail' END

// fragment: reviewed_005
[(rv)-[:HAS_LEG]->(l:Leg)-[v:VISITS]->(p:POI) WHERE (p.poi_id = {value} OR {value} IN labels(p)) {scope} | v.itin_pos_m]

// fragment: reviewed_006
size({left}) > 0 AND size({right}) > 0 AND ({value_2}) < ({value_3})

// fragment: reviewed_010
reduce(m = null, x IN {xs} | CASE WHEN m IS NULL OR x < m THEN x ELSE m END)

// fragment: reviewed_011
MATCH (rv)-[:HAS_LEG]->(poi_leg_{index}:Leg)-[:VISITS]->(poi_{index}:{typ}) RETURN rv.route_id AS route_id, rv.version AS version ORDER BY size(differences), route_id LIMIT $limit

// fragment: interval_status
CASE WHEN ({lower}) IS NULL OR ({upper}) IS NULL THEN 'unknown' WHEN {passed} THEN 'pass' WHEN {failed} THEN 'fail' ELSE 'unknown' END

// fragment: target_graph
CASE WHEN NOT EXISTS {{ MATCH (rv)-[:TARGETS]->(:POI) }} THEN 'fail' WHEN EXISTS {{ MATCH (rv)-[:TARGETS]->(p:POI) WHERE {predicate} }} THEN 'pass' ELSE 'fail' END
