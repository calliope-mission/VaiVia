# Character search and candidate review

Proposal for Oscar's review, 2026-11-05. These recommendations have not changed
active configuration or generated routes. Resolve the four requested start
changes and review the character settings before generating candidates.

## Agreed boundaries

Keep the full approved network and existing buffer, including the detached
northern component. Future starts can use it. Eight starts are approved;
Monterosso, Sorisole, Torre Boldone and Alzano Lombardo need relocation.
Each route has one creation character and can qualify for other characters.
Known hard failures exclude publication; promising failed or incomplete
candidates remain inspectable in an admin console.

## Search design and existing parts

Character search happens offline over the prepared network. Public conversation
searches the approved catalogue afterwards. The existing generator uses bounded
geometric seeds (16 bearings, five duration targets, maximum 400 attempts per
start/character), with peak and venue anchors. It keeps eligible candidates, or
some candidates blocked by unknown evidence. Known hard failures currently
survive as counts rather than full review cards. The existing static review
page provides maps, profiles and decisions; the console below needs more work.

Proposed search:

1. Start at the reviewed access. Find the legal reachable component for the
   activity. Missing permission evidence is distinct from a prohibition.
2. Find character anchors within an optimistic time envelope, then check actual
   network travel cost. A circular search radius alone cannot prove reachability.
3. Search different anchor combinations and corridors using directed segments
   and character costs. Include all connectors in geometry and metrics.
4. Compute facts and every hard-rule verdict before eligibility scoring. Retain
   failures with geometry, measurements and reasons in a separate admin pool.
5. Assess the completed route against every active character, recomputing time
   for the appropriate pace and itinerary scope.
6. Rank passing routes and retain target 3, maximum 4 per start/character. Shared
   unique physical length / shorter route's unique physical length must be <40%.
   Reversing the same ground does not make a distinct route.
7. Review exact route versions; publish approved versions through a separate job.

The attempt limit is not proof that no route exists. Distinguish search budget
exhausted, no candidate found, all candidates failed, evidence missing and none
approved. Show these separately in the start/character coverage matrix.

## Proposed parameters

Bands are inclusive and use unrounded estimated moving time. Stops, play, meals
and transport are excluded. Hard rules apply to the entire assessed itinerary,
including connectors and any return included in that assessment.

| Character | Duration and scope | Hard rules | Anchors and preferences |
| --- | --- | --- | --- |
| `family_1h` | 45–75 min, child pace, complete outing | Loop or short out-and-back; ≤3 km total; ≤150 m ascent; maximum T1; no exposed segments; propose maximum absolute rolling 20 m gradient **15%**, replacing the draft 20%; missing hard evidence blocks approval | Playground, drinking water, meadow and woodland anchors; firm ground; fewer crossings; flag slopes >10% for inspection |
| `bike_1h` | 50–70 min, bicycle moving time, complete outing | Loop; legal cycling over the entire route including directions, barriers and reviewed park rules; tagged MTB scale ≤1; untagged technical suitability needs evidence | Gravel/trail circuits; possible-asphalt ≤40% is a **preference**; favour sustained 50 m climbs ≤10% and descents ≤15% |
| `summit_2h` | 105–135 min, adult pace, complete round trip | Loop or out-and-back actually reaching a verified natural peak access; return included; maximum T2; legal connected approach; missing hard evidence blocks approval | Peak anchors first; loop and independently verified viewpoint preferred |
| `nature_to_restaurant` | 30–60 min, adult pace, outbound only | Possible-asphalt ≤20%; food destination; endpoint within 50 m of verified entrance/access along a legal connected approach, included in geometry; missing hard evidence blocks approval | Woodland/meadow corridors to restaurant, trattoria, agriturismo or rifugio; separately measured and reviewed return |

Family age and bicycle/rider profile are calibration questions. Initial
recommendations: independently walking children around 5–8; recreational
mountain biking. A stroller character needs separate width, surface, steps and
barrier rules. Bicycle type is not evidence that a route is personally suitable.

