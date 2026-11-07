// @vitest-environment jsdom
import { cleanup, fireEvent, render } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { LoopCard } from '@/components/LoopCard';
import { toChatMessages } from '@/lib/conversations';
import { routeCacheKey } from '@/lib/mapTurn';
import type { Loop } from '@/lib/types';
vi.mock('@/components/CardMap', () => ({ CardMap: ({ line }: { line?: { feature?: { properties?: { leg?: string } } } }) => <div data-testid="map">{line?.feature?.properties?.leg ?? 'outbound'}</div> }));
vi.mock('@/lib/api', () => ({ sendFeedback: vi.fn() }));
const route = (): Loop => ({
  id:'pc1-fixture',version:1,activity:'walk',kind:'catalogue',shape:'one_way',name:'Fixture venue walk',ref:null,destination_name:'Fixture café',
  distance_m:2400,ascent_m:50,descent_m:0,lowest_m:300,highest_m:350,surface_dominant:'gravel',pieces:1,continuous:true,graded_share:1,
  sac_scale:'hiking',sac_max:'hiking',mtb_rideable:null,mtb_scale:null,bike_blocked_m:null,off_road_share:.9,score:.8,start_vertex_id:null,start_names:['Valverde'],
  car_free:false,start_lat:45.72,start_lon:9.65,pois:[],estimated_minutes:41,duration_basis:'outbound_only',
  venue:{name:'Fixture café',kind:'cafe',tags:{}},profile:{distance_m:[0,2400],elevation_m:[300,350]},surface:{gravel:.9,asphalt:.1},
});
afterEach(cleanup);
it('shows estimated outbound time, venue-hours unknown and explicit alternative differences',()=>{
  const loop={...route(),match_status:'alternative' as const,differences:['28% asphalt; maximum 20%']};
  const view=render(<LoopCard loop={loop} expanded />);
  expect(view.getByText(/Estimated moving time: 41 min/)).toBeTruthy();
  expect(view.getByText('Opening hours unknown — check before you go')).toBeTruthy();
  expect(view.getByText('Alternative — does not meet all constraints')).toBeTruthy();
  expect(view.getByText('28% asphalt; maximum 20%')).toBeTruthy();
  expect(view.queryByText(/open now/i)).toBeNull();
});
it('displays data hours as listed hours without claiming the venue is open',()=>{
 const loop=route();loop.venue!.tags.opening_hours='Mo-Fr 12:00-14:00';
 const view=render(<LoopCard loop={loop} expanded />);
 expect(view.getByText('Listed opening hours: Mo-Fr 12:00-14:00')).toBeTruthy();
});
it('switches to a separately measured return leg without replacing outbound metrics',()=>{
 const loop=route();loop.return_options=[{label:'Return to start',geometry:{type:'LineString',coordinates:[[9.66,45.73],[9.65,45.72]]},profile:{distance_m:[0,2600],elevation_m:[350,300]},measures:{distance_m:2600,ascent_m:0},estimated_minutes:45}];
 const view=render(<LoopCard loop={loop} expanded />);
 fireEvent.click(view.getByText('Show return route'));
 expect(view.getByTestId('map').textContent).toBe('return');
 expect(view.getByText('Returns to Valverde')).toBeTruthy();
 expect(view.getByText('Return leg metrics')).toBeTruthy();
 expect(view.getByText(/Return is excluded from the outbound estimate/)).toBeTruthy();
 expect(view.getByText(/Estimated moving time: 41 min/)).toBeTruthy();
});
it('retains alternatives/readback on resume and refuses silently updated route versions',()=>{
 const loop=route();const rows=[{role:'assistant',content:'No match.',result_refs:{loop_ids:[loop.id],catalogue_results:{catalogue:true,reading:[{key:'surface',value:'At most 20% asphalt'}]},catalogue_cards:[{id:loop.id,version:1,match_status:'alternative' as const,differences:['Too much asphalt']}]}}];
 let messages=toChatMessages(rows,new Map([[loop.id,loop]]));
 expect(messages[0].results?.loops).toEqual([]);
 expect(messages[0].results?.alternatives?.[0].differences).toEqual(['Too much asphalt']);
 expect(messages[0].results?.reading?.[0].value).toBe('At most 20% asphalt');
 messages=toChatMessages(rows,new Map([[loop.id,{...loop,version:2}]]));
 expect(messages[0].results?.alternatives).toEqual([]);
 expect(messages[0].results?.unavailable_route_ids).toEqual([loop.id]);
 expect(routeCacheKey(loop)).not.toBe(routeCacheKey({...loop,version:2}));
});
