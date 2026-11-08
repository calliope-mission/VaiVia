-- The reader role sees only the active, approved public release.
CREATE OR REPLACE VIEW serving.route_fit AS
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
 JOIN catalogue.active_release active ON active.release_id=rr.release_id AND active.territory_id=vr.territory_id
 LEFT JOIN catalogue.route_operational_status os ON os.route_id=rr.route_id
 WHERE vr.territory_id='parco_dei_colli' AND v.status='approved'
   AND a.is_current AND a.result='compatible' AND a.review_status='approved'
   AND jsonb_array_length(a.body->'rules')>0
   AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(a.body->'rules') AS x(rule) WHERE rule->>'status' NOT IN ('pass','not_applicable'))
   AND rr.body->'start'->>'review_status'='approved';
