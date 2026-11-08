-- Shared ground is computed offline from authoritative geometry, including
-- coincident sections belonging to different OSM way IDs and reversed walking.
CREATE TABLE IF NOT EXISTS catalogue.route_overlap (
 release_id text NOT NULL REFERENCES catalogue.release,
 route_a text NOT NULL, route_b text NOT NULL,
 shared_fraction double precision NOT NULL CHECK(shared_fraction BETWEEN 0 AND 1),
 PRIMARY KEY(release_id,route_a,route_b), CHECK(route_a < route_b)
);
