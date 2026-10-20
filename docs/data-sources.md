# Data sources

The evaluated sources, their licences and verdicts are in
`pipeline/docs/data-sources.md`.

- **OpenStreetMap** (ODbL) is the only source of geography. The pipeline reads a
  Geofabrik extract into PostGIS (`pipeline/load/osm.py`). The backend's Neo4j graph
  still loads OSM places through Overpass (`backend/ingestion/overpass_client.py`, run by
  `ingestion.osm_ingest`; responses cached on disk).
- **Elevation** is Copernicus GLO-30, **transit** is GTFS, and some places carry
  Wikipedia/Wikidata text.
- **Trailforks**: never used. Its terms need written consent we do not have
  (`docs/licensing.md`). `trailforks_ingest` runs only with `--mock`, over the synthetic
  `backend/fixtures/trailforks_mock.json`, for tests.
