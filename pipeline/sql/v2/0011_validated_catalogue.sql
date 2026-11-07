-- Additive reviewed catalogue. No references to transient source_map IDs.
CREATE TABLE IF NOT EXISTS catalogue.territory (
 territory_id text PRIMARY KEY, name text NOT NULL,
 geom geometry(MultiPolygon,4326), comparison_geom geometry(MultiPolygon,4326),
 buffer_m double precision NOT NULL DEFAULT 2000,
 network_hash text, report jsonb, network_review jsonb,
 starts jsonb NOT NULL DEFAULT '{}'::jsonb, sources jsonb NOT NULL DEFAULT '[]'::jsonb,
 registry jsonb NOT NULL DEFAULT '{}'::jsonb, run_id text NOT NULL
);
CREATE TABLE IF NOT EXISTS staging.catalogue_layer (
 territory_id text NOT NULL, source_id text NOT NULL, feature_id text NOT NULL,
 kind text NOT NULL, geom geometry(Geometry,4326) NOT NULL,
 properties jsonb NOT NULL, run_id text NOT NULL,
 PRIMARY KEY(territory_id,source_id,feature_id)
);
CREATE INDEX IF NOT EXISTS catalogue_layer_geom_idx ON staging.catalogue_layer USING gist(geom);
CREATE TABLE IF NOT EXISTS catalogue.segment_evidence (
 territory_id text NOT NULL, segment_hash text NOT NULL,
 assessment jsonb NOT NULL, reviewer text NOT NULL, reviewed_at timestamptz NOT NULL,
 PRIMARY KEY(territory_id,segment_hash)
);
CREATE TABLE IF NOT EXISTS catalogue.validated_route (
 route_id text PRIMARY KEY, territory_id text NOT NULL REFERENCES catalogue.territory,
 start_id text NOT NULL, character_id text NOT NULL, geometry_id text NOT NULL
);
CREATE TABLE IF NOT EXISTS catalogue.route_version (
 route_id text NOT NULL REFERENCES catalogue.validated_route,
 version integer NOT NULL CHECK(version>0), content_hash text NOT NULL,
 status text NOT NULL CHECK(status IN ('needs_review','approved','rejected','needs_change','withdrawn')),
 facts jsonb NOT NULL, document jsonb NOT NULL, ground jsonb NOT NULL,
 checks jsonb NOT NULL, score double precision NOT NULL,
 geom geometry(LineString,4326) NOT NULL, run_id text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(route_id,version), UNIQUE(route_id,content_hash)
);
CREATE INDEX IF NOT EXISTS route_version_geom_idx ON catalogue.route_version USING gist(geom);
CREATE TABLE IF NOT EXISTS catalogue.route_segment (
 route_id text NOT NULL, version integer NOT NULL, seq integer NOT NULL,
 segment_hash text NOT NULL, forward boolean NOT NULL, snapshot jsonb NOT NULL,
 PRIMARY KEY(route_id,version,seq),
 FOREIGN KEY(route_id,version) REFERENCES catalogue.route_version(route_id,version)
);
CREATE TABLE IF NOT EXISTS catalogue.route_review (
 review_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 route_id text NOT NULL, version integer NOT NULL, content_hash text NOT NULL,
 decision text NOT NULL CHECK(decision IN ('approved','rejected','needs_change')),
 reviewer text NOT NULL, note text NOT NULL DEFAULT '', reviewed_at timestamptz NOT NULL,
 FOREIGN KEY(route_id,version) REFERENCES catalogue.route_version(route_id,version)
);
CREATE TABLE IF NOT EXISTS catalogue.release (
 release_id text PRIMARY KEY, territory_id text NOT NULL REFERENCES catalogue.territory,
 registry jsonb NOT NULL, starts jsonb NOT NULL, sources jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(), synced_at timestamptz
);
CREATE TABLE IF NOT EXISTS catalogue.release_route (
 release_id text NOT NULL REFERENCES catalogue.release,
 route_id text NOT NULL, version integer NOT NULL,
 PRIMARY KEY(release_id,route_id),
 FOREIGN KEY(route_id,version) REFERENCES catalogue.route_version(route_id,version)
);
CREATE TABLE IF NOT EXISTS catalogue.active_release (
 territory_id text PRIMARY KEY REFERENCES catalogue.territory,
 release_id text NOT NULL REFERENCES catalogue.release
);

CREATE TABLE IF NOT EXISTS catalogue.edge_annotation (
 territory_id text NOT NULL, edge_id bigint NOT NULL, segment_hash text NOT NULL,
 metrics jsonb NOT NULL, samples jsonb NOT NULL,
 PRIMARY KEY(territory_id,edge_id)
);
