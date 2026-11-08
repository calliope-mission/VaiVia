'use client';

import { useMemo, useState, type KeyboardEvent } from 'react';

import { SAC_ORDER } from '@/lib/difficulty';
import { distance, distanceFigure, elevation, elevationFigure } from '@/lib/format';
import type { LineEntry } from '@/lib/mapTurn';
import {
  type DrawnProfile,
  sharesFromDistribution,
  sharesFromSpans,
} from '@/lib/profile';
import type { Loop, RouteDetail } from '@/lib/types';

import { Icon } from './brand';
import { CardMap } from './CardMap';
import { Feedback } from './Feedback';
import { RouteProfile } from './MapChrome';
import { Sources } from './Sources';

interface Props {
  loop: Loop;
  /** Open in place (owner decision 2026-09-29): the map and the detail
   *  unfold inside the card, and stay until its close button — no layer
   *  over the conversation. */
  expanded?: boolean;
  /** A tap on the body, the name or "+ info" — one gesture — opens the card.
   *  Open, the body is no longer a button: only the close button closes. */
  onOpen?: (loop: Loop) => void;
  onClose?: () => void;
  /** The document detail of a SAVED route, fetched by the parent: undefined
   *  = not asked yet, null = there is none. A drawn route carries its own
   *  profile and spans and needs no detail. */
  detail?: RouteDetail | null;
  /** This card's map line: undefined = not asked yet, 'ok' = drawn,
   *  'missing' = the route is no longer saved (settled), 'error' = the fetch
   *  failed and reopening retries. Said on the card, never a blank map. */
  line?: LineEntry;
  /** Saved state + toggle. Absent when signed out — favorites are account
   *  data, so the mark only exists with an account. */
  favorited?: boolean;
  onToggleFavorite?: (loop: Loop, on: boolean) => void;
  /** The stored turn that offered this route. With both, the open card asks
   *  whether the route was right — the vote is about (this ask, this route).
   *  Absent for a saved route or a still-streaming turn. */
  messageId?: string;
  conversationId?: string;
}

/** sac_scale in words. The scale runs past what a walker should be offered,
 *  so the top band is deliberately blunt. */
const SAC_LABEL: Record<string, string> = {
  hiking: 'T1 hiking',
  mountain_hiking: 'T2 mountain',
  demanding_mountain_hiking: 'T3 demanding',
  alpine_hiking: 'T4 alpine',
  demanding_alpine_hiking: 'T5 alpine',
  difficult_alpine_hiking: 'T6 alpine',
};

/** Both grades draw on the same six squares: T1..T6 for walking, S0..S5 for
 *  riding, filled to the rank. */
const DOTS = 6;

function sacRank(grade: string | null): number {
  return grade ? SAC_ORDER.indexOf(grade) + 1 : 0;
}

export interface Grade {
  /** Squares filled, 0..6. Zero with a code says "unknown", never "easy". */
  rank: number;
  code: string;
  title: string;
}

export function walkGrade(loop: Loop): Grade {
  const rank = sacRank(loop.sac_scale);
  if (rank === 0) {
    return { rank: 0, code: '?', title: 'Walking grade unknown — not graded on enough of its length' };
  }
  return { rank, code: `T${rank}`, title: SAC_LABEL[loop.sac_scale!] ?? `T${rank}` };
}

/** The three-valued bike state — the access conjunction along the walked
 *  sequence, with the WHY in metres when it forbids. `null` is unknown,
 *  which is not yes and must never render as silence. */
export function rideGrade(loop: Loop): Grade {
  if (loop.mtb_rideable === false) {
    const blocked = loop.bike_blocked_m;
    const why =
      blocked != null && blocked > 0
        ? ` · ${distance(blocked)} blocked`
        : '';
    return { rank: 0, code: '✕', title: `Not rideable${why}` };
  }
  if (loop.mtb_scale !== null && loop.mtb_scale !== undefined) {
    const scale = Number(loop.mtb_scale);
    if (Number.isFinite(scale)) {
      return {
        rank: Math.min(DOTS, Math.max(0, scale) + 1),
        code: `S${scale}`,
        title: `Mountain-bike scale S${scale}`,
      };
    }
  }
  if (loop.mtb_rideable === true) {
    return { rank: 0, code: '✓', title: 'Rideable end to end, not graded' };
  }
  return { rank: 0, code: '?', title: 'Bike access unknown — unknown is not yes' };
}

/** The exigent warning: only when the hardest metre exceeds the character
 *  grade — "a T2 walk with a T4 move" must say T4 where the label says T2. */
export function exigentWarning(loop: Loop): string | null {
  const character = sacRank(loop.sac_scale);
  const exigent = sacRank(loop.sac_max);
  if (exigent === 0 || exigent <= character) return null;
  return `T${exigent} move`;
}

