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
  const assessment=card.locator('details').filter({has:page.getByText('nature_to_restaurant \u00b7 needs_review',{exact:true})}).last();
  if(!await assessment.evaluate(node=>(node as HTMLDetailsElement).open))await assessment.locator('summary').first().click();
  await expect(card.getByRole('button', {name: 'approved', exact: true})).toBeDisabled();
  await card.getByRole('cell', {name: 'return.exposure / fictional-', exact: false}).click();
  await expect(card.locator('.maplibregl-canvas')).toBeVisible();
  await expect(card.locator('select').first()).toHaveValue('return');
  await expect(card.locator('.profile polyline')).toHaveAttribute('points', '0,10 800,110');
  await expect(card.locator('.profile .selection')).toHaveCount(1);
  await expect(card.locator('.maplibregl-ctrl-attrib')).toContainText('OpenStreetMap');
  expect(errors).toEqual([]);
});


async function setupFixture(page:import('@playwright/test').Page,request:import('@playwright/test').APIRequestContext) {
  const target=process.env.CATALOGUE_ADMIN_URL??'http://127.0.0.1:59336';
  expect(['localhost','127.0.0.1']).toContain(new URL(target).hostname);
  const presets=await(await request.get(target+'/api/presets')).json();
  const report=await(await request.get(target+'/api/feasibility')).json();
  const coverage=await(await request.get(target+'/api/coverage')).json();
  coverage.starts.forEach((s:{review_status:string})=>{s.review_status='approved'});
  coverage.cells.forEach((c:any)=>{c.approved=0;c.candidates=0;c.status='not_generated';c.start_status='approved'});
  report.review_status='needs_review';delete report.approval;
  if(report.family_context)report.family_context={...report.family_context,status:'ready',green_km_lower:1,unknown_context_km:0};
  const state={presets,report,coverage,rejectNext:false,nextPresets:null as typeof presets|null,writes:[] as {path:string;body:any}[]};
  await page.route('**/api/**',async route=>{
    const path=new URL(route.request().url()).pathname;
    if(route.request().method()==='GET') {
      const values:Record<string,unknown>={'/api/presets':state.presets,'/api/feasibility':state.report,'/api/coverage':state.coverage,'/api/start-proposals':{starts:[]},'/api/candidates':{candidates:[]}};
      if(path in values)return route.fulfill({json:values[path]});
      return route.fallback();
    }
    const body=route.request().postDataJSON();state.writes.push({path,body});
    if(path==='/api/feasibility-decisions') {
      if(state.rejectNext){state.rejectNext=false;return route.fulfill({status:409,json:{detail:'stale feasibility report: refresh and inspect the current report'}})}
      state.report.review_status='approved';state.report.approval={...body};
      return route.fulfill({json:{...body,reviewed:true,generated:false}});
    }
    if(path==='/api/presets/preview') {
      const registry=structuredClone(state.presets.registry);
      const changes=body.changes.map((c:any)=>{let value=registry;for(const key of c.path.slice(0,-1))value=value[key];const before=value[c.path.at(-1)];value[c.path.at(-1)]=c.value;return {...c,before,after:c.value}});
      const fields=state.presets.fields.map((f:any)=>{let value=registry;for(const key of f.path)value=value[key];return {...f,value}});
      state.nextPresets={...state.presets,registry,fields,content_hash:'a'.repeat(64)};
      return route.fulfill({json:{content_hash:state.nextPresets.content_hash,changes,affected_characters:['family_1h'],feasibility_review_required:true}});
    }
    if(path==='/api/presets'&&state.nextPresets) {
      expect(body.preview_hash).toBe(state.nextPresets.content_hash);
      state.presets=state.nextPresets;state.report.review_status='needs_review';delete state.report.approval;
      state.report.registry_hash=state.presets.content_hash;
      state.report.cells.forEach((c:any)=>{c.duration_minutes=state.presets.registry.characters[c.character_id].duration_minutes});
      return route.fulfill({json:{saved:true,generated:false,published:false}});
    }
    throw new Error('Unexpected browser write: '+path);
  });
  await page.goto(target);await expect(page.locator('#feasibility-approve')).toBeVisible();return state;
}

