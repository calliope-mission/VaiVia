"""Portable human review page. Data is escaped; decisions never publish directly."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import ClassVar

from catalogue.config import DATA, ROOT


def export_page(rows: list[dict], out: Path, summary: dict | None = None) -> None:
    out.mkdir(parents=True, exist_ok=True)
    dist = ROOT / "frontend/node_modules/maplibre-gl/dist"
    for name in (
        "maplibre-gl.mjs",
        "maplibre-gl.css",
        "maplibre-gl-worker.mjs",
        "maplibre-gl-shared.mjs",
    ):
        if not (dist / name).is_file():
            raise ValueError(
                "install existing frontend dependencies to export the map assets"
            )
        shutil.copyfile(dist / name, out / name)
    payload = json.dumps(
        {"routes": rows, "summary": summary or {}}, ensure_ascii=False
    ).replace("<", "\\u003c")
    page = HTML.replace("__DATA__", payload)
    (out / "index.html").write_text(page, encoding="utf-8")


HTML = """<!doctype html><html lang="en"><meta charset="utf-8"><title>Parco catalogue review</title>
<link rel="stylesheet" href="maplibre-gl.css"><style>
body{font:16px system-ui;background:#f5f4ed;color:#252922;max-width:1050px;margin:2em auto;padding:1em}
article{background:white;border:1px solid #c8cec1;border-radius:12px;padding:1em;margin:1em 0}.map{height:340px}.profile{width:100%;height:100px}pre{white-space:pre-wrap;font-size:12px}textarea{display:block;width:95%;min-height:60px}.bad{color:#9b331d}.good{color:#315c3b}button,select,input{font:inherit;padding:.4em}label{margin-right:1em}
</style><h1>Parco dei Colli — route review</h1><p>Catalogue review records data and evidence. All times are estimated moving times.</p>
<label>Reviewer <input id="reviewer" required></label><button id="export">Export decisions JSON</button><p id="notice" role="status"></p>
<details><summary>Coverage and rejection counts</summary><pre id="summary"></pre></details><main id="routes"></main>
<script type="application/json" id="data">__DATA__</script><script type="module">
import * as maplibregl from './maplibre-gl.mjs';
maplibregl.setWorkerUrl('./maplibre-gl-worker.mjs');
const data=JSON.parse(document.getElementById('data').textContent);const decisions=new Map();
document.getElementById('summary').textContent=JSON.stringify(data.summary,null,2);
const text=(tag,value,cls)=>{const n=document.createElement(tag);n.textContent=value;if(cls)n.className=cls;return n};
for(const r of data.routes){const d=r.document;const article=document.createElement('article');article.append(text('h2',d.identity.name));
if(d.identity.description)article.append(text('p',d.identity.description));
article.append(text('p',`${r.character_id} · ${(r.facts.distance_m/1000).toFixed(2)} km · ${r.facts.ascent_m==null?'ascent unknown':Math.round(r.facts.ascent_m)+' m ascent'} · ${d.catalogue.estimated_minutes==null?'estimated time unknown':'estimated '+Math.round(d.catalogue.estimated_minutes)+' min'} (${d.catalogue.duration_basis})`));
article.append(text('p',r.checks.length?'Hard rules unresolved/failed — approval is blocked':'All automated hard checks passed',r.checks.length?'bad':'good'));
const details=document.createElement('details');details.append(text('summary','Map, profile, hard checks, sources and unknowns'));const map=document.createElement('div');map.className='map';details.append(map);
if(d.profile){const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');svg.setAttribute('viewBox','0 0 800 100');svg.classList.add('profile');const line=document.createElementNS(svg.namespaceURI,'polyline');const ds=d.profile.distance_m,z=d.profile.elevation_m;const low=Math.min(...z),high=Math.max(...z);line.setAttribute('points',ds.map((x,i)=>`${800*x/ds.at(-1)},${95-90*(z[i]-low)/Math.max(1,high-low)}`).join(' '));line.setAttribute('fill','none');line.setAttribute('stroke','#496b40');svg.append(line);details.append(svg)}
details.append(text('pre',JSON.stringify({surface:d.surface,checks:r.checks,facts:r.facts,segments:r.segments,highlights:d.places,return_options:d.catalogue.return_options,sources:d.provenance},null,2)));
let instance;details.addEventListener('toggle',()=>{if(details.open&&!instance){instance=new maplibregl.Map({container:map,style:{version:8,sources:{osm:{type:'raster',tiles:['https://tile.openstreetmap.org/{z}/{x}/{y}.png'],tileSize:256,attribution:'© OpenStreetMap contributors · ODbL'}},layers:[{id:'osm',type:'raster',source:'osm'}]},attributionControl:{compact:false}});instance.on('load',()=>{instance.addSource('route',{type:'geojson',data:{type:'Feature',properties:{},geometry:d.geometry}});instance.addLayer({id:'route',type:'line',source:'route',paint:{'line-color':'#496b40','line-width':5}});const b=new maplibregl.LngLatBounds();for(const p of d.geometry.coordinates)b.extend(p);instance.fitBounds(b,{padding:30,maxZoom:17})})}else if(instance)instance.resize()});article.append(details);
const select=document.createElement('select');select.setAttribute('aria-label',d.identity.name+' decision');for(const v of ['unreviewed','approved','rejected','needs_change']){const o=text('option',v);o.value=v;if(v==='approved'&&r.checks.length)o.disabled=true;select.append(o)}const note=document.createElement('textarea');note.placeholder='Review note and evidence references';note.setAttribute('aria-label','Review note');
const key=`${r.route_id}@${r.version}:${r.content_hash}`;try{const saved=JSON.parse(localStorage.getItem(key)||'null');if(saved){select.value=saved.decision;note.value=saved.note}}catch{}
const save=()=>{const v={route_id:r.route_id,version:r.version,content_hash:r.content_hash,decision:select.value,note:note.value};if(v.decision!=='unreviewed')decisions.set(key,v);else decisions.delete(key);try{localStorage.setItem(key,JSON.stringify(v))}catch{}};select.addEventListener('change',save);note.addEventListener('input',save);save();article.append(select,note);document.getElementById('routes').append(article)}
document.getElementById('export').onclick=()=>{const reviewer=document.getElementById('reviewer').value.trim();if(!reviewer){document.getElementById('notice').textContent='Enter the reviewer name before exporting.';return}const blob=new Blob([JSON.stringify({reviewer,reviewed_at:new Date().toISOString(),decisions:[...decisions.values()]},null,2)],{type:'application/json'});const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download='decisions.json';a.click();URL.revokeObjectURL(a.href)};
</script></html>"""


def serve_review(directory: Path, port: int = 58667) -> None:
    """Serve local review assets with consistent module MIME types on Windows."""
    from functools import partial
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

    class ReviewHandler(SimpleHTTPRequestHandler):
        # Windows registry mappings may call .mjs text/plain; browsers then
        # refuse both MapLibre and its worker, leaving an empty review page.
        extensions_map: ClassVar[dict[str, str]] = {
            **SimpleHTTPRequestHandler.extensions_map,
            ".js": "text/javascript",
            ".mjs": "text/javascript",
            ".json": "application/json",
        }

    root = directory.resolve()
    if not root.is_dir():
        raise ValueError("review directory is missing; prepare the network first")
    handler = partial(ReviewHandler, directory=str(root))
    with ThreadingHTTPServer(("127.0.0.1", port), handler) as server:
        entry = "network.html" if (root / "network.html").is_file() else ""
        print(f"Review server: http://127.0.0.1:{port}/{entry}", flush=True)
        server.serve_forever()


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Serve the local catalogue review")
    parser.add_argument("--directory", type=Path, default=DATA / "generated" / "review")
    parser.add_argument("--port", type=int, default=58667)
    args = parser.parse_args()
    serve_review(args.directory, args.port)


if __name__ == "__main__":
    main()
