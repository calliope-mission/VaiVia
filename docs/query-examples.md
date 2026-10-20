# Query Examples — Cypher Cookbook

Hand-written examples for ad-hoc queries in the Neo4j browser, against
[`backend/graph/schema.cypher`](../backend/graph/schema.cypher). They are not what the
app runs: its templates are in `backend/graph/queries.cypher`. `(:Trail)` is empty in
production (only the synthetic fixture fills it), and routes are drawn over the pack,
not in the graph, so the trail and routing examples run against the test fixture only.

---

## Level 1 — Simple Discovery

### All trails in a region

```cypher
MATCH (t:Trail)-[:LOCATED_IN]->(:Region {name: 'Lecco'})
RETURN t.name, t.difficulty, t.total_distance_m
ORDER BY t.total_distance_m ASC
```

### Trail details by name

```cypher
MATCH (t:Trail {name: 'Lago Loop'})
RETURN t.name, t.difficulty, t.total_distance_m, t.source
```

### All easy trails

```cypher
MATCH (t:Trail {difficulty: 'Easy'})
RETURN t.name, t.total_distance_m
ORDER BY t.total_distance_m ASC
```

---

## Level 2 — Compound Constraints

### Easy trail that passes a lake or swimming spot

```cypher
MATCH (t:Trail {difficulty: 'Easy'})-[:COMPOSED_OF]->(s:Segment)-[:PASSES_BY]->(p:POI)
WHERE p.type IN ['lake', 'water', 'bathing_water']
RETURN t.name, t.total_distance_m, collect(DISTINCT p.name) AS water_pois
ORDER BY t.total_distance_m ASC
```

### Trail that passes a swimming area AND has a hut nearby

```cypher
MATCH (t:Trail)-[:COMPOSED_OF]->(s1:Segment)-[:PASSES_BY]->(swim:POI {type: 'bathing_water'})
MATCH (t)-[:COMPOSED_OF]->(s2:Segment)-[:PASSES_BY]->(hut:POI {type: 'hut'})
RETURN t.name, t.difficulty, swim.name AS swim_spot, hut.name AS overnight_hut
```

### Trails near a specific POI (within 5 km)

```cypher
MATCH (p:POI {name: 'Lake Como'})
MATCH (t:Trail)-[:COMPOSED_OF]->(s:Segment)
WHERE point.distance(s.location, p.location) < 5000
RETURN DISTINCT t.name, t.difficulty, t.total_distance_m
ORDER BY t.total_distance_m ASC
```

### Approximate 2-hour mountain bike route

Duration is pre-computed at ingestion (elevation-aware, per activity), so this
is a plain range filter on `duration_mtb_min`:

```cypher
MATCH (t:Trail)
WHERE t.difficulty_level IN [2, 3]
  AND t.duration_mtb_min >= 90 AND t.duration_mtb_min <= 150
RETURN t.name, t.difficulty, t.total_distance_m, t.duration_mtb_min
ORDER BY abs(t.duration_mtb_min - 120) ASC
LIMIT 10
```

---

## Level 3 — Routing

### Route between two POIs under 20 km (shortest path)

Routing runs on the Intersection graph only — semantic edges like `PASSES_BY`
must never appear in a path expression. First snap each POI to its nearest
intersection, then route:

```cypher
MATCH (start:POI {name: 'Station A'}), (end:POI {name: 'Hut B'})
CALL (start) {
  MATCH (i:Intersection)
  WHERE point.distance(i.location, start.location) < 500
  RETURN i AS src ORDER BY point.distance(i.location, start.location) LIMIT 1
}
CALL (end) {
  MATCH (i:Intersection)
  WHERE point.distance(i.location, end.location) < 500
  RETURN i AS dst ORDER BY point.distance(i.location, end.location) LIMIT 1
}
MATCH path = shortestPath((src)-[:CONNECTS_TO*..100]-(dst))
WITH path, reduce(d = 0.0, r IN relationships(path) | d + r.distance_m) AS total_m
WHERE total_m < 20000
RETURN path, round(total_m / 1000, 2) AS total_km
```

A hand query only: the product no longer runs any A-to-B in the graph. `/chat` draws
A-to-B asks over the pack as outings with a named end (`docs/route-design.md`,
decision 4).

### Route with a hut at the midpoint

Find trails where a hut POI appears near the halfway distance. This depends on
`COMPOSED_OF.seq` — distance to the hut is the cumulative length of the
segments that *precede* the hut's segment along the trail (an unordered
`sum(s.length_m)` gives wrong answers).

```cypher
MATCH (t:Trail)-[c:COMPOSED_OF]->(s:Segment)-[:PASSES_BY]->(hut:POI {type: 'hut'})
WHERE t.total_distance_m > 20000
CALL (t, c) {
  MATCH (t)-[before:COMPOSED_OF]->(prev:Segment)
  WHERE before.seq <= c.seq
  RETURN sum(prev.length_m) AS distance_to_hut
}
WITH t, hut, distance_to_hut
WHERE distance_to_hut > (t.total_distance_m * 0.4)
  AND distance_to_hut < (t.total_distance_m * 0.6)
RETURN t.name, t.difficulty, t.total_distance_m,
       hut.name AS midpoint_hut,
       round(distance_to_hut / 1000, 1) AS km_to_hut
ORDER BY t.total_distance_m DESC
LIMIT 10
```

### Avoid paved roads (surface filter)

```cypher
MATCH (t:Trail)-[:COMPOSED_OF]->(s:Segment)
WITH t, collect(s.surface) AS surfaces
WHERE NONE(surf IN surfaces WHERE surf IN ['asphalt', 'paved', 'concrete'])
RETURN t.name, t.difficulty, t.total_distance_m
```

### Trail with a train station at start or end

Uses `COMPOSED_OF.seq` to identify the first and last segments of each trail.

```cypher
MATCH (t:Trail)-[c:COMPOSED_OF]->(:Segment)
WITH t, max(c.seq) AS last_seq
MATCH (t)-[c:COMPOSED_OF]->(s:Segment)
WHERE c.seq = 0 OR c.seq = last_seq
MATCH (station:POI {type: 'station'})
WHERE point.distance(s.location, station.location) < 500
RETURN DISTINCT t.name, t.difficulty, t.total_distance_m,
       collect(DISTINCT station.name) AS nearby_stations
```

---

## GDS is diagnostic only

No serving path projects the graph (R7). The one GDS call left is the connected-components
check in `scripts.check_graph_connectivity`, over `graph_project_routing` /
`graph_drop_routing`; route drawing happens over the exported pack
(`docs/route-design.md`).

---

## Semantic Search (vector)

Once description embeddings are populated:

```cypher
WITH genai.vector.encode('muddy after rain, technical roots', 'OpenAI', {token: $openai_key}) AS query_embedding
CALL db.index.vector.queryNodes('trail_embeddings', 5, query_embedding)
YIELD node AS t, score
RETURN t.name, t.difficulty, t.total_distance_m, score
ORDER BY score DESC
```
