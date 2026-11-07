/** Shapes the gateway proxies through from the backend. Metres and minutes. */

export interface PoiRef {
  name: string | null;
  type: string;
}

export interface Trail {
  id: string;
  name: string;
  activity: string;
  difficulty: string;
  difficulty_level: number;
  difficulty_notes: string | null;
  landscape_description: string | null;
  total_distance_m: number;
  elevation_gain_m: number | null;
  elevation_loss_m: number | null;
  duration_hike_min: number | null;
  duration_mtb_min: number | null;
  best_seasons: string[];
  seasonal_hazards: string[];
  pois: PoiRef[];
}

/** One route DRAWN for this ask by the pack engine. Note the field names
 *  differ from Trail: a Route is generated, not curated. The name is
 *  historical — it carries every drawn shape now, not only loops. */
export interface Loop {
  id: string;
  version?: number;
  release_id?: string;
  match_status?: 'match' | 'alternative';
  differences?: string[];
  estimated_minutes?: number;
  duration_basis?: string;
  character?: string;
  geometry_character?: string;
  catalogue_group?: number;
  estimated_minutes_range?: [number, number];
  transport_status?: string;
  availability?: 'open' | 'closed' | 'unknown';
  venue?: { name: string | null; kind: string; tags: { opening_hours?: string } } | null;
  return_options?: { label: string; geometry: GeoJSON.LineString; profile: RouteProfile | null; difficulty?: { sac_scale: string | null; sac_max: string | null; graded_share: number };
    measures: { distance_m: number; ascent_m: number | null; descent_m?: number | null }; estimated_minutes: number;
    surface?: Record<string, number> }[];
  activity: string;
  /** 'drawn' for a route the planner drew for this ask. */
  kind: string;
  /** 'loop' | 'out_and_back' | 'destination' (drawn) or 'circular' |
   *  'linear' (measured on a mapped OSM route). */
  shape: string;
  /** A destination route is named after where it goes ("To Rifugio Elisa");
   *  an OSM relation after itself; null when nothing earned a name — the card
   *  shows its distance instead of inventing one. */
  name: string | null;
  ref: string | null;
  destination_name: string | null;
  distance_m: number;
  ascent_m: number | null;
  /** The expanded card's figures — measured when the route was drawn, so
   *  they travel with every row rather than needing a second fetch. */
  descent_m: number | null;
  lowest_m: number | null;
  highest_m: number | null;
  surface_dominant: string | null;
  pieces: number | null;
  continuous: boolean | null;
  graded_share: number | null;
  /** Two grades, both true (metadata-rules.md): sac_scale is the CHARACTER
   *  (hardest grade covering ≥5% — the label it wears), sac_max the EXIGENT
   *  grade (hardest metre walked — what you must be able to handle). */
  sac_scale: string | null;
  sac_max: string | null;
  /** The access conjunction along the walked sequence: one forbidding segment
   *  forbids. null = unknown, which is not yes. */
  mtb_rideable: boolean | null;
  mtb_scale: string | null;
  /** WHY a "no" is a no, in metres: 6 m of steps and 1.6 km of private road
   *  must not read identically. null on mapped relations (no conjunction
   *  ran) and on rideable routes. */
  bike_blocked_m: number | null;
  /** Generation-time measure; OSM relations carry null, not 0. */
  off_road_share: number | null;
  score: number | null;
  start_vertex_id: number | null;
  start_names: string[] | null;
  car_free: boolean | null;
  start_lat: number | null;
  start_lon: number | null;
  pois: PoiRef[];
  /** DRAWN routes only (Phase 12): the ask's ordinal in this conversation,
   *  the destination's kind, the surface distribution, the line itself, the
   *  altitude profile and the surface along the way — all inline, because a
   *  drawn route is in no store to fetch from until it is kept. */
  ordinal?: number;
  destination_kind?: string | null;
  surface?: Record<string, number>;
  geometry?: GeoJSON.LineString;
  profile?: RouteProfile | null;
  spans?: RouteSpan[];
}

