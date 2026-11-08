# Route characters and admin review

Proposal for Oscar's review, revision 3, 2026-11-05. Nothing here has changed
active configuration or generated routes.

## Purpose

A **character** is a reusable kind of outing, such as "one hour with young
children". An offline search looks for routes that fit each character from
each start. Every candidate is checked against every hard rule and shown in a
local admin console. A reviewer approves routes one character at a time. Only
approved routes enter the public catalogue, which public conversation
searches.

## Before the first search

1. Relocate Monterosso, Sorisole, Torre Boldone and Alzano Lombardo. The other
   eight starts are approved.
2. Confirm or change every value marked *calibrate* (collected in section 11).
3. Copy the approved values into the versioned registry.
4. Run the feasibility report (section 10) and review it before full search.

## Terms

| Term | Meaning |
| --- | --- |
| Start | Reviewed access point where routes begin |
| Candidate | Route produced by the search, not yet approved |
| Route version | Exact geometry and facts on one network build |
| Character | Versioned specification: duration band, scope, pace, hard rules, preferences |
| Creation character | Character a route was searched for; immutable provenance |
| Assessment | Deterministic check of one route version against one character version |
| Hard rule | Must pass for approval; verdict is pass, fail, unknown or not applicable |
| Preference | Affects ranking only, never eligibility |
| Evidence | What a verdict rests on: tag, documented rule, approved proxy or reviewer attestation |
| Approval | Reviewer decision for one route version and one character version |

Values marked *estimate* were computed from the models below, not measured.

## 1. Rules for every character

- **Network.** Use the full approved network and existing buffer, including
  the detached northern component.
- **Whole itinerary.** Hard rules apply to everything in the character's
  scope: connectors from the start, the route, and any included return.
- **Legality.** The route must be legal for the activity in each direction
  travelled, including barriers and reviewed park and regional rules.
  Missing permission evidence is not a prohibition, but it blocks approval.
- **Time.** Bands are inclusive and use unrounded estimated moving time.
  Stops, play, meals and transport are excluded. Missing terrain makes time
  unknown. Every displayed time says "estimated moving time" and its scope.
- **Unknown is not a pass.** Approval needs every applicable hard rule to
  pass.
- **Verdict precedence.** Any fail → `incompatible`; otherwise any unknown →
  `evidence_needed`; otherwise `compatible`.
- **No guarantees.** A character label never implies safety or suitability
  for a particular person.

## 2. Characters

Rule IDs are illustrative; the registry is authoritative.

### `family_1h` — one hour with young children

For adults with independently walking children of about 5–8 (*calibrate*).
Strollers need their own character with width, surface, step and barrier
rules.

| Duration | Scope | Shape |
| --- | --- | --- |
| 45–75 min at child pace | Complete outing | Loop or short out-and-back |

| Rule ID | Rule | Limit |
| --- | --- | --- |
| `family_1h.shape` | Loop or short out-and-back | — |
| `family_1h.max_length` | Total travelled length | ≤3 km |
| `family_1h.max_ascent` | Total ascent | ≤100 m (*calibrate*) |
| `family_1h.max_difficulty` | SAC hiking scale | ≤T1 |
| `family_1h.no_exposure` | Exposed segments | None |
| `family_1h.max_gradient` | Absolute gradient, any 50 m window | ≤15% (*calibrate*) |
| `family_1h.duration` | Child-pace moving time | 45–75 min |

- **Preferences:** playground, drinking water, meadow and woodland anchors;
  firm ground; fewer road crossings.
- **Inspection flags (not rules):** gradient >15% over 20 m, or >10% over
  50 m.
- **Envelope (*estimate*):** 2–3 km on flat ground; the band itself caps
  ascent at about 118 m.
- **Review checklist:** exposure attestation; water edges; unfenced drops near
  viewpoints; busy crossings.

### `bike_1h` — one-hour mountain-bike loop

For recreational, unassisted mountain biking (*calibrate*). Bicycle type is
not evidence that a route suits a rider.

| Duration | Scope | Shape |
| --- | --- | --- |
| 50–70 min bicycle moving time | Complete outing | Loop |

| Rule ID | Rule | Limit |
| --- | --- | --- |
| `bike_1h.shape` | Loop | — |
| `bike_1h.cycling_legal` | Cycling legal over the whole route, each direction travelled | Pass |
| `bike_1h.max_technical` | OSM MTB scale, by tag or approved proxy | ≤1 |
| `bike_1h.max_gradient` | Absolute gradient, any 50 m window, both directions | ≤20% (*calibrate*) |
| `bike_1h.duration` | Bicycle moving time; with unknown surface, both bounds | 50–70 min |

- **Preferences:** gravel and trail circuits; possible asphalt ≤40%; climbs
  ≤10% and descents ≤15% sustained over 50 m.
