-- Derived context is versioned separately: the approved network is immutable.
CREATE TABLE IF NOT EXISTS catalogue.context_run (
 context_id text PRIMARY KEY,
 territory_id text NOT NULL REFERENCES catalogue.territory,
 network_hash text NOT NULL, source_hash text NOT NULL,
 definition jsonb NOT NULL, report jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS context_run_network_idx
 ON catalogue.context_run(territory_id,network_hash,created_at DESC);
CREATE TABLE IF NOT EXISTS catalogue.edge_context (
 context_id text NOT NULL REFERENCES catalogue.context_run,
 edge_id bigint NOT NULL, segment_hash text NOT NULL,
 length_m double precision NOT NULL CHECK(length_m>0),
 green_m double precision NOT NULL CHECK(green_m>=0),
 street_m double precision NOT NULL CHECK(street_m>=0),
 unknown_m double precision NOT NULL CHECK(unknown_m>=0),
 urban_m double precision NOT NULL CHECK(urban_m>=0),
 street_intervals jsonb NOT NULL,
 direct_street boolean NOT NULL, mapped_crossing boolean NOT NULL,
 green_geometry jsonb, street_geometry jsonb,
 PRIMARY KEY(context_id,edge_id)
);
