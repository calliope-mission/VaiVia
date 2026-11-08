'use client';

import { useEffect, useState } from 'react';

import { fetchFavorites, type FavoritesList } from '@/lib/api';
import { closeCard, openCard } from '@/lib/openCards';
import type { Loop } from '@/lib/types';
import { useRouteDetails } from '@/lib/useRouteDetails';
import { routeCacheKey } from '@/lib/mapTurn';
import { useRouteLines } from '@/lib/useRouteLines';

import { LoopCard } from './LoopCard';

interface Props {
  /** What the page already fetched, so opening this view shows the list at
   *  once instead of loading the identical rows a second time. */
  initial?: FavoritesList | null;
  /** A revalidated list, handed back so the page's id set follows it. */
  onLoaded?: (list: FavoritesList) => void;
  /** The page-level saved set, so a toggle here and a toggle on a chat card
   *  are the same state. */
  favorites: Set<string>;
  onToggleFavorite: (loop: Loop, on: boolean) => void;
}

/**
 * The saved-routes view: the chat column showing the favorites list instead
 * of a transcript. The rows come hydrated from the backend in one round trip
 * (the same shape a search returns), so these are the same cards — opened
 * in place with their own map, profile and all. An id whose route left the catalogue is named,
 * never silently dropped: the catalogue is replaced wholesale per export and
 * only the geometry-derived id persists.
 */
export function FavoritesView({
  initial,
  onLoaded,
  favorites,
  onToggleFavorite,
}: Props) {
  // undefined = loading, null = failed.
  const [list, setList] = useState<FavoritesList | null | undefined>(initial);
  // Cards open in place, as in the chat: at most three, oldest closes first.
  const [openIds, setOpenIds] = useState<string[]>([]);
  // The same line and detail loading the chat cards use, guards included.
  const lines = useRouteLines();
  const routeDetails = useRouteDetails();

  // Follow the page's list when it changes under us. `initial` was read once,
  // at mount, so a list the page refreshed after this view was already open
  // could not reach it — and that is exactly the case that matters: a save
  // still in flight when the view opened, whose row only exists once the
  // write lands.
  useEffect(() => {
    if (initial) setList(initial);
  }, [initial]);

  useEffect(() => {
    let cancelled = false;
    // Still revalidated on open — the saved list can have changed elsewhere —
    // but the rows above are already on screen while that happens.
    fetchFavorites()
      .then((fresh) => {
        if (cancelled) return;
        setList(fresh);
        onLoaded?.(fresh);
      })
      .catch(() => {
        if (!cancelled) setList((current) => current ?? null);
      });
    return () => {
      cancelled = true;
    };
    // Deliberately once, on open: revalidation is tied to the view appearing,
    // and onLoaded in the deps would re-fetch every parent render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function open(loop: Loop) {
    setOpenIds((current) => openCard(current, loop.id));
    void lines.ensure(loop);
    void routeDetails.load(loop.id, loop.version, loop.geometry_character);
  }

  // Unsaving from this view keeps the card until the list is reopened — an
  // accidental tap stays undoable — but the toggle state follows the set.
  const routes = list?.routes ?? [];

  return (
    <section className="chat favorites-view" aria-label="Saved routes">
      <div className="messages">
        <div className="turn turn-assistant">
          <span className="turn-label vv-label">Saved routes</span>
          <p className="vv-body">
            {list === undefined
              ? 'Loading…'
              : list === null
                ? 'Could not load your saved routes. Is the gateway running?'
                : routes.length === 0
                  ? 'Nothing saved yet — the bookmark on any route card saves it here.'
                  : `${routes.length} saved.`}
          </p>
        </div>

        {routes.map((loop) => (
          <LoopCard
            key={loop.id}
            loop={loop}
            expanded={openIds.includes(loop.id)}
            onOpen={open}
            onClose={() => setOpenIds((current) => closeCard(current, loop.id))}
            line={lines.lines[routeCacheKey(loop)]}
            detail={routeDetails.details[routeCacheKey(loop)]}
            favorited={favorites.has(loop.id)}
            onToggleFavorite={onToggleFavorite}
          />
        ))}

        {list && list.missing.length > 0 && (
          <div className="turn turn-assistant">
            <p className="vv-body-sm">
              {list.missing.length === 1
                ? 'One saved route is'
                : `${list.missing.length} saved routes are`}{' '}
              no longer available — kept here so nothing disappears silently.
            </p>
          </div>
        )}
      </div>
    </section>
  );
}
