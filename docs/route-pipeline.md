# Route pipeline (retired design)

This doc designed the precomputed route catalogue: build routes offline, serve them at
runtime. It shipped, then was retired in R7 (2026-09-16). Routes are now drawn at ask
time (`docs/route-design.md`). The full text is in git history.

Code comments, and the applied migration `pipeline/sql/v2/0001_baseline.sql`, still cite
these findings from it. They all still hold.

- **Starts are car parks and stations.** These were the anchors it ratified.
  `pipeline/curate/anchors.py` later added settlements, GTFS stops with service and
  urban exits.
- **Destinations worth reaching** are peaks, saddles, lakes, beaches, waterfalls,
  chapels/ermitas and castles. The POI set ingested into Neo4j covers both roles
  (`backend/ingestion/overpass_client.py`).
- **A route's score is descriptive, never a filter.** Dropping candidates inside the
  build step would hide a product decision where nobody can see it. The same argument
  keeps every snapped place as a row in `anchors.py`.
- **Few car parks are named in OSM**: 37 of 266 Lecco trailheads. Naming a start from a
  nearby feature is still unsolved.
- **Wikipedia/Wikidata text covers about one destination in eight.** The rest are
  described from facts we hold. Details: `pipeline/docs/data-sources.md` §9.
- **No Trailforks text.** Their terms need written consent we do not have
  (`docs/licensing.md`).
