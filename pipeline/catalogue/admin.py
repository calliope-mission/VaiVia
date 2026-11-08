"""Local-only catalogue administration, separate from the public gateway.

Run with the pipeline integration dependencies. Writes need the process-local
nonce; requests with a foreign Origin are refused. Nothing publishes here.
"""

from __future__ import annotations

import json
import mimetypes
import secrets
from datetime import UTC, datetime
from pathlib import Path
from threading import RLock

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from psycopg import DatabaseError
from psycopg.types.json import Jsonb
from vaivia_routes.catalogue import configuration_hash, content_hash, load_registry

from catalogue.assessments import current_assessments, review
from catalogue.config import (
    DATA,
    connect,
    read_yaml,
    review_timestamp,
    validated_assessment,
)
from catalogue.store import candidate_ids, coverage_counts, latest, latest_family_search


def create_app(
    connection_factory=connect,
    *,
    token: str | None = None,
    data_dir: Path | None = None,
) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None)
    data_dir = data_dir or DATA
    preset_lock = RLock()
    nonce = token or secrets.token_urlsafe(32)
    mimetypes.add_type("text/javascript", ".mjs")
    app.state.reassessment_jobs = {}
    registry_path = data_dir / "characters.yaml"

    def registry():
        return load_registry(registry_path)

    def enqueue_reassessments(tasks, affected):
        for route_id, version in affected:
            app.state.reassessment_jobs[f"{route_id}@{version}"] = {"status": "queued"}

        def run_reassessments():
            from catalogue.maintenance import reassess

            for route_id, version in affected:
                key = f"{route_id}@{version}"
                try:
                    with connection_factory() as conn:
                        app.state.reassessment_jobs[key] = reassess(
                            conn, route_id, version, registry()
                        )
                except (
                    ValueError,
                    KeyError,
                    TypeError,
                    RuntimeError,
                    DatabaseError,
                    OSError,
                ) as exc:
                    app.state.reassessment_jobs[key] = {
                        "status": "needs_change",
                        "reason": str(exc),
                    }

        tasks.add_task(run_reassessments)

    @app.middleware("http")
    async def local_boundary(request: Request, call_next):
        if request.url.hostname not in ("localhost", "127.0.0.1"):
            return HTMLResponse("Loopback host required", status_code=403)
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            return HTMLResponse("Foreign origin refused", status_code=403)
        if request.method not in ("GET", "HEAD") and not secrets.compare_digest(
            request.headers.get("x-catalogue-admin-token", ""), nonce
        ):
            return HTMLResponse("Local review token required", status_code=403)
        return await call_next(request)

    @app.get("/", response_class=HTMLResponse)
    def index():
        return HTMLResponse(
            HTML.replace("__TOKEN__", json.dumps(nonce)),
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/admin-setup.js")
    def setup_script():
        return Response(
            Path(__file__).with_name("admin_setup.js").read_text(encoding="utf-8"),
            media_type="text/javascript",
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/presets")
    def presets():
        from vaivia_routes.catalogue import content_hash

        from catalogue.presets import fields

        current = registry()
        digest = content_hash(current)
        last_saved = None
        history = data_dir / "generated" / "preset-reviews"
        for path in sorted(history.glob("*-" + digest[:12] + ".json"), reverse=True):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if record.get("content_hash") == digest:
                last_saved = {
                    key: record[key] for key in ("reviewer", "reviewed_at", "note")
                }
                break
        return {
            "registry": current,
            "content_hash": digest,
            "fields": fields(current),
            "last_saved": last_saved,
        }

    @app.post("/api/presets/preview")
    async def preset_preview(request: Request):
        from catalogue.presets import preview

        try:
            payload = await request.json()
            return preview(registry(), payload["content_hash"], payload["changes"])
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(409 if "stale" in str(exc) else 422, str(exc)) from exc

    @app.post("/api/presets")
    async def save_presets(request: Request, tasks: BackgroundTasks):
        from vaivia_routes.catalogue import content_hash

        from catalogue.presets import preview, write_atomic

        try:
            payload = await request.json()
            reviewer, note = (
                payload.get("reviewer", "").strip(),
                payload.get("note", "").strip(),
            )
            if not reviewer or not note:
                raise ValueError("Reviewer and a preset-change note are required")
            when = review_timestamp(payload["reviewed_at"])
            with preset_lock:
                before = registry()
                checked = preview(before, payload["content_hash"], payload["changes"])
                if payload.get("preview_hash") != checked["content_hash"]:
                    raise ValueError(
                        "stale preset preview: inspect these changes again before saving"
                    )
                written = False
                try:
                    with connection_factory() as conn:
                        conn.execute(
                            "SELECT territory_id FROM catalogue.territory WHERE territory_id='parco_dei_colli' FOR UPDATE"
                        )
                        affected = conn.execute(
                            "SELECT DISTINCT a.route_id,a.version FROM catalogue.route_assessment a "
                            "JOIN catalogue.validated_route v USING(route_id) "
                            "WHERE a.is_current AND a.character_id=ANY(%s) AND v.territory_id='parco_dei_colli'",
                            (checked["affected_characters"],),
                        ).fetchall()
                        conn.execute(
                            "UPDATE catalogue.territory SET registry=%s WHERE territory_id='parco_dei_colli'",
                            (Jsonb(checked["registry"]),),
                        )
                        affected_ids = sorted({row[0] for row in affected})
                        conn.execute(
                            "UPDATE catalogue.route_assessment SET is_current=false,review_status='withdrawn' WHERE is_current AND character_id=ANY(%s) AND route_id=ANY(%s)",
                            (checked["affected_characters"], affected_ids),
                        )
                        conn.execute(
                            "UPDATE catalogue.route_version v SET status='withdrawn' WHERE v.route_id=ANY(%s) AND status='approved' AND NOT EXISTS(SELECT 1 FROM catalogue.route_assessment a WHERE a.route_id=v.route_id AND a.version=v.version AND a.is_current AND a.review_status='approved')",
                            (affected_ids,),
                        )
                        history = data_dir / "generated" / "preset-reviews"
                        history.mkdir(parents=True, exist_ok=True)
                        (
                            history
                            / (
                                when.strftime("%Y%m%dT%H%M%S%f")
                                + "-"
                                + checked["content_hash"][:12]
                                + ".json"
                            )
                        ).write_text(
                            json.dumps(
                                {
                                    "reviewer": reviewer,
                                    "reviewed_at": when.isoformat(),
                                    "note": note,
                                    "previous_hash": content_hash(before),
                                    "changes": checked["changes"],
                                    "registry": checked["registry"],
                                    "content_hash": checked["content_hash"],
                                },
                                indent=2,
                            ),
                            encoding="utf-8",
                        )
                        write_atomic(registry_path, checked["registry"])
                        written = True
                except Exception:
                    if written:
                        write_atomic(registry_path, before)
                    raise
            enqueue_reassessments(tasks, affected)
            return {
                "saved": True,
                "content_hash": checked["content_hash"],
                "affected_routes": len(affected),
                "feasibility_review_required": True,
                "generated": False,
                "published": False,
            }
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(409 if "stale" in str(exc) else 422, str(exc)) from exc

    @app.get("/api/coverage")
    def coverage():
        starts = read_yaml(data_dir / "start_points.yaml")
        reg = registry()
        with connection_factory() as conn:
            counts = coverage_counts(conn)
            family_search = latest_family_search(conn, content_hash(reg))
        cells = []
        for start in starts["start_points"]:
            for char in reg["characters"]:
                count = counts.get(
                    (start["id"], char), {"candidates": 0, "approved": 0}
                )
                cells.append(
                    {
                        "start_id": start["id"],
                        "start_name": start["name"],
                        "character_id": char,
                        "start_status": start["review_status"],
                        "approved": count["approved"],
                        "candidates": count["candidates"],
                        "target": reg["defaults"]["keep_per_start_character"]["target"],
                        "status": (
                            "start_awaiting_review"
                            if start["review_status"] != "approved"
                            else (
                                "not_generated"
                                if not count["candidates"]
                                else "review_pending"
                            )
                        ),
                    }
                )
        return {
            "cells": cells,
            "starts": starts["start_points"],
            "family_search": family_search,
        }

    @app.get("/api/feasibility")
    def feasibility():
        from catalogue.feasibility import report

        with connection_factory() as conn:
            return report(conn, registry(), read_yaml(data_dir / "start_points.yaml"))

    @app.post("/api/feasibility-decisions")
    async def feasibility_decision(request: Request):
        from catalogue.feasibility import approve, report

        payload = await request.json()
        try:
            with connection_factory() as conn:
                body = report(
                    conn, registry(), read_yaml(data_dir / "start_points.yaml")
                )
                approve(conn, body, payload, "feasibility")
                saved = conn.execute(
                    "SELECT reviewer,reviewed_at FROM catalogue.design_review "
                    "WHERE territory_id='parco_dei_colli' AND kind='feasibility' AND content_hash=%s",
                    (body["content_hash"],),
                ).fetchone()
            return {
                "reviewed": True,
                "content_hash": body["content_hash"],
                "reviewer": saved[0],
                "reviewed_at": saved[1].isoformat(),
                "generated": False,
            }
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(409 if "stale" in str(exc) else 422, str(exc)) from exc

    @app.get("/api/reassessment-jobs")
    def jobs():
        return {"jobs": app.state.reassessment_jobs}

    @app.get("/api/start-proposals")
    def start_proposals():
        path = data_dir / "start-relocations.proposed.yaml"
        result = read_yaml(path) if path.is_file() else {"starts": []}
        current = {
            s["id"]: s
            for s in read_yaml(data_dir / "start_points.yaml")["start_points"]
        }
        return {
            **result,
            "starts": [
                p
                for p in result["starts"]
                if current[p["start_id"]]["review_status"] != "approved"
            ],
        }

    @app.post("/api/start-decisions")
    async def start_decision(request: Request):
        import yaml

        from catalogue.relocations import approve_start

        payload = await request.json()
        try:
            proposed = read_yaml(data_dir / "start-relocations.proposed.yaml")
            with connection_factory() as conn:
                current = conn.execute(
                    "SELECT network_hash,network_review,starts FROM catalogue.territory WHERE territory_id='parco_dei_colli' FOR UPDATE"
                ).fetchone()
                if (
                    not current
                    or current[0] != proposed["network_hash"]
                    or current[1].get("decision") != "approved"
                ):
                    raise ValueError("stale network approval")
                starts = approve_start(current[2], proposed, payload)
                selected = next(
                    o
                    for item in proposed["starts"]
                    for o in item["options"]
                    if o["proposal_id"] == payload["proposal_id"]
                )
                conn.execute(
                    "INSERT INTO catalogue.start_review(territory_id,start_id,network_hash,proposal_hash,reviewer,reviewed_at,note,decision) VALUES('parco_dei_colli',%s,%s,%s,%s,%s,%s,%s)",
                    (
                        selected["start_id"],
                        current[0],
                        selected["content_hash"],
                        payload["reviewer"],
                        payload["reviewed_at"],
                        payload["note"],
                        Jsonb(payload),
                    ),
                )
                conn.execute(
                    "UPDATE catalogue.territory SET starts=%s WHERE territory_id='parco_dei_colli'",
                    (Jsonb(starts),),
                )
            path = data_dir / "start_points.yaml"
            temporary = path.with_suffix(".pending.yaml")
            temporary.write_text(
                yaml.safe_dump(starts, sort_keys=False, allow_unicode=True),
                encoding="utf-8",
            )
            temporary.replace(path)
            return {
                "reviewed": selected["start_id"],
                "network_unchanged": True,
                "all_starts_approved": starts["review_status"] == "approved",
            }
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(409 if "stale" in str(exc) else 422, str(exc)) from exc

    @app.get("/api/candidates")
    def candidates(
        start: str | None = None,
        character: str | None = None,
        queue: str | None = None,
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=20, ge=1, le=20),
    ):
        reg = registry()
        if character and character not in reg["characters"]:
            raise HTTPException(422, "Unknown character")
        with connection_factory() as conn:
            ids = candidate_ids(
                conn,
                start=start,
                character=character,
                queue=queue,
                offset=offset,
                limit=limit + 1,
            )
            rows = latest(conn, route_ids=ids[:limit])
            output = []
            for r in rows:
                aa = current_assessments(conn, r["route_id"], r["version"])
                notes = conn.execute(
                    """SELECT a.character_id,c.decision,c.reviewer,c.reviewed_at::text,c.note
                    FROM catalogue.character_review c JOIN catalogue.route_assessment a USING(assessment_id)
                    WHERE a.route_id=%s ORDER BY c.reviewed_at DESC,c.review_id DESC""",
                    (r["route_id"],),
                ).fetchall()
                for a in aa:
                    a["outdated"] = a["character_id"] not in reg["characters"] or a[
                        "character_version"
                    ] != configuration_hash(reg["characters"][a["character_id"]], reg)
                    a["review_notes"] = [
                        {
                            "decision": n[1],
                            "reviewer": n[2],
                            "reviewed_at": n[3],
                            "note": n[4],
                        }
                        for n in notes
                        if n[0] == a["character_id"]
                    ]
                output.append(
                    {
                        "route_id": r["route_id"],
                        "version": r["version"],
                        "content_hash": r["content_hash"],
                        "start_id": r["start_id"],
                        "creation_character": r["character_id"],
                        "document": r["document"],
                        "facts": r["facts"],
                        "segments": r["segments"],
                        "assessments": aa,
                        "physical_length_m": sum(r["ground"].values()),
                    }
                )
            more = len(ids) > limit
            return {
                "candidates": output,
                "has_more": more,
                "next_offset": offset + len(output) if more else None,
            }

    @app.post("/api/decisions")
    async def decisions(request: Request):
        payload = await request.json()
        try:
            with connection_factory() as conn:
                count = review(conn, payload, registry())
            return {"reviewed": count, "published": False}
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(409 if "stale" in str(exc) else 422, str(exc)) from exc

    @app.post("/api/evidence")
    async def evidence(request: Request, tasks: BackgroundTasks):
        payload = await request.json()
        try:
            when = review_timestamp(payload["reviewed_at"])
            if (
                not payload.get("reviewer", "").strip()
                or not payload.get("note", "").strip()
            ):
                raise ValueError("Reviewer and evidence note required")
            if payload.get("basis") not in (
                "field_visit",
                "street_level_imagery",
                "local_knowledge",
            ):
                raise ValueError("Evidence basis required")
            if (
                not payload.get("segment_hashes")
                or len(payload["segment_hashes"]) > 1000
            ):
                raise ValueError("Select covered segments")
            claim = validated_assessment(payload["claim"], registry())
            with connection_factory() as conn:
                affected = conn.execute(
                    "SELECT DISTINCT route_id,version FROM catalogue.route_segment WHERE segment_hash=ANY(%s::text[])",
                    (payload["segment_hashes"],),
                ).fetchall()
                for segment in payload["segment_hashes"]:
                    found = conn.execute(
                        "SELECT 1 FROM catalogue.edge_annotation WHERE territory_id='parco_dei_colli' AND segment_hash=%s",
                        (segment,),
                    ).fetchone()
                    if not found:
                        raise ValueError("stale segment evidence")
                    old = conn.execute(
                        "SELECT assessment FROM catalogue.segment_evidence WHERE territory_id='parco_dei_colli' AND segment_hash=%s",
                        (segment,),
                    ).fetchone()
                    assessment = {
                        **(old[0] if old else {}),
                        **claim,
                        "note": payload["note"],
                        "basis": payload["basis"],
                    }
                    conn.execute(
                        "INSERT INTO catalogue.segment_evidence VALUES('parco_dei_colli',%s,%s,%s,%s) ON CONFLICT(territory_id,segment_hash) DO UPDATE SET assessment=excluded.assessment,reviewer=excluded.reviewer,reviewed_at=excluded.reviewed_at",
                        (segment, Jsonb(assessment), payload["reviewer"], when),
                    )
                    conn.execute(
                        "UPDATE catalogue.route_assessment a SET is_current=false,review_status='withdrawn' WHERE EXISTS(SELECT 1 FROM catalogue.route_segment s WHERE s.route_id=a.route_id AND s.version=a.version AND s.segment_hash=%s)",
                        (segment,),
                    )
                    conn.execute(
                        "UPDATE catalogue.route_version v SET status='withdrawn' WHERE EXISTS(SELECT 1 FROM catalogue.route_segment s WHERE s.route_id=v.route_id AND s.version=v.version AND s.segment_hash=%s)",
                        (segment,),
                    )

            enqueue_reassessments(tasks, affected)
            return {
                "evidence_saved": True,
                "reassessment_queued": True,
                "published": False,
            }
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(409 if "stale" in str(exc) else 422, str(exc)) from exc

    @app.post("/api/availability")
    async def availability(request: Request):
        payload = await request.json()
        try:
            if (
                payload["availability"] not in ("open", "closed", "unknown")
                or not payload.get("operator", "").strip()
                or not payload.get("note", "").strip()
            ):
                raise ValueError("Operator, status and note required")
            with connection_factory() as conn:
                if not conn.execute(
                    "SELECT 1 FROM catalogue.validated_route WHERE route_id=%s AND territory_id='parco_dei_colli'",
                    (payload["route_id"],),
                ).fetchone():
                    raise ValueError("Unknown catalogue route")
                conn.execute(
                    "INSERT INTO catalogue.route_operational_status VALUES(%s,%s,%s,%s,%s) ON CONFLICT(route_id) DO UPDATE SET availability=excluded.availability,operator=excluded.operator,changed_at=excluded.changed_at,note=excluded.note",
                    (
                        payload["route_id"],
                        payload["availability"],
                        payload["operator"],
                        datetime.now(UTC),
                        payload["note"],
                    ),
                )
            return {
                "updated": True,
                "published": False,
                "note": "Operator status; no safety guarantee",
            }
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from exc

    assets = data_dir / "generated/review"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="review-assets")
    return app


