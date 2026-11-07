// Dedicated offline WRITE transaction. Query service never loads this file.
// name: routes
UNWIND $routes AS row
MERGE (r:Route:CatalogueRoute {route_id: row.route_id})
SET r = row.props

// name: clear_links
MATCH (r:CatalogueRoute {territory_id: $territory})-[e:STARTS_AT|HAS_CHARACTER|PASSES_BY|ENDS_AT|IN_AREA|THROUGH|USES_TRAIL]->()
DELETE e

// name: starts
UNWIND $routes AS row
MATCH (r:CatalogueRoute {route_id: row.route_id})
MERGE (s:StartPoint {start_id: row.start_id})
SET s.name=row.start_name, s.location=point({longitude:row.lon,latitude:row.lat})
MERGE (r)-[:STARTS_AT]->(s)
MERGE (c:Character {character_id: row.character_id})
MERGE (r)-[:HAS_CHARACTER]->(c)
MERGE (a:Area {area_id: $territory})
MERGE (r)-[:IN_AREA]->(a)

// name: places
UNWIND $places AS row
MATCH (r:CatalogueRoute {route_id:row.route_id})
MERGE (p:POI {osm_id:row.poi_id})
SET p.name=row.name,p.type=row.kind
MERGE (r)-[:PASSES_BY]->(p)

// name: destinations
UNWIND $destinations AS row
MATCH (r:CatalogueRoute {route_id:row.route_id})
MERGE (p:POI {osm_id:row.poi_id})
MERGE (r)-[:ENDS_AT]->(p)

// name: habitats
UNWIND $habitats AS row
MATCH (r:CatalogueRoute {route_id:row.route_id})
MERGE (h:Habitat {habitat_id:row.kind})
MERGE (r)-[e:THROUGH]->(h)
SET e.share=row.share

// name: trails
UNWIND $trails AS row
MATCH (r:CatalogueRoute {route_id:row.route_id})
MERGE (t:Trail:OfficialTrail {id:row.trail_id})
SET t.ref=row.ref,t.name=row.name
MERGE (r)-[:USES_TRAIL]->(t)

// name: withdraw
MATCH (r:CatalogueRoute {territory_id:$territory})
WHERE NOT r.route_id IN $route_ids
SET r.status='withdrawn'

// name: manifest
MERGE (m:CatalogueManifest {territory_id:$territory})
SET m.release_id=$release_id,m.route_count=$route_count
