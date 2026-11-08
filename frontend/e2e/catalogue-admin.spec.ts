/** Local admin DOM/map checks. All candidate responses are synthetic; no writes. */
import { expect, test } from '@playwright/test';

const geometry = { type: 'LineString', coordinates: [[9.66,45.73],[9.67,45.735]] };
const profile = { distance_m: [0,1000], elevation_m: [300,320] };
const candidate = {
  route_id: 'fictional-admin-only', version: 1, content_hash: 'fictional-hash',
  start_id: 'maresana', creation_character: 'nature_to_restaurant', physical_length_m: 1000,
  facts: { retrace_share: 0 },
  document: { identity: { name: 'Fictional admin test' }, geometry, profile,
    measures: { distance_m: 1000, ascent_m: 20 }, surface: { gravel: 1 }, provenance: { sources: ['Synthetic browser fixture only'] },
    catalogue: { return_options: [{ geometry: { ...geometry, coordinates: [...geometry.coordinates].reverse() }, profile: { distance_m: [0,1000], elevation_m: [320,300] } }] } },
  segments: [
    { segment_hash: 'fictional-outbound', snapshot: { leg_role: 'outbound', tags: { surface: 'gravel' }, geometry } },
    { segment_hash: 'fictional-return', snapshot: { leg_role: 'return', tags: { surface: 'gravel' }, geometry: { ...geometry, coordinates: [...geometry.coordinates].reverse() } } },
  ],
  assessments: [{ assessment_id: 'fictional-assessment', character_id: 'nature_to_restaurant', character_version: 'fictional-version', review_status: 'needs_review', result: 'incompatible',
    body: { assessment_hash: 'fictional-assessment-hash', rules: [
      { rule_id: 'return.exposure', scope: 'return', op: 'equals', limit: false, measured: true, status: 'fail', unit: null, margin: null,
        evidence: { source: 'Synthetic test only' }, segment_ids: ['fictional-return'], intervals: [[0,1000]] },
      { rule_id: 'outbound.surface', scope: 'outbound_only', op: 'max', limit: .2, measured: .1, status: 'pass', unit: 'fraction', margin: .1,
        evidence: { source: 'Synthetic test only' }, segment_ids: ['fictional-outbound'], intervals: [[0,1000]] },
    ] } }],
};

test('failed character cannot be approved; return rule selects its map and profile', async ({page}) => {
  test.skip(process.env.CATALOGUE_ADMIN_BROWSER !== '1', 'explicit loopback admin fixture test required');
  const target = process.env.CATALOGUE_ADMIN_URL ?? 'http://127.0.0.1:59336';
  expect(['localhost','127.0.0.1']).toContain(new URL(target).hostname);
  const errors: string[] = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.route('**/api/candidates?**', route => route.fulfill({json: {candidates: [candidate]}}));
  await page.route('**/api/**', async route => {
    if (route.request().method() !== 'GET') throw new Error('Browser fixture may not change database state');
    await route.fallback();
  });
  await page.goto(target);
  const card = page.locator('#routes article').filter({hasText: 'Fictional admin test'});
  await expect(card).toBeVisible();
  await card.getByText('nature_to_restaurant \u00b7 needs_review', {exact: true}).click();
  await expect(card.getByRole('button', {name: 'approved', exact: true})).toBeDisabled();
  await card.getByRole('cell', {name: 'return.exposure / fictional-', exact: false}).click();
  await expect(card.locator('.maplibregl-canvas')).toBeVisible();
  await expect(card.locator('select').first()).toHaveValue('return');
  await expect(card.locator('.profile polyline')).toHaveAttribute('points', '0,10 800,110');
  await expect(card.locator('.profile .selection')).toHaveCount(1);
  await expect(card.locator('.maplibregl-ctrl-attrib')).toContainText('OpenStreetMap');
  expect(errors).toEqual([]);
});
