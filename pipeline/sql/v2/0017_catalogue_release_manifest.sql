-- Offline evidence gates and release projection metadata, never writable by serving.
CREATE TABLE IF NOT EXISTS catalogue.design_review (
 territory_id text NOT NULL REFERENCES catalogue.territory,
 kind text NOT NULL CHECK(kind IN ('feasibility','calibration')),
 content_hash text NOT NULL, body jsonb NOT NULL, reviewer text NOT NULL,
 reviewed_at timestamptz NOT NULL, PRIMARY KEY(territory_id,kind,content_hash)
);
CREATE TABLE IF NOT EXISTS catalogue.release_manifest (
 release_id text PRIMARY KEY REFERENCES catalogue.release,
 body jsonb NOT NULL, content_hash text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS catalogue.embedding_cache (
 text_hash text NOT NULL, model text NOT NULL, dimensions integer NOT NULL CHECK(dimensions>0),
 embedding jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(text_hash,model,dimensions)
);
REVOKE ALL ON catalogue.design_review,catalogue.release_manifest,catalogue.embedding_cache FROM PUBLIC;