- **Envelope (*estimate*):** 15–21 km paved, 12–16 km gravel, 8–12 km ground.
- The MTB scale describes technical difficulty, not climbing difficulty or
  legality; the gradient rule covers climbs.

### `summit_2h` — two hours to a summit and back

For adults.

| Duration | Scope | Shape |
| --- | --- | --- |
| 105–135 min at adult pace | Complete round trip, return included | Loop or out-and-back |

| Rule ID | Rule | Limit |
| --- | --- | --- |
| `summit_2h.reaches_peak` | Reaches a verified natural peak by mapped access or reviewed connection | Pass |
| `summit_2h.max_difficulty` | SAC hiking scale | ≤T2 |
| `summit_2h.duration` | Adult-pace moving time | 105–135 min |

- **Preferences:** loop over out-and-back; independently verified viewpoint.
- **Envelope (*estimate*):** about 220–355 m total ascent at average gradients
  of 10–25%. A start too far below every reachable peak has no summit route.
  That is a valid result; do not widen the band.
- Proximity to a peak is not reaching it. A summit loop's target (the peak)
  and endpoint (the start) differ.

### `nature_to_restaurant` — nature walk to a meal

For adults.

| Duration | Scope | Shape |
| --- | --- | --- |
| 30–60 min at adult pace | Outbound only; return measured and shown, not band-limited | One way, with a legal return |

| Rule ID | Rule | Limit |
| --- | --- | --- |
| `nature_to_restaurant.food_destination` | Mapped category supports a meal venue | Pass |
| `nature_to_restaurant.venue_access` | Endpoint near verified entrance, on a legal connected approach included in geometry | ≤50 m |
| `nature_to_restaurant.max_possible_asphalt` | Outbound possible-asphalt share | ≤20% |
| `nature_to_restaurant.max_difficulty` | SAC hiking scale | ≤T2 (*calibrate*) |
| `nature_to_restaurant.no_exposure` | Exposed segments | None |
| `nature_to_restaurant.return` | Legal return measured: reverse itinerary or reviewed loop return | Pass |
| `nature_to_restaurant.duration` | Outbound adult-pace moving time | 30–60 min |

- **Preferences:** woodland and meadow corridors; restaurant, trattoria,
  agriturismo or rifugio.
- **Display:** show outbound and return times and surfaces separately. Never
  present outbound time as the whole outing.
- A generic café is not a restaurant, and a hut does not necessarily serve
  meals. Opening hours and season are shown as "check before going", never as
  a pass.

### Adding characters

Combine registered facts, rules and anchors in configuration. A genuinely new
fact still needs an extractor. Do not tune duration bands to fill coverage
gaps.

## 3. Definitions

- **Physical length** counts each piece of ground once. **Travelled length**
  counts it each time it is traversed.
- **Short out-and-back:** the family length and time limits apply to both
  directions together.
- **Loop:** returns to the start. Retraced share = physical length traversed
  more than once ÷ total physical length; must be ≤20%. A lollipop stem
  counts as retraced. Loops only.
- **Distinct routes:** shared physical length ÷ shorter route's physical
  length <40%. Reversing the same ground does not make a new route.
- **Route identity:** start plus ordered directed geometry, matched across
  network builds within a geometric tolerance (to specify). Network edge IDs
  are not identity; they change when ways split or the network is rebuilt.
- **Gradient:** absolute, from the smoothed profile, over the stated window.
  The smoothing method and windows are versioned.
- **Shade:** forest share is woodland-cover evidence, not continuous shade.
- **Animals:** a highlight only where source data supports it.
- **Road crossings:** counts rank routes and show locations; they say nothing
  about traffic.

## 4. Time models

### Walking

The DIN/DAV-style constants, applied per section and summed:

```text
split each directed segment at profile direction changes
  (smoothed profile; hysteresis threshold versioned)
for each section s:
  h = length_km / 4
  v = ascent_m / 300 + descent_m / 500
  t_s = max(h, v) + 0.5 * min(h, v)
adult_hours = Σ t_s            # unrounded
child_hours = 1.5 * adult_hours
```

Why per section: the formula is non-additive. On totals, a route of 3 km flat
then 1 km up 300 m and 1 km down 300 m comes to 133.5 min; per section,
156 min (*estimate*). Per-section time also works as the search's edge cost,
so search and assessment use the same number. Splitting a uniform stretch
further does not change the result; the elevation smoothing does, so it is
versioned. During calibration, report the totals result alongside.

