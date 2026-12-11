"""Scope team HTTP API + one review screen.  Run: uvicorn scope.api:app --port 8003

Projects are stored as JSON files (one per project, one per version) so every version can be reopened.
"""
from __future__ import annotations

import json
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import BaseModel, Field

from .agents import Agents
from .brain_client import HttpBrain
from .llm import make_llm
from .models import ChangeReport, ScopePackage
from .pipeline import ApprovalRequired, Config, Pipeline, contingency_total


class BuildReq(BaseModel):
    meetings: dict[str, str] = Field(description="meeting name -> transcript text ('Speaker: words' lines)")


class UpdateReq(BaseModel):
    meeting: str
    transcript: str


class ApproveReq(BaseModel):
    approver: str


class S:
    pipe: Pipeline
    root: Path


s = S()


@asynccontextmanager
async def lifespan(_: FastAPI):
    s.root = Path(os.getenv("SCOPE_DIR", "projects"))
    s.root.mkdir(exist_ok=True)
    brain = HttpBrain()
    s.pipe = Pipeline(Agents(make_llm(), brain, strong_llm=make_llm(model=os.getenv("STRONG_MODEL"))), brain,
                      Config(hourly_rate=float(os.getenv("HOURLY_RATE", "2500")), currency=os.getenv("CURRENCY", "INR")))
    yield


app = FastAPI(title="Meeting to Scope of Work", version="1.0.0", lifespan=lifespan)


def _slug(project: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,60}", project):
        raise HTTPException(400, "project id: letters, digits, - and _ only")
    return project


def _path(project: str, version: int) -> Path:
    return s.root / f"{_slug(project)}.v{version}.json"


def _latest(project: str) -> ScopePackage:
    files = sorted(s.root.glob(f"{_slug(project)}.v*.json"), key=lambda p: int(p.stem.rsplit(".v", 1)[1]))
    if not files:
        raise HTTPException(404, "unknown project")
    return ScopePackage.model_validate_json(files[-1].read_text())


def _save(project: str, pkg: ScopePackage) -> None:
    _path(project, pkg.version).write_text(pkg.model_dump_json(indent=2))


@app.post("/projects/{project}/build", tags=["scope"], summary="First meeting(s) -> scope, estimate, proposal draft")
def build(project: str, req: BuildReq) -> ScopePackage:
    if not any(t.strip() for t in req.meetings.values()):
        raise HTTPException(422, "empty transcripts")
    try:
        pkg = s.pipe.build(project, req.meetings)
    except ValueError as exc:
        raise HTTPException(502, str(exc))
    _save(project, pkg)
    return pkg


@app.post("/projects/{project}/update", tags=["scope"], summary="Follow-up meeting -> new version + change report")
def update(project: str, req: UpdateReq) -> dict:
    base = _latest(project)
    try:
        pkg, report = s.pipe.update(base, req.meeting, req.transcript)
    except ValueError as exc:
        raise HTTPException(502, str(exc))
    _save(project, pkg)
    return {"package": pkg.model_dump(), "changes": report.model_dump()}


@app.get("/projects/{project}", tags=["scope"])
def get(project: str) -> dict:
    pkg = _latest(project)
    return {"package": pkg.model_dump(), "hours": pkg.total_hours(), "hours_with_contingency": contingency_total(pkg)}


@app.post("/projects/{project}/approve", tags=["human gate"], summary="A named human approves this version")
def approve(project: str, req: ApproveReq) -> ScopePackage:
    pkg = _latest(project)
    try:
        s.pipe.approve(pkg, req.approver)
    except ApprovalRequired as exc:
        raise HTTPException(409, str(exc))
    _save(project, pkg)
    return pkg


@app.get("/projects/{project}/proposal", response_class=PlainTextResponse, tags=["human gate"],
         summary="Client-facing proposal. 403 until a human approves.")
def proposal(project: str) -> str:
    try:
        return s.pipe.release(_latest(project))
    except ApprovalRequired as exc:
        raise HTTPException(403, str(exc))


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def page() -> str:
    return PAGE


