// Offline schema transaction, separate from data writes.
CREATE CONSTRAINT catalogue_route_id IF NOT EXISTS FOR (r:CatalogueRoute) REQUIRE r.route_id IS UNIQUE;
CREATE CONSTRAINT catalogue_manifest_territory IF NOT EXISTS FOR (m:CatalogueManifest) REQUIRE m.territory_id IS UNIQUE;
CREATE CONSTRAINT catalogue_start_id IF NOT EXISTS FOR (s:StartPoint) REQUIRE s.start_id IS UNIQUE;
CREATE CONSTRAINT catalogue_character_id IF NOT EXISTS FOR (c:Character) REQUIRE c.character_id IS UNIQUE;
CREATE CONSTRAINT catalogue_official_trail_id IF NOT EXISTS FOR (t:OfficialTrail) REQUIRE t.id IS UNIQUE;