The [Alpine associations' trail handbook](https://www.alpenverein.at/bk/wegehandbuch/Wegehandbuch_opf_files/pdfs/Wegehandbuch__.pdf)
documents the 4/300/500 constants and the half-smaller-component method. The
[Swiss hiking association](https://www.schweizer-wanderwege.ch/de/wissen/signalisation/wanderzeit)
uses a different official calculation; do not call ours the Swiss formula.
The child factor of 1.5 is a tunable assumption, not a prediction for a
particular child.

Store pace, model version, elevation method version and scope with every
estimate.

### Bicycle (calibration hypothesis)

| Surface | Flat speed |
| --- | ---: |
| Paved | 18 km/h |
| Gravel | 14 km/h |
| Ground | 10 km/h |
| Unknown | Computed at both 8 and 18 km/h |

| Absolute gradient, 50 m window | Uphill factor | Downhill factor |
| --- | ---: | ---: |
| ≤2% | 1.00 | 1.00 |
| >2–5% | 0.75 | 1.10 |
| >5–10% | 0.50 | 0.90 |
| >10% | 0.30 | 0.60 |

Clamp speeds to 3–22 km/h and sum directed segment times. The 50 m window
keeps DTM noise from flipping gradient bins. The model assumes an unassisted
ride; e-bikes, dismounting and stops need separate assumptions.

## 5. Evidence

### Sources

A hard rule passes only through a mapped tag, an applicable documented rule,
an approved proxy, or a reviewer attestation. No tag is not a pass. An
explicit tag always overrides a proxy: `sac_scale=mountain_hiking` fails
`family_1h` whatever the highway type. Difficulty and exposure are separate
([SAC grading](https://www.sac-cas.ch/en/ausbildung-und-sicherheit/tourenplanung/grading-systems));
T1 does not imply no exposure. The 5 m DTM supports gradient checks, not
exposure, steps or ground condition.

### Proxies (*calibrate*)

Validate each proxy on about 20 segments by imagery or field check before
adoption. Version proxies in the registry.

| Rule | Proxy pass | Stays unknown |
| --- | --- | --- |
| ≤T1 | `highway` = footway, pedestrian, cycleway, track, living_street, residential, service or unclassified; `highway=path` with `sac_scale=hiking` | Untagged `highway=path` |
| MTB ≤1 | `tracktype` grade1–grade3; or `surface` = asphalt, concrete, paving_stones, compacted or fine_gravel | Untagged paths; grade4–grade5 tracks |
| Cycling legal | Tags plus the reviewed regional and park rules document | Anything those do not cover |

### Reviewer attestation

Records reviewer, date, basis (field visit, street-level imagery or local
knowledge), covered segments and claim, such as "no exposed segments". It is
hashed with the other evidence and expires when covered geometry changes.
Exposure is expected to pass this way on every route that needs it, because
no mapped data proves its absence.

### Surface

- "No asphalt" in a question means possible asphalt ≤20%, disclosed in "How
  I read it". An explicit tighter limit, including 0% or 10%, overrides it.
- "No paving" means 0% of any paving.
- Unknown and generic paved surfaces count as possible asphalt. Missing
  surface is never treated as unpaved.

## 6. Search

Runs offline over the prepared network. Output is deterministic for a given
network build, specification version and seed.

1. From the start, find the legal reachable network for the activity.
2. Find character anchors inside an optimistic time envelope, then confirm
   real network travel cost. A radius alone does not prove reachability.
3. Search anchor combinations and corridors over directed segments. Edge cost
   is the character's time model plus versioned preference penalties.
   Connectors are part of geometry and metrics.
4. Compute facts and every hard-rule verdict. Keep failures with geometry,
   measurements and reasons.
5. Assess each completed route against every active character, recomputing
   time for that character's pace and scope.
6. Rank passing routes with the versioned ranking terms and weights. Keep a
   target of 3, maximum 4, distinct routes per start and character. Count
   routes approved for that character whatever their creation character.
7. Send candidates to review. Publishing is a separate job.

**Seed sources.** On the first run, also run the existing geometric seeds (16
bearings, five duration targets, 400 attempts per start and character).
Record which method found each passing candidate; keep a seed source only if
it adds distinct passes.

**Promising failures.** All legality and connectivity rules pass, and either
at most two hard rules fail, each within 15% of its limit, or all failures lie
within 10% of physical length (*calibrate*). Keep up to four per start and
character, plus compact diagnostics for the rest. Scores never change
eligibility.

**Coverage status** per start and character, each reported separately:
search budget exhausted; no candidate found; all candidates failed; evidence
missing; none approved. Exhausting the budget does not prove no route exists.

## 7. Assessment and compatibility

Each route version is assessed against every active character with the same
deterministic rules:

```yaml
route_version: "<exact version>"
character_id: family_1h
character_version: "<specification version>"
network_build: "<build id>"
time_model_version: "<id>"
elevation_method_version: "<id>"
scope: whole_outing
activity: walk
pace: child_walk
estimated_minutes: "<number or unknown>"
result: "compatible | incompatible | evidence_needed"
rule_results: "<every rule: verdict, measurement, limit, evidence source>"
facts_hash: "<hash>"
evidence_hash: "<hash>"
assessed_at: "<timestamp>"
```

- Changes to geometry, evidence, rules or models invalidate the affected
  assessments and approvals.
- Never reuse one character's minutes for another.
- A walking route qualifies for cycling only if legality, technical rules,
  shape and time all pass for `bike_1h`.
- A restaurant leg inside a summit loop is not automatically a catalogue
  route; assess the exact leg and its return.

## 8. Approval

- Approval is per route version and character version. Compatibility alone
  publishes nothing.
- The backend refuses approval while any applicable hard rule fails or is
  unknown. There is no "approve anyway". A correction creates a new
  assessment or route version first.
- The backend refuses a decision whose route, character or evidence hash no
  longer matches the current assessment.
- Each decision stores reviewer, time, note, route hash, character version and
  evidence hash. History is kept and exportable.
- Public catalogue matching requires an approved current route version and a
  passing current assessment for the requested character.
- Approval feeds the release job; nothing publishes from a click.

## 9. Admin console

Local only, separate from public chat. Remote hosting and authentication are
a later decision. Public agents have no approval, evidence, route-editing or
generation tools. Reuse existing route documents, MapLibre, profiles and
decision-import validation.

### Phase 1 — needed for the first review

**Coverage matrix.** 12 starts × 4 characters. Each cell shows approved count
against target, coverage status and top rejection reasons. Clicking a cell
opens its filtered queue.

**Queues.** Awaiting review; evidence needed; promising failures; needs
change; approved; rejected. Filter by start and character.

**Candidate page.**

- Header: route version, start, creation character, est. time per character.
- Map with surface colouring and highlighted segments; elevation profile.
- Metrics: physical and travelled length, ascent, descent, surface shares,
  retraced share, crossings, source dates.
- Compatibility table: each character's result, time and count of failing or
  unknown rules.
- Rule table, below.
- Anchors and highlights, unknowns, return legs.

**Rule table.** One row per rule, including passes. Order: fail, unknown,
pass, not applicable. Clicking a row highlights its segments on the map and
its intervals on the profile.

| Column | Example |
| --- | --- |
| Rule and version | `family_1h.max_ascent` v2 |
| Scope | Whole outing |
| Limit | ≤100 m |
| Measured | 112 m |
| Margin | +12 m (12% over) |
| Verdict | Fail — approval blocked |
| Evidence | Terrain edition, coverage, calculation version |
| Where | Segment IDs and distance intervals |
| Fix options | Change route; correct evidenced data; review a new character version |

**Actions.**

- Approve for a character: enabled only when that character's current
  assessment is `compatible`; shows the character's review checklist.
- Reject: reason required.
- Needs change: note required.
- Add attestation: select segments, state claim, basis and date; triggers
  reassessment.
- Export decisions.

### Phase 2

Version diffs; stale-after-rebuild queue; regeneration requests; filters by
creation character, compatible character, failed rule and source coverage;
batch review of compatible characters.

## 10. Feasibility report and calibration

Before full search, report for each start and character:

- legal reachable km and anchor counts;
- data coverage over reachable length for each hard rule (surface, difficulty
  tag or proxy, MTB tag or proxy, cycling legality);
- terrain coverage and optimistic time bounds;
- `summit_2h`: minimum round-trip time and ascent to each peak;
- `nature_to_restaurant`: food venues with verified access inside the
  60-minute envelope;
- walking time by both aggregations on a sample of routes.

Then review sample passes and failures for every character. Before publishing,
compare estimates with at least three measured outings per character (GPS
moving time; children of 5–8 for `family_1h`). Proposed acceptance: median
absolute error ≤15% and no single error >25% (*calibrate*). Otherwise retune
and version the model. Tuning reruns affected assessments; unchanged route
identities stay stable.

## 11. Open decisions

| Item | Proposed value |
| --- | --- |
| Family age range | Independently walking, about 5–8 |
| Family ascent cap | 100 m (draft: 150 m, unreachable within the band) |
| Family gradient | ≤15% over 50 m; flags at 20 m |
| Bicycle rider profile | Recreational, unassisted mountain biking |
| Bicycle gradient | ≤20% over 50 m, both directions |
| Restaurant difficulty | ≤T2 |
| Walking aggregation | Per section |
| Proxies | As in section 5, after sample validation |
| Promising-failure thresholds | Two rules within 15%, or failures within 10% of length |
| Ranking terms and weights | To define before first search |
| Route-identity tolerance | To define before first rebuild |
| Calibration acceptance | Median error ≤15%, none >25% |
