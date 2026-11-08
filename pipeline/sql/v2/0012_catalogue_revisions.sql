-- A reverted route is still a new reviewed version. The latest-content check
-- provides rebuild idempotency; historical hashes must be allowed to repeat.
ALTER TABLE catalogue.route_version DROP CONSTRAINT IF EXISTS route_version_route_id_content_hash_key;