/** One stretch of a drawn route in walking order: everything up to `to_m`
 *  metres from the start is this surface, this highway and this grade. The
 *  profile's cumulative `distance_m` indexes the same metres. */
export interface RouteSpan {
  to_m: number;
  surface: string | null;
  highway: string | null;
  sac: string | null;
}

/** The altitude profile as the route document carries it: two parallel
 *  arrays, cumulative metres and heights. */
export interface RouteProfile {
  distance_m: number[];
  elevation_m: number[];
}

/** The expandable card's payload from GET /routes/{id}/detail — what the
 *  route document knows beyond the map shape. */
export interface RouteDetail {
  route_id: string;
  kind: string | null;
  shape: string | null;
  profile: RouteProfile | null;
  /** 'ok' = a true along-route measure; 'approximate' = stitched across the
   *  gaps of a multi-piece route (drawn with a caveat, never as clean truth);
   *  null = no profile at all. */
  profile_quality: 'ok' | 'approximate' | null;
  measures: {
    distance_m: number;
    ascent_m: number | null;
    descent_m: number | null;
    lowest_m: number | null;
    highest_m: number | null;
  };
  continuity: { pieces: number; continuous: boolean };
  surface: { distribution: Record<string, number>; dominant: string | null };
  /** The document's difficulty block whole — both grades, the distribution,
   *  and the RULE that produced the number, which ships with it. */
  difficulty: {
    sac_scale: string | null;
    sac_max: string | null;
    graded_share: number | null;
    distribution?: Record<string, number>;
    rule?: string;
  } | null;
  /** Carried, never filtered on. */
  quality: {
    warnings: string[];
    matched_fraction: number | null;
    edges_without_profile: number;
  } | null;
  places: {
    id: string;
    kind: string;
    name: string | null;
    offset_m: number;
    distance_along_m: number | null;
  }[];
  attribution: string;
}

export interface ChatResults {
  kind: 'trail_search' | 'loop_search' | 'clarify';
  /** Where the card list folds: the prose narrates the first N results, the
   *  rest sit behind "show more". Absent on older stored turns. */
  answered_count?: number;
  /** What the composed plan actually did, in the walker's own words — the
   *  backend's account of the EXECUTED plan, never re-derived here. Absent
   *  when nothing was searched (a clarify turn). */
  reading?: { key: string; value: string }[];
  trails?: Trail[];
  catalogue?: boolean;
  catalogue_release_id?: string;
  catalogue_groups?: { group: number; character: string; outcome: string; eligible_count: number }[];
  ranking_status?: string;
  alternatives?: Loop[];
  no_match_reasons?: string[];
  unavailable_route_ids?: string[];
  /** Routes drawn for this ask. Render on presence, not on `kind`: a
   *  routes+theme turn is still labelled trail_search. */
  loops?: Loop[];
  /** How many routes were drawn ("I found N routes"). Absent when the
   *  turn drew none. */
  total_loops?: number;
  /** Trails counterpart — today the page length, not an estimate (the trail
   *  graph is small); see orchestrator._execute. */
  total_trails?: number;
  clarification?: string;
  suggestions?: string[];
  semantic_unavailable?: boolean;
  /** These routes were DRAWN for this ask, not found. */
  drawn?: boolean;
  /** The judgements the compiler made, in the walker's language — the
   *  assumptions strip ("we read ~3 h as 12–18 km"). */
  assumptions?: string[];
  /** Rejections per stated reason — what the counts-built clarify reads. */
  counts?: Record<string, number>;
  /** Present when nothing fit exactly and the one relaxation rung ran. */
  relaxed?: string;
}

export interface ChatMessage {
  role: 'user' | 'assistant';
  content: string;
  /** The stored assistant row's id — the handle feedback attaches to. */
  messageId?: string;
  results?: ChatResults;
  streaming?: boolean;
  error?: string;
}
