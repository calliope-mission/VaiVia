# Data licensing: OpenStreetMap and Trailforks

**An engineering brief, not legal advice.** Terms read 2026-08-17; checked against the
code 2026-10-20. The 2026-08-17 code audit and the unsent Trailforks API request are in
git history.

## Bottom line

1. **VaiVia uses OpenStreetMap data (ODbL).** Elevation is Copernicus GLO-30, transit is
   GTFS, and some places carry Wikipedia/Wikidata text (`pipeline/docs/data-sources.md`).
2. **No Trailforks data has ever entered the system.** Their terms need prior written
   consent from Outside for commercial use, use in a software program and AI use. We
   have none, so nothing is wired to Trailforks (`docs/decisions.md`, Graph).
   `trailforks_ingest.fetch_live` raises `NotImplementedError`; the only Trailforks-shaped
   data is the synthetic fixture `backend/fixtures/trailforks_mock.json`, for tests.
3. **Any new basemap or data source needs its terms read and recorded here first.**

## 1. What the terms say

### Trailforks Data Use Policy (<https://www.trailforks.com/about/data/>)

> Use of Trailforks data is only allowed via the Trailforks API. You must be
> granted an access key to the API.
> You can only use the Trailforks data via the Trailforks API.
> You can not copy Trailforks data for non personal use.
> You must attribute any use of the data to Trailforks, or works produced with
> the data.

### Trailforks API page (<https://www.trailforks.com/about/api/>)

> Access is not guaranteed or usually granted to students and individuals for
> personal projects and websites.

### Outside Terms of Use (<https://www.trailforks.com/about/tou/>)

Trailforks has been owned by Outside Interactive, Inc. since 2021 (ToU updated
2025-10-03). Section 4.1:

> The Services are available for your personal, noncommercial use. Noncommercial
> use does not include the use of the Services without prior written consent
> from Outside in connection with the development of any software program,
> including, but not limited to, training a machine learning or artificial
> intelligence (AI) system.

Section 5.2 grants only a personal, noncommercial licence, with no copies, derivative
works or commercial use. Section 5.6 forbids scraping and, separately, using the
Content "for the development of any software program". Legal contact:
`legal@outsideinc.com`.

### OpenStreetMap (ODbL)

OSM data is © OpenStreetMap contributors under the Open Database Licence. Attribution
is required for Produced Works; share-alike attaches to Derivative Databases that are
publicly used. Under the OSMF
[Collective Database Guideline](https://wiki.openstreetmap.org/wiki/Collective_Database_Guideline),
non-OSM data kept as an independent data type alongside OSM data forms a Collective
Database, and share-alike applies only to the OSM-derived parts. Ingestion never merges
OSM nodes with other sources, which keeps the graph in that shape.

## 2. OSM attribution

- `frontend/components/MapView.tsx` credits map data *and* trails, links to
  `openstreetmap.org/copyright` and the ODbL text, and renders the control expanded
  (`compact: false`).
- Every route card's Sources disclosure names OpenStreetMap and the ODbL. Each route
  document carries its own attribution and licence (`docs/route-document.md`), so a
  source joins the list the day it reaches a user-facing number (Copernicus did).
- The answer model never writes a link, and trailforks.com in particular must never
  appear (`backend/chat/prompts.py`).

## 3. Precedents

- **2026-08-21: a constructed Trailforks link removed.** Ingestion built
  `trailforks.com/trails/<alias>/` from the synthetic fixture's invented slug, and the
  card rendered it. It implied a provenance and a relationship that do not exist. The
  property, its Cypher returns, the API field and the card link are gone; a test pins
  that no ingested row carries a url.
- **2026-08-28: third-party basemaps withdrawn.** OpenTopoMap (volunteer-run, discourages
  production load) and Esri World Imagery (needs an API key for production) were added
  without a terms review and withdrawn the same day.
- **Still open: the basemap itself.** `tile.openstreetmap.org`'s usage policy does not
  cover an app's traffic. Phase 13 moves it to our own PMTiles (`docs/plan.md`, Later).

## 4. Why OSM-only works

Measured 2026-08-17 with live Overpass over both regions:

| | Lecco | Bergamo |
|---|---|---|
| Paths/tracks | 11,292 | 17,092 |
| Route relations | 453 | 366 |
| ...of which named | 167 (36.9%) | 135 (36.9%) |
| `sac_scale` | 43.3% | 33.0% |
| `mtb:scale` | 22.7% | 27.2% |
| `surface` | 62.4% | 61.5% |
| `trail_visibility` | 38.8% | 31.1% |
| `osmc:symbol` (waymarking) | 84.1% | 71.9% |
| `description` on relations | 20.8% | 10.7% |

Names, CAI refs, difficulty and waymarking survive. Prose does not (10–21%), so
descriptions are composed from facts we hold, plus Wikipedia/Wikidata text where a place
has it.

## 5. If Trailforks is ever reconsidered

Only with an approved API key and a signed agreement that covers commercial, in-software
and AI use, disclosed up front. Questions for counsel at that point: whether embeddings
and LLM prompts built from their text are "development of a software program"; whether
storing and serving their prose is a prohibited copy or derivative work; one attribution
form that satisfies both Trailforks and the ODbL; and the EU angle against Outside's
Colorado law and JAMS arbitration.