test.describe('Setup review workflow',()=>{
  test.skip(process.env.CATALOGUE_ADMIN_BROWSER!=='1','explicit loopback fixture test required');
  test('saved starts are separate from route coverage; feasibility approval persists on reload',async({page,request})=>{
    const state=await setupFixture(page,request);
    await expect(page.locator('#start-review-status')).toContainText('12/12 start reviews saved');
    await expect(page.locator('#coverage')).toContainText('No routes generated yet');
    await page.locator('#feasibility-approve').click();
    await expect(page.locator('#feasibility-notice')).toContainText('Enter your reviewer name');expect(state.writes).toHaveLength(0);
    await page.locator('#reviewer').fill('Browser fixture reviewer');await page.locator('#feasibility-approve').click();
    await expect(page.locator('#feasibility-notice')).toContainText('Feasibility approval saved');await page.reload();
    await expect(page.locator('#feasibility-notice')).toContainText('Approval saved by Browser fixture reviewer');
    await expect(page.locator('#feasibility-approve')).toBeDisabled();
  });
  test('a stale report error appears beside the button and can be refreshed',async({page,request})=>{
    const state=await setupFixture(page,request);state.rejectNext=true;
    await page.locator('#reviewer').fill('Browser fixture reviewer');await page.locator('#feasibility-approve').click();
    await expect(page.locator('#feasibility-notice')).toContainText('stale feasibility report');
    await page.locator('#feasibility-load').click();await expect(page.locator('#feasibility-notice')).toContainText('not been approved');
    await page.locator('#feasibility-approve').click();await expect(page.locator('#feasibility-notice')).toContainText('Feasibility approval saved');
  });
  test('presets require preview and explicit save; unsaved edits block feasibility approval',async({page,request})=>{
    const state=await setupFixture(page,request);
    const group=page.locator('#presets > details').filter({hasText:'family_1h'}).first();
    const maximum=group.getByLabel('Maximum estimated time (min)',{exact:true});const next=state.presets.registry.characters.family_1h.duration_minutes[1]+5;
    await maximum.fill(String(next));await expect(page.locator('#preset-save')).toBeDisabled();await expect(page.locator('#feasibility-approve')).toBeDisabled();
    await page.locator('#preset-preview-button').click();await expect(page.locator('#preset-preview')).toContainText(next+' min');
    await page.locator('#reviewer').fill('Browser fixture reviewer');await page.locator('#preset-note').fill('Fixture only; all writes intercepted.');
    await page.locator('#preset-save').click();await expect(page.locator('#preset-notice')).toContainText('Preset changes saved');
    await expect(page.locator('#feasibility-approve')).toBeEnabled();expect(state.writes.filter(w=>w.path==='/api/presets')).toHaveLength(1);
    await expect(group.getByLabel('Maximum estimated time (min)',{exact:true})).toHaveValue(String(next));
  });
  test('distance and gradient controls submit metres and fractional shares',async({page,request})=>{
    const state=await setupFixture(page,request);
    const group=page.locator('#presets > details').filter({hasText:'family_1h'}).first();
    await group.getByLabel('Maximum distance (km)',{exact:true}).fill('2.5');
    await group.getByLabel('Maximum gradient over 50 m (%)',{exact:true}).fill('12');
    await page.locator('#preset-preview-button').click();
    await expect(page.locator('#preset-preview')).toContainText('2.5 km');
    const changes=state.writes.find(w=>w.path==='/api/presets/preview')!.body.changes;
    expect(changes.some((c:any)=>c.value===2500)).toBe(true);
    expect(changes.some((c:any)=>c.value===.12)).toBe(true);
    expect(state.writes.some(w=>w.path==='/api/presets')).toBe(false);
  });

});


