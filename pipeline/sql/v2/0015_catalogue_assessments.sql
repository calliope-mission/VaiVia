-- Reviewed characters: assessment and approval are separate, versioned facts.
CREATE TABLE IF NOT EXISTS catalogue.route_assessment (
 assessment_id text PRIMARY KEY,
 route_id text NOT NULL, version integer NOT NULL,
 character_id text NOT NULL, character_version text NOT NULL,
 time_model_version text NOT NULL, facts_hash text NOT NULL, evidence_hash text NOT NULL,
 result text NOT NULL CHECK(result IN ('compatible','incompatible','evidence_needed')),
 review_status text NOT NULL DEFAULT 'needs_review'
   CHECK(review_status IN ('needs_review','approved','rejected','needs_change','withdrawn')),
 is_current boolean NOT NULL DEFAULT true, body jsonb NOT NULL,
 assessed_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(route_id,version) REFERENCES catalogue.route_version(route_id,version)
);
CREATE UNIQUE INDEX IF NOT EXISTS route_assessment_current_idx
 ON catalogue.route_assessment(route_id,version,character_id) WHERE is_current;
CREATE TABLE IF NOT EXISTS catalogue.character_review (
 review_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 assessment_id text NOT NULL REFERENCES catalogue.route_assessment,
 assessment_hash text NOT NULL,
 decision text NOT NULL CHECK(decision IN ('approved','rejected','needs_change')),
 reviewer text NOT NULL CHECK(length(trim(reviewer))>0),
 note text NOT NULL DEFAULT '', reviewed_at timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS catalogue.route_leg (
 route_id text NOT NULL, version integer NOT NULL,
 role text NOT NULL CHECK(role IN ('whole','outbound','return')),
 seq integer NOT NULL CHECK(seq>0), body jsonb NOT NULL,
 geom geometry(LineString,4326),
 PRIMARY KEY(route_id,version,role), UNIQUE(route_id,version,seq),
 FOREIGN KEY(route_id,version) REFERENCES catalogue.route_version(route_id,version)
);
CREATE TABLE IF NOT EXISTS catalogue.route_operational_status (
 route_id text PRIMARY KEY REFERENCES catalogue.validated_route,
 availability text NOT NULL CHECK(availability IN ('open','closed','unknown')),
 operator text NOT NULL, changed_at timestamptz NOT NULL, note text NOT NULL
);
CREATE TABLE IF NOT EXISTS catalogue.release_record (
 release_id text NOT NULL, route_id text NOT NULL, version integer NOT NULL,
 body jsonb NOT NULL, record_hash text NOT NULL,
 PRIMARY KEY(release_id,route_id),
 FOREIGN KEY(release_id,route_id) REFERENCES catalogue.release_route(release_id,route_id),
 FOREIGN KEY(route_id,version) REFERENCES catalogue.route_version(route_id,version)
);
CREATE SCHEMA IF NOT EXISTS serving;
DROP VIEW IF EXISTS serving.route_fit;
CREATE VIEW serving.route_fit AS
 SELECT rr.release_id, vr.territory_id, rr.route_id, rr.version,
        a.character_id, a.review_status, a.is_current AS current,
        a.result='compatible' AS compatible,
        NOT EXISTS(SELECT 1 FROM jsonb_array_elements(a.body->'rules') AS x(rule)
                   WHERE rule->>'status' NOT IN ('pass','not_applicable'))
          AND jsonb_array_length(a.body->'rules')>0 AS hard_pass,
        v.status='approved' AS publication_approved,
        v.status='withdrawn' AS revoked,
        vr.start_id,
        ARRAY(SELECT jsonb_array_elements_text(rr.body->'start'->'serves')) AS serves,
        coalesce(os.availability,rr.body->>'availability','unknown') AS availability,
        rr.body AS facts
 FROM catalogue.release_record rr
 JOIN catalogue.validated_route vr ON vr.route_id=rr.route_id
 JOIN catalogue.route_version v ON v.route_id=rr.route_id AND v.version=rr.version
 JOIN catalogue.route_assessment a ON a.route_id=rr.route_id AND a.version=rr.version
 LEFT JOIN catalogue.route_operational_status os ON os.route_id=rr.route_id;
REVOKE ALL ON SCHEMA serving FROM PUBLIC;
REVOKE ALL ON serving.route_fit FROM PUBLIC;