The proposed family 15% ceiling and bicycle slope preferences are product
choices for local calibration, not published suitability standards. The 5 m
DTM supports gradient checks, not proof of exposure, steps or ground condition.

Definitions to freeze with these values:

- Short out-and-back: apply ≤3 km and the family time band to both directions
  together; no additional arbitrary distance cap.
- Loop: returns to the reviewed access, with ≤20% retraced physical length.
  Apply that retrace rule only to loops, not to out-and-backs.
- Peak reached: require mapped access or a reviewed connection. Proximity alone
  is insufficient. A summit loop's outing target and physical endpoint differ.
- Food destination: mapped category must support the description. A generic café
  is not automatically a restaurant; a hut does not automatically serve meals.
  Keep category and meal-service unknowns visible rather than inventing them.
- Return: use a separately measured reverse itinerary where legal, or a reviewed
  loop return. Unreviewed returns are not published route options. Outbound time
  must never be shown as complete outing time.
- Shade: forest share is woodland-cover evidence, not continuous shade. Animals
  are a highlight only where source data supports that claim.
- Road crossings: rank fewer crossings and show their locations/unknowns;
  crossing counts do not establish traffic conditions.

## Time models and research

Retain the requested DIN/DAV-style walking model:

```text
H = total_distance_km / 4
V = total_ascent_m / 300 + total_descent_m / 500
adult_hours = max(H, V) + 0.5 * min(H, V)
child_hours = adult_hours * 1.5
```

Calculate over the complete assessed itinerary. Version the elevation filtering
method; do not combine rounded subleg estimates. Missing terrain prevents time
qualification. Store pace, model version and whole-outing/round-trip/outbound
basis with each estimate. Label every displayed time as estimated moving time.