/** Where the route starts and ends, in the owner's two shapes (2026-09-29):
 *  start A · end A for a loop, start A · end B for anything that goes
 *  somewhere — usually there and back. Null when not even the start is
 *  named, rather than a label made of dashes. */
export function routeEnds(loop: Loop): string | null {
  const start = loop.start_names?.[0] ?? null;
  const circular = loop.shape === 'loop' || loop.shape === 'circular';
  const goes = loop.shape === 'destination' || loop.shape === 'out_and_back' || loop.shape === 'one_way';
  // A destination route is named "To <place>"; any other name (an OSM
  // relation's) is the route's own, not where it ends.
  const named = loop.name?.startsWith('To ') ? loop.name.slice(3) : null;
  const end = circular ? start : goes ? (loop.destination_name ?? named) : null;
  if (!start && !end) return null;
  if (!end) return `start ${start}`;
  return `start ${start ?? '—'} · end ${end}`;
}

function GradeMark({ label, grade }: { label: string; grade: Grade }) {
  return (
    <span className="grade" title={grade.title}>
      <span className="vv-label">{label}</span>
      <span className="grade-dots" aria-hidden="true">
        {Array.from({ length: DOTS }, (_, i) => (
          <i key={i} className={i < grade.rank ? 'on' : undefined} />
        ))}
      </span>
      <span className="grade-code vv-body-sm">{grade.code}</span>
    </span>
  );
}

export function LoopCard({
  loop,
  expanded = false,
  onOpen,
  onClose,
  detail,
  line,
  favorited = false,
  onToggleFavorite,
  messageId,
  conversationId,
}: Props) {
  // Closed, the whole card opens it; open, nothing but the close button acts.
  const opener = !expanded && onOpen ? () => onOpen(loop) : undefined;
  const openByKey = opener
    ? (event: KeyboardEvent) => {
        // The card's own keys only, never a descendant's: Enter on the toggle
        // and a space typed into the feedback field both bubble to here.
        if (event.target !== event.currentTarget) return;
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          opener();
        }
      }
    : undefined;
  const length = distanceFigure(loop.distance_m);
  const climb = elevationFigure(loop.ascent_m);
  // Destination routes carry their destination's name; OSM relations their
  // own. The rest genuinely have no name, so show what the route IS rather
  // than an id or a made-up label.
  const heading =
    loop.name ??
    (loop.ref ? `Trail ${loop.ref}` : `${distance(loop.distance_m)} ${loop.activity} loop`);
  const warning = exigentWarning(loop);
  const ends = routeEnds(loop);
  const status = line?.status;

  return (
    <div
      role={opener ? 'button' : undefined}
      tabIndex={opener ? 0 : undefined}
      className="route-card"
      data-route-id={loop.id}
      data-open={expanded || undefined}
      onClick={opener}
      onKeyDown={openByKey}
    >
      <div className="route-kind-row">
        <span className="route-kind-lead">
          {expanded && onClose && (
            <button
              type="button"
              className="card-close"
              aria-label="Close"
              title="Close"
              onClick={(event) => {
                event.stopPropagation();
                onClose();
              }}
            >
              ✕
            </button>
          )}
          {ends && <span className="route-kind vv-label">{ends}</span>}
        </span>
        <span className="route-marks">
          {loop.car_free && (
            <span
              className="train"
              role="img"
              aria-label={loop.kind === 'catalogue' ? 'Public transport verified' : 'Reachable by train'}
              title={loop.kind === 'catalogue' ? 'Public transport walking access and service verified' : 'Reachable by train — the start is a station or a bus stop'}
            >
              <Icon name="station" />
            </span>
          )}
          {onToggleFavorite && (
            <button
              type="button"
              className="save-toggle"
              aria-pressed={favorited}
              aria-label={favorited ? 'Remove from saved routes' : 'Save this route'}
              title={favorited ? 'Remove from saved routes' : 'Save this route'}
              onClick={(event) => {
                event.stopPropagation();
                onToggleFavorite(loop, !favorited);
              }}
            >
              <Icon name="saved" />
            </button>
          )}
        </span>
      </div>

      {loop.availability === 'closed' && <p className="detail-note vv-body-sm">Operator status: route closed. Choose another outing.</p>}
      {loop.match_status === 'alternative' && (
        <div className="detail-block" aria-label="Alternative route differences">
          <span className="vv-label">Alternative — does not meet all constraints</span>
          {loop.differences?.map((difference) => <p className="detail-note vv-body-sm" key={difference}>{difference}</p>)}
        </div>
      )}
      {loop.catalogue_group !== undefined && <p className="fact vv-body-sm">Outing {loop.catalogue_group} · {loop.character?.replaceAll('_', ' ')}</p>}
      {loop.estimated_minutes !== undefined && (
        <p className="fact vv-body-sm">Estimated moving time: {loop.estimated_minutes_range && loop.estimated_minutes_range[0] !== loop.estimated_minutes_range[1] ? `${Math.round(loop.estimated_minutes_range[0])}–${Math.round(loop.estimated_minutes_range[1])}` : Math.round(loop.estimated_minutes)} min
          {' · '}{loop.duration_basis?.replaceAll('_', ' ')}
        </p>
      )}
      {status === 'missing' && (
        <p className="line-note vv-body-sm">{loop.kind === 'catalogue' ? 'No map line — this route version is unavailable.' : 'No map line — this route is no longer saved.'}</p>
      )}
      {status === 'error' && (
        <p className="line-note line-note-retry vv-body-sm">
          Map line unavailable — close and reopen the card to retry.
        </p>
      )}

      {/* Line 1: what it is and how big — name, distance, ascent. */}
      <div className="route-line1">
        <h3 className="route-name vv-title">{heading}</h3>
        <span className="route-figure vv-figure vv-figure-key">
          {length.value}
          <i className="unit vv-label">{length.unit}</i>
        </span>
        {climb && (
          <span className="route-figure vv-figure">
            {climb.value}
            <i className="unit vv-label">{climb.unit}</i>
          </span>
        )}
      </div>

      {/* Line 2: how it will treat you — the walking and riding grades as
          marks, the exigent warning, and the way to the profile. */}
      <div className="route-line2">
        <GradeMark label="walk" grade={walkGrade(loop)} />
        {warning && (
          <span
            className="exigent vv-label"
            title="The hardest metre walked exceeds the route's character grade — what you must be able to handle, whatever the label says."
          >
            ⚠ {warning}
          </span>
        )}
        <GradeMark label="ride" grade={rideGrade(loop)} />
        {opener && (
          <button
            type="button"
            className="detail-toggle"
            aria-expanded={false}
            onClick={(event) => {
              event.stopPropagation();
              opener();
            }}
          >
            <span>info</span>
            <span className="sign" aria-hidden="true">
              +
            </span>
          </button>
        )}
      </div>

      {expanded && (
        <LoopDetail
          loop={loop}
          line={line}
          detail={detail}
          messageId={messageId}
          conversationId={conversationId}
        />
      )}
    </div>
  );
}

