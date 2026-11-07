"""Read-only start/network review bundle and content-bound decision import."""

from __future__ import annotations

import copy
import json
from datetime import datetime
from pathlib import Path

import yaml
from vaivia_routes.catalogue import content_hash

from catalogue.config import DATA, connect, reviewed_hash
from catalogue.review import export_page


def apply_starts(starts: dict, payload: dict, report: dict) -> dict:
    try:
        reviewed_at = datetime.fromisoformat(payload.get("reviewed_at", ""))
    except (TypeError, ValueError) as exc:
        raise ValueError("start decisions need a valid review timestamp") from exc
    reviewer = payload.get("reviewer")
    if (
        payload.get("network_hash") != report["network_hash"]
        or payload.get("report_hash") != content_hash(report)
        or not isinstance(reviewer, str)
        or not reviewer.strip()
        or reviewed_at.tzinfo is None
    ):
        raise ValueError(
            "start decisions require current network/report hashes, reviewer and timestamp"
        )
    result = copy.deepcopy(starts)
    decisions = {d["id"]: d for d in payload["start_decisions"]}
    proposals = {d["id"]: d for d in report["start_proposals"]}
    known = {s["id"] for s in starts["start_points"]}
    if len(decisions) != len(payload["start_decisions"]) or not set(decisions) <= known:
        raise ValueError("start decisions contain a duplicate or unknown start")
    for start in result["start_points"]:
        decision = decisions.get(start["id"])
        if not decision:
            continue
        if decision["decision"] not in ("approved", "rejected", "needs_change"):
            raise ValueError("invalid start decision")
        proposed = proposals[start["id"]]
        if (
            start.get("source_coordinates", start["coordinates"])
            != proposed["source_coordinates"]
        ):
            raise ValueError("start coordinates changed; refresh the network review")
        if decision["decision"] == "approved":
            snap = proposed["snap_candidate"]
            if (
                not snap
                or not snap["within_30m"]
                or not 0 <= snap["offset_m"] <= 30
                or not decision.get("note", "").strip()
            ):
                raise ValueError(
                    "start approval needs a legal access note and a snap within 30 m"
                )
            start["source_coordinates"] = proposed["source_coordinates"]
            start["coordinates"] = snap["coordinates"]
            start["network_vertex"] = snap["network_vertex"]
            start["reviewed_network_hash"] = report["network_hash"]
            # The reviewed start IS the snapped, named access. No unmeasured
            # off-network connector is appended to the route.
            start["snap_offset_m"] = snap["offset_m"]
        start["review_status"] = decision["decision"]
        start["review_note"] = decision.get("note", "")
    result.update(
        review_status=(
            "approved"
            if all(s["review_status"] == "approved" for s in result["start_points"])
            else "needs_review"
        ),
        reviewer=payload["reviewer"],
        reviewed_at=payload["reviewed_at"],
    )
    result["reviewed_content_hash"] = reviewed_hash(result)
    return result