test('candidate pagination fetches the next page and appends it', async ({page}) => {
  test.skip(process.env.CATALOGUE_ADMIN_BROWSER !== '1', 'explicit loopback fixture test required');
  const target = process.env.CATALOGUE_ADMIN_URL ?? 'http://127.0.0.1:59336';
  expect(['localhost','127.0.0.1']).toContain(new URL(target).hostname);
  const offsets:number[]=[];
  await page.route('**/api/**', route => {
    if(route.request().method()!=='GET') throw new Error('Pagination fixture may not change database state');
    return route.fallback();
  });
  await page.route('**/api/candidates?**', route => {
    const offset=Number(new URL(route.request().url()).searchParams.get('offset')||0);offsets.push(offset);
    const candidates=Array.from({length:offset===0?20:1},(_,i)=>({...candidate,route_id:'fictional-page-'+(offset+i),document:{...candidate.document,identity:{name:'Fictional page '+(offset+i)}}}));
    return route.fulfill({json:{candidates,has_more:offset===0,next_offset:offset===0?20:null}});
  });
  await page.goto(target);
  await expect(page.locator('#routes > article')).toHaveCount(20);
  await page.getByRole('button',{name:'Load next 20 candidates'}).click();
  await expect(page.locator('#routes > article')).toHaveCount(21);
  await expect(page.getByRole('button',{name:'Load next 20 candidates'})).toHaveCount(0);
  expect(offsets).toEqual([0,20]);
});


test('family filter shows countryside metrics and only the selected assessment expanded',async({page})=>{
  test.skip(process.env.CATALOGUE_ADMIN_BROWSER!=='1','explicit loopback fixture test required');
  const target=process.env.CATALOGUE_ADMIN_URL??'http://127.0.0.1:59336';
  expect(['localhost','127.0.0.1']).toContain(new URL(target).hostname);
  const family={...candidate,creation_character:'family_1h',facts:{...candidate.facts,nature_share_lower:.85,street_share_upper:.1,street_length_upper_m:240},document:{...candidate.document,shape:'loop',identity:{name:'Fictional countryside family walk'}},assessments:[
    {...candidate.assessments[0],character_id:'bike_1h'},
    {...candidate.assessments[0],character_id:'family_1h',result:'evidence_needed',body:{...candidate.assessments[0].body,result:'evidence_needed',rules:[{...candidate.assessments[0].body.rules[0],status:'unknown',rule_id:'family.exposure',measured:null}]}}
  ]};
  const errors:string[]=[];page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/api/**',route=>{if(route.request().method()!=='GET')throw Error('Family filter fixture blocks writes');return route.fallback()});
  await page.route('**/api/candidates?**',route=>{
    const params=new URL(route.request().url()).searchParams;
    return route.fulfill({json:{candidates:params.get('character')==='family_1h'&&params.get('queue')==='evidence_needed'?[family]:[],has_more:false,next_offset:null}});
  });
  await page.goto(target);await expect(page.locator('#character option[value=family_1h]')).toHaveCount(1);
  await page.locator('#character').selectOption('family_1h');await page.locator('#queue').selectOption('evidence_needed');
  const card=page.locator('#routes > article').first();await expect(card).toBeVisible();
  await expect(page.locator('#candidate-status')).toContainText('family_1h · Evidence needed: 1 candidates shown');
  await expect(card.locator('.countryside-summary')).toContainText('Green space ≥ 85.0%; street walking ≤ 240 m (10.0%)');
  await expect(card.getByText('family_1h · needs_review',{exact:true})).toBeVisible();
  await expect(card.getByText('bike_1h · needs_review',{exact:true})).toBeHidden();
  await expect(card.getByRole('button',{name:'approved',exact:true})).toBeDisabled();
  await expect(page.getByRole('button',{name:'Export decisions from this tab'})).toBeDisabled();
  expect(errors).toEqual([]);
});


test('missing countryside context explains why feasibility approval is disabled',async({page,request})=>{
  test.skip(process.env.CATALOGUE_ADMIN_BROWSER!=='1','explicit loopback fixture test required');
  const state=await setupFixture(page,request);
  state.report.family_context={status:'missing',reason:'Synthetic missing context'};
  await page.reload();
  await expect(page.locator('#feasibility-approve')).toBeDisabled();
  await expect(page.locator('#feasibility-help')).toContainText('Prepare the current countryside context');
  expect(state.writes).toHaveLength(0);
});
