/** Offline browser contract: production export + real MapLibre + mocked auth/SSE. */
import { expect, test } from '@playwright/test';

const RID = 'pc1-' + 'a'.repeat(24);
const user = { id:'11111111-1111-4111-8111-111111111111',email:'fixture@example.test',aud:'authenticated',role:'authenticated' };
const encode = (v:object) => Buffer.from(JSON.stringify(v)).toString('base64url');
const token = encode({alg:'HS256',typ:'JWT'})+'.'+encode({sub:user.id,aud:'authenticated',role:'authenticated',exp:Math.floor(Date.now()/1000)+3600})+'.fixture';
const profile = {distance_m:[0,1000,2000],elevation_m:[300,350,330]};
const geometry = {type:'LineString',coordinates:[[9.66,45.73],[9.665,45.735],[9.67,45.734]]};
const card = {
 id:RID,version:1,release_id:'fixture',kind:'catalogue',activity:'walk',shape:'one_way',
 name:'Maresana to Fixture venue',destination_name:'Fixture venue',ref:null,
 distance_m:2000,ascent_m:50,descent_m:20,lowest_m:300,highest_m:350,
 surface_dominant:'gravel',surface:{asphalt:.1,gravel:.9},pieces:1,continuous:true,
 graded_share:1,sac_scale:'hiking',sac_max:'hiking',mtb_rideable:null,mtb_scale:null,
 bike_blocked_m:null,off_road_share:.9,score:.8,start_vertex_id:null,start_names:['Maresana'],
 start_lat:45.73,start_lon:9.66,car_free:false,pois:[],estimated_minutes:45,
 duration_basis:'outbound',character:'nature_to_restaurant',match_status:'match',
 venue:{name:'Fixture venue',kind:'restaurant',tags:{}},
 return_options:[{label:'Return to start',geometry:{...geometry,coordinates:[...geometry.coordinates].reverse()},
  measures:{distance_m:2200,ascent_m:20,descent_m:50},estimated_minutes:50,
  profile:{distance_m:[0,1100,2200],elevation_m:[330,350,300]},surface:{gravel:1}}],
};

async function prepare(page:import('@playwright/test').Page, alternative=false) {
 const tile = await page.screenshot({type:'png',clip:{x:0,y:0,width:256,height:256}});
 await page.route('https://tile.openstreetmap.org/**',r=>r.fulfill({contentType:'image/png',body:tile}));
 await page.addInitScript(({token,user})=>localStorage.setItem('sb-127-auth-token',JSON.stringify({access_token:token,refresh_token:'fixture',expires_at:Math.floor(Date.now()/1000)+3600,token_type:'bearer',user})),{token,user});
 await page.route('**/auth/v1/**',r=>r.fulfill({json:{user,access_token:token}}));
 await page.route('**/rest/v1/**',r=>r.fulfill({json:[]}));
 await page.route('**/routes/favorites',r=>r.fulfill({json:{routes:[],missing:[]}}));
 await page.route('**/routes/*/geojson?version=1',r=>r.fulfill({json:{type:'Feature',geometry,properties:{route_id:RID,kind:'catalogue',pieces_total:1}}}));
 await page.route('**/routes/*/detail?version=1',r=>r.fulfill({json:{id:RID,profile,profile_quality:'ok',surface:{distribution:card.surface,dominant:'gravel'},difficulty:{sac_scale:'hiking',sac_max:'hiking',graded_share:1},quality:{warnings:[]},provenance:{sources:[]}}}));
 await page.route('**/chat',r=>{
  const result = {kind:'loop_search',catalogue:true,total_loops:alternative?0:1,
   loops:alternative?[]:[card],alternatives:alternative?[{...card,match_status:'alternative',differences:['asphalt_upper_share: 0.6; requires max 0.2']}]:[],
   reading:[{key:'asphalt_upper_share',value:'Asphalt ≤ 20%; unknown surface counts toward the limit'}],
   no_match_reasons:alternative?['Asphalt limit cannot be met']:[]};
  const events=[['conversation',{conversation_id:'fixture'}],['results',result],['token',{delta:alternative?'No approved catalogue route meets all your constraints.':'I found 1 approved route that meets your request.'}],['done',{message_id:'fixture-message',usage:{input_tokens:0,output_tokens:0}}]];
  return r.fulfill({contentType:'text/event-stream',body:events.map(([e,d])=>`event: ${e}\ndata: ${JSON.stringify(d)}\n\n`).join('')});
 });
}

test.describe('Catalogue browser contract',()=>{
 test.skip(process.env.CATALOGUE_BROWSER_FIXTURE!=='1','explicit local fixture build required');
 test('four English chips, PostGIS contract line/profile, opening hours and separate return',async({page})=>{
  const errors:string[]=[];page.on('pageerror',e=>errors.push(e.message));
  page.on('console',m=>{if(m.type()==='error')errors.push(m.text())});
  const workerResponse=page.waitForResponse(r=>r.url().endsWith('maplibre-gl-worker.mjs'));
  await prepare(page);await page.goto('/');
  for(const text of ['A 1-hour walk with kids','A 1-hour bike ride','A 2-hour hike to a peak','A nature walk to a restaurant']) await expect(page.getByRole('button',{name:text,exact:true})).toBeVisible();
  await page.getByLabel('Your message').fill('A nature walk to a restaurant from Maresana');await page.getByLabel('Your message').press('Enter');
  const route=page.locator('.route-card').first();await expect(route).toBeVisible();
  await expect(page.getByText('Asphalt ≤ 20%; unknown surface counts toward the limit')).toBeVisible();
  await route.click();await expect(route.locator('[data-selected-route]')).toHaveAttribute('data-selected-route',RID);
  await expect(route.locator('.profile svg')).toBeVisible();await expect(route.locator('.maplibregl-ctrl-attrib')).toContainText('OpenStreetMap');
  await expect(route.getByText('Opening hours unknown — check before you go')).toBeVisible();
  await route.getByRole('button',{name:'Show return route'}).click();await expect(route.getByText('Map and profile: return to start. Return is excluded from the outbound estimate.')).toBeVisible();
  await expect(route.locator('.maplibregl-canvas')).toBeVisible();
  expect((await workerResponse).headers()['content-type']).toMatch(/javascript/);
  expect(errors).toEqual([]);
 });
 test('a nonmatch is shown as an alternative with its difference',async({page})=>{
  await prepare(page,true);await page.goto('/');await page.getByLabel('Your message').fill('No asphalt');await page.getByLabel('Your message').press('Enter');
  await expect(page.getByText('No approved catalogue route meets all your constraints.')).toBeVisible();
  await expect(page.getByLabel('Alternative route differences')).toContainText('0.6');
  await expect(page.getByText('Alternative — does not meet all constraints')).toBeVisible();
 });
});