def export_network(report: dict, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    # Reuse the route review's existing local MapLibre assets.
    export_page([], out, {"phase": "network and start review; no route generation"})
    with connect() as conn:
        geo = conn.execute(
            """SELECT jsonb_build_object('type','FeatureCollection','features',jsonb_agg(f)) FROM (
          SELECT jsonb_build_object('type','Feature','properties',jsonb_build_object('kind','network','surface',coalesce(tags->>'surface','unknown')),
          'geometry',ST_AsGeoJSON(ST_SimplifyPreserveTopology(geom,0.00001))::jsonb) f FROM source_map.edge
          UNION ALL SELECT jsonb_build_object('type','Feature','properties',jsonb_build_object('kind','official_boundary'),
          'geometry',ST_AsGeoJSON(geom)::jsonb) FROM catalogue.territory WHERE territory_id='parco_dei_colli'
          UNION ALL SELECT jsonb_build_object('type','Feature','properties',jsonb_build_object('kind','osm_boundary'),
          'geometry',ST_AsGeoJSON(comparison_geom)::jsonb) FROM catalogue.territory WHERE territory_id='parco_dei_colli'
        ) features"""
        ).fetchone()[0]
    payload = json.dumps(
        {"report": report, "report_hash": content_hash(report), "geo": geo},
        ensure_ascii=False,
    ).replace("<", "\\u003c")
    (out / "network.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (out / "network.html").write_text(
        HTML.replace("__DATA__", payload), encoding="utf-8"
    )
    (out / "network-review.pending.json").write_text(
        json.dumps(
            {
                "network_hash": report["network_hash"],
                "report_hash": content_hash(report),
                "decision": "unreviewed",
                "reviewer": "",
                "reviewed_at": "",
                "start_decisions": [],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    # Keep suggestions separate: this export never edits/approves the registry.
    draft = yaml.safe_load((DATA / "start_points.yaml").read_text(encoding="utf-8"))
    proposals = {p["id"]: p for p in report["start_proposals"]}
    for start in draft["start_points"]:
        start["snap_candidate"] = proposals[start["id"]]["snap_candidate"]
        start["stop_candidates"] = proposals[start["id"]]["stop_candidates"]
    (out / "start-points.proposed.yaml").write_text(
        yaml.safe_dump(draft, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )


HTML = r"""<!doctype html><html lang="en"><meta charset="utf-8"><title>Parco network review</title>
<link rel="stylesheet" href="maplibre-gl.css"><style>body{font:16px system-ui;max-width:1100px;margin:2em auto;padding:1em;background:#f5f4ed;color:#252922}#map{height:500px}article,details{background:white;padding:1em;margin:1em 0;border-radius:8px}pre{white-space:pre-wrap;font-size:12px}textarea{display:block;width:95%;min-height:50px}td,th{text-align:left;padding:.3em;border-bottom:1px solid #ddd}button,input,select{font:inherit;padding:.4em}</style>
<h1>Parco dei Colli — network and start review</h1><p>No route candidates have been generated. Source gaps, access and the proposed trailheads need review first. Maps credit OpenStreetMap contributors (ODbL). Stop existence does not confirm service or walking access.</p>
<div id="map"></div><p>Green: network. Orange: official park. Blue: OSM park. Numbered markers: proposed start access points. The map geometry is simplified for display only.</p>
<h2>Measured kilometres</h2><pre id="totals"></pre><details><summary>Category km, source repairs, tag gaps and provenance</summary><pre id="report"></pre></details>
<h2>Review start access</h2><p>Approval confirms the named trailhead at the displayed network coordinate, its legal access modes and the review note. Stops remain unverified. Over-30 m snaps require a revised concrete access point.</p><main id="starts"></main>
<label>Reviewer <input id="reviewer"></label><label>Network decision <select id="decision"><option>unreviewed</option><option>approved</option><option>needs_change</option><option>rejected</option></select></label><button id="export">Export review JSON</button><p id="notice" role="status"></p>
<script id="data" type="application/json">__DATA__</script><script type="module">
import * as maplibregl from './maplibre-gl.mjs';
maplibregl.setWorkerUrl('./maplibre-gl-worker.mjs');
const data=JSON.parse(document.getElementById('data').textContent);const r=data.report;const choices=[];
const text=(tag,value)=>{const n=document.createElement(tag);n.textContent=value;return n};
document.getElementById('totals').textContent=JSON.stringify({boundary:r.boundary,totals:r.totals,edge_count:r.edge_count},null,2);document.getElementById('report').textContent=JSON.stringify(r,null,2);
const map=new maplibregl.Map({container:'map',center:[9.66,45.73],zoom:11,style:{version:8,sources:{osm:{type:'raster',tiles:['https://tile.openstreetmap.org/{z}/{x}/{y}.png'],tileSize:256,attribution:'© OpenStreetMap contributors · ODbL'}},layers:[{id:'osm',type:'raster',source:'osm'}]},attributionControl:{compact:false}});
map.on('load',()=>{map.addSource('network',{type:'geojson',data:data.geo});for(const [kind,color,width]of [['network','#496b40',1],['official_boundary','#c56a20',3],['osm_boundary','#2864a3',2]])map.addLayer({id:kind,type:'line',source:'network',filter:['==',['get','kind'],kind],paint:{'line-color':color,'line-width':width}})});
for(const [i,s]of r.start_proposals.entries()){const a=document.createElement('article');a.append(text('h3',`${i+1}. ${s.name}`));const p=s.snap_candidate;a.append(text('pre',JSON.stringify({access_name:s.access_name,access_modes:s.access_modes,source:s.source,source_ways:s.source_ways,previous_proposal:s.previous_proposal,original:s.source_coordinates,snap:p,stop_candidates:s.stop_candidates},null,2)));const select=document.createElement('select');select.setAttribute('aria-label',s.name+' decision');for(const option of ['unreviewed','approved','rejected','needs_change']){const o=text('option',option);o.value=option;if(option==='approved'&&(!p||!p.within_30m))o.disabled=true;select.append(o)}const note=document.createElement('textarea');note.placeholder='Legal access, approach, access modes and stop checks';note.setAttribute('aria-label',s.name+' access review');a.append(select,note);document.getElementById('starts').append(a);choices.push({id:s.id,select,note});if(p){const b=document.createElement('button');b.textContent=String(i+1);b.setAttribute('aria-label',s.name);b.onclick=()=>{map.flyTo({center:p.coordinates,zoom:16});a.scrollIntoView({behavior:'smooth'})};new maplibregl.Marker({element:b}).setLngLat(p.coordinates).addTo(map)}}
document.getElementById('export').onclick=()=>{const reviewer=document.getElementById('reviewer').value.trim();const starts=choices.filter(s=>s.select.value!=='unreviewed').map(s=>({id:s.id,decision:s.select.value,note:s.note.value}));if(!reviewer||starts.some(s=>s.decision==='approved'&&!s.note.trim())){document.getElementById('notice').textContent='Reviewer and an access note for each approved start are required.';return}const body={reviewer,reviewed_at:new Date().toISOString(),decision:document.getElementById('decision').value,network_hash:r.network_hash,report_hash:data.report_hash,start_decisions:starts};const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([JSON.stringify(body,null,2)],{type:'application/json'}));a.download='network-review.json';a.click();URL.revokeObjectURL(a.href)};
</script></html>"""