/** The open half, in place: the route's own map, the profile with the ground
 *  under it, the figures, both grades in one line, where it starts, the
 *  quality notes carried (never filtered), the attribution — and the thumbs,
 *  because opening a route is where it is actually judged. */
function LoopDetail({
  loop,
  line,
  detail,
  messageId,
  conversationId,
}: {
  loop: Loop;
  line?: LineEntry;
  detail?: RouteDetail | null;
  messageId?: string;
  conversationId?: string;
}) {
  const [showReturn, setShowReturn] = useState(false);
  const returnOption = loop.return_options?.[0];
  const displayedLine: LineEntry | undefined = showReturn && returnOption
    ? { status: 'ok', feature: { type: 'Feature', properties: { route_id: loop.id, leg: 'return' }, geometry: returnOption.geometry } }
    : line;
  // Memoised so the profile is not rebuilt on every streamed word.
  const profile = useMemo((): DrawnProfile | null => {
    const series = showReturn && returnOption ? returnOption.profile : loop.profile ?? detail?.profile ?? null;
    return series && series.distance_m.length >= 2
      ? {
          series,
          spans: showReturn ? undefined : loop.spans,
          shares: showReturn && returnOption ? sharesFromDistribution(returnOption.surface ?? {}) : loop.spans
            ? sharesFromSpans(loop.spans)
            : sharesFromDistribution(loop.surface ?? detail?.surface?.distribution ?? {}),
          quality: showReturn && returnOption ? 'ok' : loop.profile ? 'ok' : (detail?.profile_quality ?? null),
        }
      : null;
  }, [loop, detail, showReturn, returnOption]);
  // A saved route's profile is still on its way while the detail is; a drawn
  // route never fetches one, so it can only be there or honestly absent.
  const fetching = loop.profile === undefined && detail === undefined;

  const displayed = showReturn && returnOption ? {
    ...loop, ...returnOption.measures,
    descent_m: returnOption.measures.descent_m ?? null,
    lowest_m: returnOption.profile ? Math.min(...returnOption.profile.elevation_m) : null,
    highest_m: returnOption.profile ? Math.max(...returnOption.profile.elevation_m) : null,
    sac_scale: returnOption.difficulty?.sac_scale ?? null,
    sac_max: returnOption.difficulty?.sac_max ?? null,
    graded_share: returnOption.difficulty?.graded_share ?? null,
    mtb_rideable: null, mtb_scale: null,
  } : loop;
  const up = elevation(displayed.ascent_m);
  const down = elevation(displayed.descent_m);
  const figures: { label: string; value: string }[] = [];
  if (up) figures.push({ label: 'up', value: up });
  if (down) figures.push({ label: 'down', value: down });
  if (displayed.highest_m !== null && displayed.lowest_m !== null) {
    figures.push({
      label: 'heights',
      value: `${Math.round(displayed.lowest_m)}–${Math.round(displayed.highest_m)} m`,
    });
  }

  const walk = walkGrade(displayed);
  const ride = rideGrade(displayed);
  const warning = exigentWarning(displayed);
  const gradedShare = displayed.graded_share ?? (showReturn ? null : detail?.difficulty?.graded_share) ?? null;
  const walkWords = displayed.sac_scale
    ? ` ${(SAC_LABEL[displayed.sac_scale] ?? '').split(' ').slice(1).join(' ')}`
    : '';
  const rideWords =
    ride.code === '✕'
      ? ride.title.toLowerCase()
      : ride.code === '✓'
        ? 'rideable'
        : ride.code === '?'
          ? 'unknown'
          : ride.code;
  const startName = loop.start_names?.[0] ?? null;
  const warnings = detail?.quality?.warnings ?? [];

  return (
    <div className="route-detail">
      {/* The map's own gestures stay on the map: a pan must not bubble up
          to the card. */}
      <div onClick={(event) => event.stopPropagation()}>
        <CardMap routeId={loop.id} line={displayedLine} />
      </div>
      {profile ? (
        <RouteProfile profile={profile} />
      ) : fetching ? (
        <p className="detail-note vv-body-sm">Fetching the altitude profile…</p>
      ) : (
        <p className="detail-note vv-body-sm">
          No altitude profile for this route — absent is not zero.
        </p>
      )}

      {loop.venue && (
        <div className="detail-block">
          <span className="vv-label">{loop.venue.name ?? 'Destination venue'}</span>
          <p className="fact vv-body-sm">{loop.venue.tags.opening_hours
            ? `Listed opening hours: ${loop.venue.tags.opening_hours}`
            : 'Opening hours unknown — check before you go'}</p>
        </div>
      )}
      {returnOption && (
        <div className="detail-block">
          <span className="vv-label">Separate return option</span>
          <p className="fact vv-body-sm">{distance(returnOption.measures.distance_m)} · estimated moving time {Math.round(returnOption.estimated_minutes)} min</p>
          <button type="button" className="detail-toggle" onClick={() => setShowReturn((v) => !v)}>
            {showReturn ? 'Show outbound route' : 'Show return route'}
          </button>
          <p className="detail-note vv-body-sm">Map and profile: {showReturn ? 'return to start' : 'outbound route'}. Return is excluded from the outbound estimate.</p>
        </div>
      )}
      {showReturn && <span className="vv-label">Return leg metrics</span>}
      {figures.length > 0 && (
        <div className="detail-figures">
          {figures.map((item) => (
            <div key={item.label} className="detail-figure">
              <span className="vv-label">{item.label}</span>
              <span className="vv-data">{item.value}</span>
            </div>
          ))}
        </div>
      )}

      <p className="fact vv-body-sm">
        walk {walk.code}
        {walkWords}
        {warning ? `, hardest ${warning}` : ''}
        {gradedShare !== null ? ` · graded on ${Math.round(gradedShare * 100)}%` : ''}
        {' · ride '}
        {rideWords}
      </p>

      {startName && (
        <p className="fact vv-body-sm">
          {showReturn ? 'Returns to' : 'Starts at'} {startName}
          {loop.car_free && loop.kind !== 'catalogue' ? ' · reachable by train' : ''}
        </p>
      )}

      {loop.transport_status && <p className="fact vv-body-sm">{loop.transport_status}</p>}
      {loop.continuous === false && loop.pieces !== null && (
        <p className="detail-note vv-body-sm">
          Mapped in {loop.pieces} pieces — the route exists, our network has
          gaps in it.
        </p>
      )}

      {warnings.length > 0 && (
        <div className="detail-block">
          <span className="vv-label vv-label-hazard">Quality notes</span>
          {warnings.map((warning) => (
            <p key={warning} className="detail-note vv-body-sm">
              {warning}
            </p>
          ))}
        </div>
      )}

      <Sources id={loop.id} attribution={detail?.attribution} catalogue={loop.kind === 'catalogue'} />

      {/* The card body may be a button, so every click and every typed
          character in here has to stop at the detail. */}
      {messageId && conversationId && (
        <div onClick={(event) => event.stopPropagation()}>
          {/* Keyed on the turn: the map panel's card is keyed by route id, so
              the SAME route offered by two answers reuses this instance — and
              a vote would carry over to a turn nobody judged. */}
          <Feedback
            key={messageId}
            messageId={messageId}
            conversationId={conversationId}
            routeId={loop.id}
          />
        </div>
      )}
    </div>
  );
}