The [Alpine associations' trail handbook](https://www.alpenverein.at/bk/wegehandbuch/Wegehandbuch_opf_files/pdfs/Wegehandbuch__.pdf)
documents the 4/300/500 and half-smaller-component method. The
[Swiss hiking association](https://www.schweizer-wanderwege.ch/de/wissen/signalisation/wanderzeit)
describes a different official calculation and different simple rule of thumb.
Do not call our formula the exact Swiss signage formula. Child ×1.5 remains our
tunable assumption, not an individual prediction.

Initial bicycle model, a calibration hypothesis:

| Surface | Flat speed |
| --- | ---: |
| Paved | 18 km/h |
| Gravel | 14 km/h |
| Ground | 10 km/h |
| Unknown | 8 km/h for diagnostics, not suitability evidence |

| Absolute gradient | Uphill factor | Downhill factor |
| --- | ---: | ---: |
| ≤2% | 1.00 | 1.00 |
| >2–5% | 0.75 | 1.10 |
| >5–10% | 0.50 | 0.90 |
| >10% | 0.30 | 0.60 |

Clamp speeds to 3–22 km/h; sum directed segment times. This assumes an
unassisted ride; e-bike, dismounting and stops need explicit other assumptions.
The [OSM MTB scale definition](https://wiki.openstreetmap.org/wiki/Key%3Amtb_scale)
separates technical difficulty from legality and uphill difficulty. MTB scale 1
alone does not establish an easy climb. Test gradients and barriers separately.

## Surface and evidence policy

Preserve the owner's earlier decision: the phrase “no asphalt” means at most
20% possible asphalt, disclosed in “How I read it”. Explicit tighter limits,
including 0% or 10%, override it. “No paving” means 0% of all paving. Unknown and
generic paved length count toward possible asphalt. Never treat missing surface
as unpaved. The restaurant 20% cap is hard; the bicycle 40% target is a preference
unless the question explicitly makes it a limit.

Difficulty, exposure, permission and venue access may come from mapped tags,
applicable documented rules or reviewed segment evidence. No tag is not a pass.
[SAC grading definitions](https://www.sac-cas.ch/en/ausbildung-und-sicherheit/tourenplanung/grading-systems)
also explain why difficulty and exposure must be separate. Do not infer no
exposure from T1 alone or make safety guarantees from a character label.

## Creation and compatibility

Store one immutable creation character and specification version as provenance.
Assess the completed route against every active character using the same
deterministic rules, including duration and the correct pace/scope:

```yaml
route_version: "<exact version>"
character_id: family_1h
character_version: "<reviewed specification version>"
scope: whole_outing
activity: walk
pace: child_walk
estimated_minutes: "<recomputed number or unknown>"
result: "compatible | incompatible | evidence_needed"
rule_results: "<every rule: pass/fail/unknown/not_applicable>"
facts_hash: "<hash>"
evidence_hash: "<hash>"
assessed_at: "<timestamp>"
```

Compatibility does not publish a route. Matching requires an approved current
route version and a passing current assessment for the requested character.
Retain failed assessments in the admin store. Changes to geometry, evidence,
rules or time models invalidate affected assessments and reviews.

A restaurant leg inside a summit loop is not automatically another catalogue
route: identify and assess the exact leg and return. A walking route qualifies
for cycling only if bicycle legality, technical requirements, shape and time
all pass. Never reuse the creation character's minutes for every character.

## Admin console

Keep this separate from public chat. Reuse existing route documents, MapLibre,
profiles and decision-import validation. Start with a local console; remote
hosting/authentication is a separate decision. Public agents have no approval,
evidence-editing, route-editing or generation tools.

Queue views: eligible awaiting review; evidence needed; promising hard failures;
needs change; approved; rejected; stale after rebuild. Filter by start, creation
character, compatible character, failed rule and source coverage. Include a
12-start × four-character coverage matrix with rejection counts and reasons.

Each card includes map, profile, surface breakdown, metrics, source dates,
creation character, compatibility table, highlights, unknowns, return legs and
version differences. Clicking a rule highlights its segments and profile
intervals. Every rule gets a row, including passes, with failures/unknowns first:

| Rule field | Illustrative example |
| --- | --- |
| ID / specification version / scope | family.max_ascent / v2 / whole outing |
| Limit and measurement | ≤150 m; measured 172 m |
| Verdict | Fail; approval blocked |
| Evidence and coverage | Terrain edition, coverage, calculation version |
| Location | Segment IDs and distance intervals responsible |
| Resolution | Change route, correct evidenced data, or separately review a new character specification |

Show numerical distance from limits and distinguish known failures from unknown
evidence. A single red badge or raw JSON is insufficient for the console.

Retain up to four distinct promising failed candidates per start/character in
addition to eligible candidates, plus compact diagnostics for the rest. Rank
this inspection queue by repairability, evidence gaps and preferences. Preserve
auditable diagnostics for illegal/disconnected candidates too, but do not
promote them merely for high nature scores. Scores never change eligibility.

Actions: approve, reject, needs change, attach evidence, request regeneration.
The backend rejects approval if any applicable hard rule fails or is unknown.
There is no “approve anyway”. A correction creates an auditable reassessment
or content version before approval becomes possible.

Persist reviewer, time, note, exact route/content hash, character versions and
evidence hashes. Reject stale decisions and retain history. Support export of
review decisions. Approval feeds the release/sync job; it does not directly
publish from a map click.

## Freeze and first search

Review the four parameter rows, family age/gradient, bicycle profile and time
assumptions before copying approved values into the versioned registry. Do not
tune duration bands just to fill gaps. New characters should combine registered
facts, rules and anchors in configuration; a genuinely new fact extractor may
still need implementation.

Then report legal reachable km, anchor counts, evidence gaps, terrain coverage
and optimistic time bounds for each start/character before full search. A
2-hour summit round trip may honestly have no candidate from some urban starts.
Review sample passes and failures for every character, and compare estimates
with measured outings where available. Tuning versions the rule/time model and
reruns affected assessments; unchanged route identities remain stable.
