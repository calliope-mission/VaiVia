// Offline only: parameters are a validated approved-release projection.
// name: metadata
MERGE (m:Release {release_id:$release.release_id}) SET m += $release
WITH m
MERGE (legacy:CatalogueManifest {territory_id:$release.territory_id})
SET legacy.release_id=$release.release_id,legacy.route_count=size([r IN $routes WHERE r.baseline_props.status='approved'])
// name: characters
UNWIND $characters AS row
MERGE (c:Character {character_id:row.character_id}) SET c += row
// name: starts
UNWIND $starts AS row
MERGE (s:StartPoint {start_id:row.id}) SET s += row.props
FOREACH (label IN row.serves | MERGE (sl:StartLabel {label_id:label}) SET sl.name=label MERGE (s)-[:SERVES]->(sl))
MERGE (m:Municipality {municipality_id:row.municipality_id}) SET m.name=row.municipality_name
MERGE (s)-[:LOCATED_IN]->(m)
// name: pois
UNWIND $pois AS row
MERGE (p:POI {poi_id:row.id}) SET p += row.props
FOREACH (_ IN CASE WHEN 'Peak' IN row.types THEN [1] ELSE [] END | SET p:Peak)
FOREACH (_ IN CASE WHEN 'FoodVenue' IN row.types THEN [1] ELSE [] END | SET p:FoodVenue)
FOREACH (_ IN CASE WHEN 'Playground' IN row.types THEN [1] ELSE [] END | SET p:Playground)
FOREACH (_ IN CASE WHEN 'Viewpoint' IN row.types THEN [1] ELSE [] END | SET p:Viewpoint)
FOREACH (_ IN CASE WHEN 'DrinkingWater' IN row.types THEN [1] ELSE [] END | SET p:DrinkingWater)
FOREACH (_ IN CASE WHEN 'Parking' IN row.types THEN [1] ELSE [] END | SET p:Parking)
FOREACH (_ IN CASE WHEN 'TransitStop' IN row.types THEN [1] ELSE [] END | SET p:TransitStop)
FOREACH (_ IN CASE WHEN 'Toilets' IN row.types THEN [1] ELSE [] END | SET p:Toilets)
FOREACH (_ IN CASE WHEN 'Bench' IN row.types THEN [1] ELSE [] END | SET p:Bench)
// name: accesses
UNWIND $accesses AS row
MATCH (p:POI {poi_id:row.poi_id})
MERGE (x:POIAccess {access_id:row.id}) SET x += row.props
MERGE (p)-[:HAS_ACCESS]->(x)
// name: routes
UNWIND $routes AS row
MERGE (r:Route:CatalogueRoute {route_id:row.route_id})
SET r += row.baseline_props
SET r.availability=row.availability,r.creation_character_id=row.created_for
MERGE (rv:RouteVersion {route_version_id:row.route_version_id}) SET rv += row.props
MERGE (rv)-[:VERSION_OF]->(r)
WITH row,rv
MATCH (s:StartPoint {start_id:row.start_id}), (c:Character {character_id:row.created_for})
MERGE (rv)-[:STARTS_AT]->(s)
MERGE (rv)-[e:CREATED_FOR]->(c) SET e.spec_version=row.creation_spec_version
// name: targets
UNWIND $targets AS row
MATCH (rv:RouteVersion {route_version_id:row.route_version_id}), (p:POI {poi_id:row.poi_id})
MERGE (rv)-[:TARGETS]->(p)
// name: assessments
UNWIND $assessments AS row
MATCH (rv:RouteVersion {route_version_id:row.route_version_id}), (c:Character {character_id:row.character_id})
MERGE (a:Assessment {assessment_id:row.id}) SET a += row.props
MERGE (rv)-[:HAS_ASSESSMENT]->(a)
MERGE (a)-[:FOR_CHARACTER]->(c)
// name: rules
UNWIND $rules AS row
MATCH (a:Assessment {assessment_id:row.assessment_id})
MERGE (rr:RuleResult {rule_result_id:row.id}) SET rr += row.props
MERGE (a)-[:HAS_RULE_RESULT]->(rr)
// name: legs
UNWIND $legs AS row
MATCH (rv:RouteVersion {route_version_id:row.route_version_id})
MERGE (l:Leg {leg_id:row.id}) SET l += row.props
MERGE (rv)-[:HAS_LEG]->(l)
// name: visits
UNWIND $visits AS row
MATCH (l:Leg {leg_id:row.leg_id}), (p:POI {poi_id:row.poi_id})
MERGE (l)-[v:VISITS {pass_no:row.pass_no}]->(p) SET v += row.props
// name: passing
UNWIND $passing AS row
MATCH (l:Leg {leg_id:row.leg_id}), (p:POI {poi_id:row.poi_id})
MERGE (l)-[n:PASSES_NEAR]->(p) SET n += row.props
// name: ends_start
UNWIND $ends_start AS row
MATCH (l:Leg {leg_id:row.leg_id}), (s:StartPoint {start_id:row.start_id})
MERGE (l)-[:ENDS_AT]->(s)
// name: ends_access
UNWIND $ends_access AS row
MATCH (l:Leg {leg_id:row.leg_id}), (p:POIAccess {access_id:row.access_id})
MERGE (l)-[e:ENDS_AT]->(p) SET e.network_to_target_m=row.distance_m
// name: trails
UNWIND $trails AS row
MATCH (rv:RouteVersion {route_version_id:row.route_version_id})
MERGE (t:Trail {trail_id:row.id}) SET t.ref=row.ref,t.search_names=row.search_names
MERGE (rv)-[u:USES_TRAIL]->(t) SET u.shared_m=row.shared_m
// name: habitats
UNWIND $habitats AS row
MATCH (rv:RouteVersion {route_version_id:row.route_version_id})
MERGE (h:Habitat {habitat_id:row.id}) SET h.name=row.id
MERGE (rv)-[e:CROSSES_HABITAT]->(h) SET e.share=row.share,e.length_m=row.length_m
// name: overlaps
UNWIND $overlaps AS row
MATCH (a:RouteVersion {route_version_id:row.a}), (b:RouteVersion {route_version_id:row.b})
MERGE (a)-[e:OVERLAPS]->(b) SET e.shared_m=row.shared_m,e.shorter_share=row.share
// name: near
UNWIND $near AS row
MATCH (s:StartPoint {start_id:row.start_id}), (p:POI {poi_id:row.poi_id})
MERGE (s)-[e:NEAR]->(p) SET e += row.props