PAGE = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Meeting to Scope</title>
<style>
body{font:16px system-ui;max-width:900px;margin:1.5rem auto;padding:0 1rem;color:#1a1a1a}
textarea{width:100%;min-height:140px;box-sizing:border-box;font:14px ui-monospace,monospace;padding:.5rem}
input,button{font-size:1rem;padding:.5rem .8rem}.card{border:1px solid #ddd;border-radius:10px;padding:1rem;margin:1rem 0}
table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid #eee;padding:.4rem;text-align:left;font-size:.92rem;vertical-align:top}
.b{color:#b00020}.w{color:#9a6400}.pill{border-radius:6px;padding:.05rem .45rem;font-size:.8rem;background:#eef}
.dropped{text-decoration:line-through;color:#888}.extra{background:#fff1e0}.changed{background:#fffbe0}
</style>
<h2>Meeting to Scope of Work</h2>
<div class=card><b>1. Paste the first meeting</b> <input id=proj value=demo style="width:9rem">
<textarea id=m1 placeholder="Speaker: words ..."></textarea><button onclick=build()>Build scope</button> <span id=st1></span></div>
<div id=pkg></div>
<div class=card><b>2. Paste a follow-up meeting</b><textarea id=m2></textarea><button onclick=upd()>Show what changed</button> <span id=st2></span></div>
<div id=chg></div>
<script>
const P=()=>proj.value;
async function j(u,o){const r=await fetch(u,o);const t=await r.text();try{return {ok:r.ok,d:JSON.parse(t)}}catch(e){return {ok:r.ok,d:t}}}
function el(tag,txt,cls){const e=document.createElement(tag);if(txt!==undefined)e.textContent=txt;if(cls)e.className=cls;return e}
async function build(){st1.textContent='working...';const r=await j('/projects/'+P()+'/build',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({meetings:{meeting1:m1.value}})});
 st1.textContent=r.ok?'done':'error: '+JSON.stringify(r.d);if(r.ok)show(r.d)}
async function upd(){st2.textContent='working...';const r=await j('/projects/'+P()+'/update',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({meeting:'meeting2',transcript:m2.value})});
 st2.textContent=r.ok?'done':'error: '+JSON.stringify(r.d);if(!r.ok)return;show(r.d.package);chg.textContent='';
 const c=el('div','','card');c.append(el('b','What changed (v'+r.d.changes.from_version+' to v'+r.d.changes.to_version+')'));
 const t=el('table');for(const e of r.d.changes.entries){if(e.kind=='unchanged')continue;const tr=el('tr','',e.kind=='extra'?'extra':e.kind);
  tr.append(el('td',e.kind.toUpperCase()),el('td',e.title),el('td',e.detail),el('td',e.hours_before+'h to '+e.hours_after+'h'),el('td',e.kind=='extra'?'Quote separately':''));t.append(tr)}c.append(t);chg.append(c)}
function show(p){pkg.textContent='';const c=el('div','','card');c.append(el('b','Scope v'+p.version+' - '+p.approval));
 const t=el('table');t.append(Object.assign(el('tr'),{}));const h=el('tr');for(const x of ['ID','Request','Product fit','Hours','Client said'])h.append(el('th',x));t.append(h);
 for(const i of p.items){const tr=el('tr','',i.status=='dropped'?'dropped':i.status);const q=i.req.evidence[0]?'"'+i.req.evidence[0].text+'"':'NOT VERIFIED';
  const hrs=i.tasks.reduce((a,x)=>a+x.hours_likely,0);tr.append(el('td',i.req.id),el('td',i.req.title+' ['+i.status+']'),el('td',i.fit?i.fit.fit:''),el('td',i.status=='dropped'?0:hrs),el('td',q));t.append(tr)}c.append(t);
 if(p.findings.length){const f=el('div');f.append(el('b','Reviewer findings'));for(const x of p.findings)f.append(el('div',x.severity+': '+x.message,x.severity=='blocker'?'b':'w'));c.append(f)}
 if(p.questions.length){const f=el('div');f.append(el('b','Ask the client'));for(const x of p.questions)f.append(el('div','- '+x.question));c.append(f)}
 const who=el('input');who.placeholder='Your name';const ap=el('button','Approve this version');const out=el('span');
 ap.onclick=async()=>{const r=await j('/projects/'+P()+'/approve',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({approver:who.value})});out.textContent=r.ok?' approved':' '+(r.d.detail||'error');if(r.ok){const pr=await j('/projects/'+P()+'/proposal');pre.textContent=pr.d}};
 const pre=el('pre');pre.style.whiteSpace='pre-wrap';c.append(who,' ',ap,out,pre);pkg.append(c)}
</script>"""
