'use client';

import { useState } from 'react';

interface Props {
  /** The graph id of the trail or route — the one identifier the payload
   *  always carries, and what support would ask for. */
  id: string;
  catalogue?: boolean;
  /** The route DOCUMENT's own attribution line — every source with its
   *  licence, joined by the API from provenance.sources. Rendered the moment
   *  the detail arrives; the ODbL constant is only the pre-detail floor. */
  attribution?: string | null;
}

/**
 * Where a route came from, in the UI rather than in the marketing.
 *
 * The two sources are linked by proximity and never merged — that is the
 * product's central data decision, so it is stated on every route, collapsed
 * by default and one click from the answer.
 */
export function Sources({ id, attribution, catalogue = false }: Props) {
  const [open, setOpen] = useState(false);
  // Pre-detail, one source is the honest floor (OpenStreetMap); once the
  // document's attribution arrives it is the truth — Copernicus joined it
  // the day the DEM reached a user-facing number, exactly as the
  // accumulate-obligations rule in data-sources.md promises.
  const count = attribution ? attribution.split(";").length : 1;

  return (
    <div className="sources">
      <button
        type="button"
        className="sources-toggle"
        aria-expanded={open}
        onClick={(event) => {
          event.stopPropagation();
          setOpen(!open);
        }}
      >
        <span>
          {count} {count === 1 ? 'source' : 'sources'}
        </span>
        <span className="sign" aria-hidden="true">
          {open ? '−' : '+'}
        </span>
      </button>

      {open && (
        <div className="sources-body">
          <div className="source-row vv-data">
            <span className="vv-data-key">geometry</span>
            <span className="value">
              {attribution ?? 'OpenStreetMap, ODbL'}
            </span>
          </div>

          <div className="source-row vv-data">
            <span className="vv-data-key">route</span>
            <span className="value">{id}</span>
          </div>

          <div className="source-row vv-data">
            <span className="vv-data-key">link</span>
            <span className="value">
              {catalogue ? 'Prebuilt catalogue route, reviewed before publication' : <>matched by proximity, <span className="never-merged">never merged</span></>}
            </span>
          </div>

          <p className="sources-note vv-body-sm">
            {catalogue ? 'Source dates and catalogue review describe the data available when this route was built.' : 'Conditions are crowd-reported and carry no date. VaiVia does not verify them.'}
          </p>
        </div>
      )}
    </div>
  );
}
