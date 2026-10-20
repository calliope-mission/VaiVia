'use client';

import { useState } from 'react';

import {
  distanceFigure,
  durationFigure,
  elevation,
  elevationFigure,
  poiLabel,
} from '@/lib/format';
import type { Trail } from '@/lib/types';

import { Icon, poiIcon } from './brand';
import { Hazard } from './Hazard';
import { Sources } from './Sources';

interface Props {
  trail: Trail;
}

export function TrailCard({ trail }: Props) {
  // Same expand idiom as Sources: per-card state. A trail's expanded half
  // shows only what its row already carries — no second fetch.
  const [open, setOpen] = useState(false);
  const length = distanceFigure(trail.total_distance_m);
  const climb = elevationFigure(trail.elevation_gain_m);
  const time = durationFigure(trail);

  return (
    <div className="route-card">
      {/* The kind label keeps trails distinguishable from drawn routes
          when one answer holds both (owner rule 2026-08-21). */}
      <span className="route-kind vv-label">Named trail</span>
      <h3 className="route-name vv-title">{trail.name}</h3>

      {/* Numbers lead, units follow. The first figure in the set is the lime
          one; everything after it is --vv-text. */}
      <div className="figures">
        <div className="figure">
          <span className="vv-figure vv-figure-key">{length.value}</span>
          <span className="unit vv-label">{length.unit}</span>
        </div>
        {climb && (
          <div className="figure">
            <span className="vv-figure">{climb.value}</span>
            <span className="unit vv-label">{climb.unit}</span>
          </div>
        )}
        {time && (
          <div className="figure">
            <span className="vv-figure">{time.value}</span>
            <span className="unit vv-label">{time.unit}</span>
          </div>
        )}
        <div className="figure grade">
          <span className="vv-subtitle">{trail.difficulty}</span>
          <span className="unit vv-label">grade</span>
        </div>
      </div>

      <button
        type="button"
        className="detail-toggle"
        aria-expanded={open}
        onClick={(event) => {
          event.stopPropagation();
          setOpen(!open);
        }}
      >
        <span>{open ? 'Less' : 'See more'}</span>
        <span className="sign" aria-hidden="true">
          {open ? '−' : '+'}
        </span>
      </button>

      {open && (
        <div className="route-detail">
          {trail.pois.length > 0 && (
            <div className="key-facts">
              <div>
                <span className="vv-label">Along the way</span>
                <div className="poi-list">
                  {trail.pois.slice(0, 4).map((poi, index) => {
                    const icon = poiIcon(poi.type);
                    return (
                      <span className="poi vv-body-sm" key={`${poi.type}-${index}`}>
                        {icon && <Icon name={icon} />}
                        {poi.name ?? poiLabel(poi.type)}
                      </span>
                    );
                  })}
                </div>
              </div>
              {trail.best_seasons.length > 0 && (
                <div>
                  <span className="vv-label">Best seasons</span>
                  <p className="fact vv-body-sm">{trail.best_seasons.join(', ')}</p>
                </div>
              )}
            </div>
          )}

          {trail.difficulty_notes && (
            <p className="route-note vv-body">{trail.difficulty_notes}</p>
          )}

          {trail.landscape_description && (
            <p className="detail-note vv-body-sm">{trail.landscape_description}</p>
          )}
          {trail.pois.length > 4 && (
            <div className="detail-pois">
              <span className="vv-label">Everything it passes</span>
              <div className="poi-list">
                {trail.pois.map((poi, index) => (
                  <span className="poi vv-body-sm" key={`all-${poi.type}-${index}`}>
                    {poi.name ?? poiLabel(poi.type)}
                  </span>
                ))}
              </div>
            </div>
          )}
          {trail.elevation_loss_m !== null && (
            <div className="detail-figures">
              <div className="detail-figure">
                <span className="vv-label">down</span>
                <span className="vv-data">{elevation(trail.elevation_loss_m)}</span>
              </div>
            </div>
          )}
          <Hazard hazards={trail.seasonal_hazards} />
        </div>
      )}

      <Sources id={trail.id} />
    </div>
  );
}