def main() -> None:
    import argparse

    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=58667)
    args = parser.parse_args()
    from catalogue.config import load_local_environment

    load_local_environment()
    uvicorn.run(create_app(), host="127.0.0.1", port=args.port)


HTML = r"""<!doctype html><html lang="en"><meta charset="utf-8"><title>VaiVia catalogue admin</title>
<link rel="stylesheet" href="/assets/maplibre-gl.css"><style>
body{font:15px system-ui;max-width:1180px;margin:auto;padding:24px;background:#f5f4ed;color:#252922}button,input,select,textarea{font:inherit;margin:4px;padding:6px}table{border-collapse:collapse;width:100%;background:white}td,th{padding:8px;border:1px solid #ddd;text-align:left}article{background:white;padding:18px;margin:18px 0;border-radius:10px}.map{height:360px}.fail{color:#9b331d}.unknown{color:#805b00}.pass{color:#315c3b}textarea{width:90%;min-height:50px}.profile{width:100%;height:120px}.preset-field{display:inline-flex;flex-direction:column;max-width:280px;margin:8px}.preset-field input{width:210px}#notice:not(:empty){position:sticky;top:0;background:#fff5cc;padding:12px;z-index:10}[aria-invalid="true"]{border:2px solid #9b331d}details{margin:12px 0}pre{white-space:pre-wrap;overflow-wrap:anywhere}
</style><h1>Catalogue review</h1><p>Local administration. Times are estimated moving times. Approval never publishes directly.</p>
<label>Reviewer <input id="reviewer"></label><label>Start <select id="start"><option value="">All starts</option></select></label>
<label>Character <select id="character"><option value="">All characters</option></select></label>
<label>Queue <select id="queue"><option value="">All queues</option><option value="needs_review">Awaiting review</option><option value="evidence_needed">Evidence needed</option><option value="incompatible">Hard failures</option><option value="needs_change">Needs change</option><option value="approved">Approved</option><option value="rejected">Rejected</option></select></label>
<button id="export" disabled>Export decisions from this tab</button><p id="candidate-status" role="status"></p><a href="#routes">View matching candidates ↓</a><p id="notice" role="status"></p><h2>Start point reviews</h2><div id="start-review-status"></div><div id="start-proposals"></div><h2>Character presets</h2><div id="presets"></div><h2>Feasibility review</h2><button id="feasibility-load">Refresh feasibility report</button><div id="feasibility"></div><h2>Coverage</h2><div id="coverage"></div><main id="routes"></main>
<script type="module">
import {createSetup} from '/admin-setup.js';
import * as maplibregl from '/assets/maplibre-gl.mjs';maplibregl.setWorkerUrl('/assets/maplibre-gl-worker.mjs');
const token=__TOKEN__, decisions=[], el=id=>document.getElementById(id);let activeRoute=null;const maps=new Set();el('reviewer').value=localStorage.getItem('vaivia-reviewer')||'';el('reviewer').onchange=()=>localStorage.setItem('vaivia-reviewer',el('reviewer').value);
const text=(tag,value,cls)=>{const e=document.createElement(tag);e.textContent=value;if(cls)e.className=cls;return e};
async function api(path,body){const response=await fetch(path,body?{method:'POST',headers:{'Content-Type':'application/json','X-Catalogue-Admin-Token':token},body:JSON.stringify(body)}:{cache:'no-store'});const raw=await response.text();let data;try{data=JSON.parse(raw)}catch{throw new Error(response.status===403?'Local review session expired. Reload this page.':raw||'Request failed')}if(!response.ok)throw new Error(data.detail||'Request failed');return data}
function announce(message){el('notice').textContent=message}
function highlight(map,profile,segments,intervals){if(!map)return;map.setFilter('selected',['in',['get','id'],['literal',segments||[]]]);profile.dataset.intervals=JSON.stringify(intervals||[]);for(const rect of profile.querySelectorAll('.selection'))rect.remove();for(const span of intervals||[]){const d=Number(profile.dataset.distance)||1,rect=document.createElementNS('http://www.w3.org/2000/svg','rect');rect.setAttribute('x',800*span[0]/d);rect.setAttribute('width',800*(span[1]-span[0])/d);rect.setAttribute('height',120);rect.setAttribute('fill','#e49b35');rect.setAttribute('opacity','.3');rect.classList.add('selection');profile.append(rect)}}
let loadGeneration=0;
async function load(){
 const generation=++loadGeneration;
 el('candidate-status').textContent=`${el('character').value||'All characters'} · ${el('queue').selectedOptions[0].textContent}: loading candidates…`;
 for(const map of maps)map.remove();maps.clear();activeRoute=null;
 el('routes').replaceChildren(text('p','Loading candidates…'));
 const more=text('button','Load next 20 candidates');
 async function page(offset){
  more.disabled=true;
  try{
   const params=new URLSearchParams();for(const k of ['start','character','queue'])if(el(k).value)params.set(k,el(k).value);
   params.set('offset',String(offset));params.set('limit','20');
   const data=await api('/api/candidates?'+params);
   if(generation!==loadGeneration)return;
   if(offset===0)el('routes').replaceChildren();
   more.remove();for(const r of data.candidates)render(r);
   el('candidate-status').textContent=`${el('character').value||'All characters'} · ${el('queue').selectedOptions[0].textContent}: ${el('routes').querySelectorAll(':scope > article').length} candidates shown${data.has_more?' (more available)':''}.`;
   if(data.has_more){more.onclick=()=>page(data.next_offset);el('routes').append(more)}
   if(offset===0&&!data.candidates.length)el('routes').append(text('p','No pending candidates in this queue. Saved rejections are under Rejected. The revised family batch requires the current feasibility review.'));
  }catch(e){if(generation===loadGeneration)announce(e.message)}
  finally{more.disabled=false}
 }
 await page(0);
}

function render(r){const article=document.createElement('article');article.append(text('h2',r.document.identity.name),text('p',r.route_id+' @'+r.version+' · created for '+r.creation_character),text('p',r.document.identity.description||''));
const selectedCharacter=el('character').value||r.creation_character;
const assessments=[...r.assessments].sort((a,b)=>Number(b.character_id===selectedCharacter)-Number(a.character_id===selectedCharacter));
const others=document.createElement('details');others.append(text('summary','Other character assessments'));
const summary=text('p',r.facts.nature_share_lower==null?'Countryside context is not measured for this stored version.':`Green space ≥ ${(100*r.facts.nature_share_lower).toFixed(1)}%; street walking ≤ ${(r.facts.street_length_upper_m??0).toFixed(0)} m (${(100*(r.facts.street_share_upper??0)).toFixed(1)}%); shape: ${r.document.shape||'unknown'}.`);summary.className='countryside-summary';article.append(summary);

const mapPanel=document.createElement('details');mapPanel.append(text('summary','Inspect map, profile and legs'));article.append(mapPanel);const legSelect=document.createElement('select');for(const [value,label] of [['primary','Primary leg'],...(r.document.catalogue.return_options.length?[['return','Separate return'],['whole','Whole itinerary']]:[])]){const option=text('option',label);option.value=value;legSelect.append(option)}mapPanel.append(legSelect);const mapNode=text('div','');mapNode.className='map';mapPanel.append(mapNode);const profile=document.createElementNS('http://www.w3.org/2000/svg','svg');profile.setAttribute('viewBox','0 0 800 120');profile.classList.add('profile');const p=r.document.profile;if(p){const lo=Math.min(...p.elevation_m),hi=Math.max(...p.elevation_m);profile.dataset.distance=p.distance_m.at(-1);const line=document.createElementNS(profile.namespaceURI,'polyline');line.setAttribute('points',p.distance_m.map((d,i)=>`${800*d/p.distance_m.at(-1)},${110-100*(p.elevation_m[i]-lo)/Math.max(1,hi-lo)}`).join(' '));line.setAttribute('fill','none');line.setAttribute('stroke','#496b40');profile.append(line)}mapPanel.append(profile);
const raw=document.createElement('details');raw.append(text('summary','Measurements, highlights and sources'),text('pre',JSON.stringify({measures:r.document.measures,surface:r.document.surface,highlights:r.document.places||[],trail_references:r.document.catalogue.official_trails||[],warnings:r.document.quality?.warnings||[],source_dates:r.document.provenance,return_options:r.document.catalogue.return_options,physical_length_m:r.physical_length_m,retraced_share:r.facts.retrace_share},null,2)));article.append(raw);
let map;const table=document.createElement('table'),otherTable=document.createElement('table');for(const a of assessments){const body=a.body;const tr=document.createElement('tr');tr.append(text('th',a.character_id),text('td',body.result,body.result==='compatible'?'pass':'unknown'),text('td',`${body.estimated_minutes_min??'unknown'}–${body.estimated_minutes_max??'unknown'} estimated min (${body.scope})`));(a.character_id===selectedCharacter?table:otherTable).append(tr)}article.append(text('h3',selectedCharacter+' assessment'),table);others.append(otherTable);
for(const a of assessments){const details=document.createElement('details');details.open=a.character_id===selectedCharacter;details.append(text('summary',a.character_id+' · '+a.review_status));if(a.outdated)details.append(text('p','This stored assessment uses an earlier preset. Reassessment is required before approval.','unknown'));for(const note of a.review_notes||[])details.append(text('p',`${note.decision} by ${note.reviewer} at ${note.reviewed_at}: ${note.note}`));const rules=document.createElement('table');const head=document.createElement('tr');for(const name of ['Rule / version','Scope','Limit','Measured / margin','Verdict','Evidence / covered segments'])head.append(text('th',name));rules.append(head);const priority={fail:0,unknown:1,pass:2,not_applicable:3};for(const rule of [...a.body.rules].sort((x,y)=>priority[x.status]-priority[y.status])){const row=document.createElement('tr'),margin=rule.margin;const format=value=>rule.unit==='fraction'&&typeof value==='number'?(100*value).toFixed(2)+'%':JSON.stringify(value)+(rule.unit?' '+rule.unit:'');for(const value of [rule.rule_id+' / '+a.character_version.slice(0,10),rule.scope,rule.op+' '+format(rule.limit),format(rule.measured)+(margin==null?'':' / margin '+format(margin)),rule.status,JSON.stringify(rule.evidence)])row.append(text('td',value,rule.status));row.onclick=()=>{legSelect.value=rule.scope==='return'?'return':r.document.catalogue.return_options.length&&rule.scope!=='outbound_only'?'whole':'primary';mapPanel.open=true;ensureMap();legSelect.onchange();if(map?.loaded())highlight(map,profile,rule.segment_ids,rule.intervals);else map?.once('load',()=>highlight(map,profile,rule.segment_ids,rule.intervals))};rules.append(row)}details.append(rules);const note=document.createElement('textarea');note.placeholder='Review note (required for rejection or needs change)';details.append(note);for(const decision of ['approved','rejected','needs_change']){const button=text('button',decision);button.disabled=decision==='approved'&&(a.result!=='compatible'||a.outdated);button.onclick=async()=>{try{const d={assessment_id:a.assessment_id,assessment_hash:a.body.assessment_hash,content_hash:r.content_hash,decision,note:note.value};await api('/api/decisions',{reviewer:el('reviewer').value,reviewed_at:new Date().toISOString(),decisions:[d]});decisions.push(d);el('export').disabled=false;announce('Decision saved. Nothing published.');load()}catch(e){announce(e.message)}};details.append(button)}(a.character_id===selectedCharacter?article:others).append(details)}
if(assessments.length>1)article.append(others);
const evidence=document.createElement('details');evidence.append(text('summary','Add segment attestation'));const hashes=document.createElement('textarea');hashes.placeholder='Covered segment hashes, one per line';const claim=document.createElement('textarea');claim.placeholder='Claim JSON, e.g. {"exposed":false}';const basis=document.createElement('select');for(const v of ['field_visit','street_level_imagery','local_knowledge']){const option=text('option',v);option.value=v;basis.append(option)}const note=document.createElement('textarea');note.placeholder='Evidence basis and note';const save=text('button','Save attestation and invalidate affected approvals');save.onclick=async()=>{try{await api('/api/evidence',{reviewer:el('reviewer').value,reviewed_at:new Date().toISOString(),basis:basis.value,note:note.value,segment_hashes:hashes.value.split(/\s+/).filter(Boolean),claim:JSON.parse(claim.value)});announce('Evidence saved. Affected approvals withdrawn; reassessment queued.');load()}catch(e){announce(e.message)}};evidence.append(hashes,claim,basis,note,save);article.append(evidence);el('routes').append(article);
function contextFeatures(items){const features=[];for(const s of items)for(const kind of ['green','street']){const original=s.snapshot.countryside?.[kind+'_geometry'];for(const geometry of original?.type==='GeometryCollection'?original.geometries:[original])if(['LineString','MultiLineString'].includes(geometry?.type)&&geometry.coordinates?.length)features.push({type:'Feature',properties:{kind,id:s.segment_hash},geometry})}return features}
function ensureMap(){if(map)return;mapNode.dataset.ready='false';if(activeRoute&&activeRoute!==mapPanel)activeRoute.open=false;activeRoute=mapPanel;map=new maplibregl.Map({container:mapNode,style:{version:8,sources:{osm:{type:'raster',tiles:['https://tile.openstreetmap.org/{z}/{x}/{y}.png'],tileSize:256,attribution:'© OpenStreetMap contributors · ODbL'}},layers:[{id:'osm',type:'raster',source:'osm'}]},attributionControl:{compact:false}});maps.add(map);map.on('click','segments',event=>{const id=event.features?.[0]?.properties?.id;if(!id)return;const selected=new Set(hashes.value.split(/\s+/).filter(Boolean));selected.has(id)?selected.delete(id):selected.add(id);hashes.value=[...selected].join('\n');highlight(map,profile,[...selected],[])});map.on('load',()=>{const features=r.segments.map(s=>({type:'Feature',properties:{id:s.segment_hash,surface:s.snapshot.tags.surface||'unknown'},geometry:s.snapshot.geometry}));map.addSource('segments',{type:'geojson',data:{type:'FeatureCollection',features}});map.addLayer({id:'segments',type:'line',source:'segments',paint:{'line-width':4,'line-color':['match',['get','surface'],'asphalt','#a75b4b','gravel','#b69c61','compacted','#b69c61','ground','#496b40','#777']}});map.addSource('land-context',{type:'geojson',data:{type:'FeatureCollection',features:contextFeatures(r.segments)}});map.addLayer({id:'land-context',type:'line',source:'land-context',paint:{'line-width':5,'line-color':['match',['get','kind'],'street','#a75b4b','#3e7138']}});map.addLayer({id:'selected',type:'line',source:'segments',filter:['==',['get','id'],''],paint:{'line-width':8,'line-color':'#f0a323'}});const bounds=new maplibregl.LngLatBounds();for(const c of r.document.geometry.coordinates)bounds.extend(c);map.fitBounds(bounds,{padding:25,maxZoom:17});legSelect.onchange();map.once('idle',()=>{mapNode.dataset.ready='true'})})}

function displayLeg(){
 const back=r.document.catalogue.return_options[0];let geometry=r.document.geometry,p=r.document.profile;
 if(legSelect.value==='return'&&back){geometry=back.geometry;p=back.profile}
 if(legSelect.value==='whole'&&back){geometry={type:'LineString',coordinates:[...r.document.geometry.coordinates,...back.geometry.coordinates.slice(1)]};p=p&&back.profile?{distance_m:[...p.distance_m,...back.profile.distance_m.slice(1).map(d=>d+p.distance_m.at(-1))],elevation_m:[...p.elevation_m,...back.profile.elevation_m.slice(1)]}:null}
 profile.replaceChildren();profile.dataset.distance=p?.distance_m.at(-1)||1;if(p){const lo=Math.min(...p.elevation_m),hi=Math.max(...p.elevation_m),line=document.createElementNS(profile.namespaceURI,'polyline');line.setAttribute('points',p.distance_m.map((d,i)=>`${800*d/p.distance_m.at(-1)},${110-100*(p.elevation_m[i]-lo)/Math.max(1,hi-lo)}`).join(' '));line.setAttribute('fill','none');line.setAttribute('stroke','#496b40');profile.append(line)}
 if(map?.getSource('segments')){const features=r.segments.filter(s=>legSelect.value==='whole'||(legSelect.value==='return'?s.snapshot.leg_role==='return':s.snapshot.leg_role!=='return')).map(s=>({type:'Feature',properties:{id:s.segment_hash,surface:s.snapshot.tags.surface||'unknown'},geometry:s.snapshot.geometry}));map.getSource('segments').setData({type:'FeatureCollection',features});map.getSource('land-context')?.setData({type:'FeatureCollection',features:contextFeatures(r.segments.filter(s=>legSelect.value==='whole'||(legSelect.value==='return'?s.snapshot.leg_role==='return':s.snapshot.leg_role!=='return')))});const bounds=new maplibregl.LngLatBounds();geometry.coordinates.forEach(c=>bounds.extend(c));map.fitBounds(bounds,{padding:25,maxZoom:17})}
}
legSelect.onchange=displayLeg;mapPanel.ontoggle=()=>{if(mapPanel.open){ensureMap();map?.resize()}else if(map){maps.delete(map);map.remove();map=null}};
}
for(const id of ['start','character','queue'])el(id).onchange=load;

el('export').onclick=()=>{const blob=new Blob([JSON.stringify({reviewer:el('reviewer').value,reviewed_at:new Date().toISOString(),decisions},null,2)],{type:'application/json'});const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download='character-decisions.json';a.click();URL.revokeObjectURL(a.href)};
const relocation=await api('/api/start-proposals');for(const item of relocation.starts||[]){const panel=document.createElement('article');panel.append(text('h3',item.start_id),text('p',item.request.note));const node=text('div','');node.className='map';panel.append(node);const options=document.createElement('select');for(const o of item.options){const option=text('option',`${o.access_name} · vertex ${o.network_vertex} · ${o.landmark_distance_m.toFixed(1)} m from landmark reference`);option.value=o.proposal_id;options.append(option)}panel.append(options);const description=text('p','');const note=document.createElement('textarea');note.placeholder='Confirm this concrete access and add your review note';const approve=text('button','Approve selected start access');const map=new maplibregl.Map({container:node,style:{version:8,sources:{osm:{type:'raster',tiles:['https://tile.openstreetmap.org/{z}/{x}/{y}.png'],tileSize:256,attribution:'© OpenStreetMap contributors · ODbL'}},layers:[{id:'osm',type:'raster',source:'osm'}]},attributionControl:{compact:false}});const markers=[];for(const o of item.options){const marker=new maplibregl.Marker({color:'#b77725'}).setLngLat(o.coordinates).setPopup(new maplibregl.Popup().setText(o.access_name+' · '+o.proposal_id)).addTo(map);marker.getElement().onclick=()=>{options.value=o.proposal_id;options.onchange()};markers.push(marker)}new maplibregl.Marker({color:'#556b84'}).setLngLat(item.request.point).setPopup(new maplibregl.Popup().setText('Landmark reference; not a reviewed route start')).addTo(map);options.onchange=()=>{const o=item.options.find(o=>o.proposal_id===options.value);description.textContent=JSON.stringify({coordinates:o.coordinates,municipality:o.municipality_name,nearest_stop:o.nearest_stop,source:o.source,review_status:o.review_status},null,2);map.jumpTo({center:o.coordinates,zoom:17})};if(item.options.length)options.onchange();else{approve.disabled=true;description.textContent='No mapped access candidate: additional source review required'}approve.onclick=async()=>{try{const o=item.options.find(o=>o.proposal_id===options.value);await api('/api/start-decisions',{proposal_id:o.proposal_id,content_hash:o.content_hash,network_hash:relocation.network_hash,reviewer:el('reviewer').value,reviewed_at:new Date().toISOString(),note:note.value});announce('Start access approved. Network unchanged.');location.reload()}catch(e){announce(e.message)}};panel.append(description,note,approve);el('start-proposals').append(panel);requestAnimationFrame(()=>map.resize())}
const setup=createSetup({api,el,text,announce,load});await setup.refresh();await load();
</script></html>"""


if __name__ == "__main__":
    main()
