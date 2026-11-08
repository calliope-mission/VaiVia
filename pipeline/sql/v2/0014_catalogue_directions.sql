-- Dedicated catalogue view; legacy pack routing remains unchanged.
DROP VIEW IF EXISTS catalogue.v_catalogue_foot;
CREATE VIEW catalogue.v_catalogue_foot AS
SELECT v.id,v.source,v.target,
 CASE WHEN coalesce(e.tags->>'oneway:foot','no')='-1' THEN -1.0 ELSE cost END AS cost,
 CASE WHEN coalesce(e.tags->>'oneway:foot','no') IN ('yes','true','1') THEN -1.0 ELSE reverse_cost END AS reverse_cost
FROM catalogue.v_edges_foot v JOIN source_map.edge e ON e.edge_id=v.id;
