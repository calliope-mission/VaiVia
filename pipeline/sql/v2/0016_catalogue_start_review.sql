CREATE TABLE IF NOT EXISTS catalogue.start_review (
 review_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 territory_id text NOT NULL REFERENCES catalogue.territory,
 start_id text NOT NULL, network_hash text NOT NULL,
 proposal_hash text NOT NULL, reviewer text NOT NULL,
 reviewed_at timestamptz NOT NULL, note text NOT NULL,
 decision jsonb NOT NULL
);
