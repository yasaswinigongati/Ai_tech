"""Inbox Agent HTTP API + one simple review screen.   Run: uvicorn inbox.api:app --port 8002"""
from __future__ import annotations

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from .agent import InboxAgent
from .brain_client import HttpBrain
from .llm import make_llm
from .models import Email
from .store import Store


class Resolve(BaseModel):
    final_body: str | None = Field(None, description="What the human actually sent. null = discard the draft.")


class S:
    agent: InboxAgent
    store: Store


s = S()


@asynccontextmanager
async def lifespan(_: FastAPI):
    s.store = Store(os.getenv("INBOX_DB", "inbox.sqlite3"))
    s.agent = InboxAgent(make_llm(), HttpBrain(), s.store, draft_llm=make_llm(model=os.getenv("DRAFT_MODEL")))
    yield


app = FastAPI(title="Inbox Agent", version="1.0.0", lifespan=lifespan)


@app.post("/emails", tags=["inbox"], summary="Submit an email, get a draft")
def submit(email: Email) -> dict:
    draft, draft_id = s.agent.process(email)
    return {"draft_id": draft_id, **draft.model_dump()}


@app.post("/drafts/{draft_id}/resolve", tags=["inbox"], summary="Human sent it as-is, edited it, or discarded it")
def resolve(draft_id: int, body: Resolve) -> dict:
    try:
        return s.agent.record_outcome(draft_id, body.final_body)
    except KeyError:
        raise HTTPException(404, "unknown draft")


@app.get("/drafts/pending", tags=["inbox"])
def pending() -> dict:
    rows = s.store.conn.execute(
        "SELECT d.id,d.email_id,d.category,d.topic,d.draft_body,d.audit FROM drafts d WHERE outcome='pending' ORDER BY id DESC LIMIT 50"
    ).fetchall()
    return {"drafts": [dict(r) for r in rows]}


@app.get("/lessons", tags=["learning"], summary="What the agent has learned (each can be undone)")
def lessons() -> dict:
    return {"lessons": [dict(r) for r in s.store.conn.execute("SELECT * FROM lessons ORDER BY id DESC")]}


@app.post("/lessons/{lesson_id}/disable", tags=["learning"], summary="Undo a lesson")
def disable(lesson_id: int) -> dict:
    if not s.store.set_lesson_status(lesson_id, "disabled"):
        raise HTTPException(404, "unknown lesson")
    return {"ok": True}


@app.get("/autonomy", tags=["learning"], summary="Which kinds of email may send on their own")
def autonomy() -> dict:
    return {"kinds": [dict(r) for r in s.store.conn.execute("SELECT * FROM autonomy ORDER BY streak DESC")]}


@app.post("/autonomy/{category}/{topic}/revoke", tags=["learning"], summary="Kill switch")
def revoke(category: str, topic: str) -> dict:
    s.agent.autonomy.revoke(category, topic, "manually revoked")
    return {"ok": True}


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def page() -> str:
    return PAGE


PAGE = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Inbox Agent</title>
<style>
body{font:16px system-ui;max-width:860px;margin:1.5rem auto;padding:0 1rem;color:#1a1a1a}
.card{border:1px solid #ddd;border-radius:10px;padding:1rem;margin:1rem 0}
textarea{width:100%;min-height:150px;font:15px system-ui;padding:.6rem;box-sizing:border-box}
input,button{font-size:1rem;padding:.5rem .8rem}input.w{width:100%;box-sizing:border-box;margin:.2rem 0}
.tag{display:inline-block;background:#eef;border-radius:6px;padding:.1rem .5rem;font-size:.85rem;margin-right:.3rem}
.warn{background:#fff1e0}.good{background:#e6f6ea}.muted{color:#666;font-size:.9rem}
</style>
<h2>Inbox Agent</h2>
<div class=card><b>New email</b>
<input class=w id=from placeholder="From (customer@example.com)"><input class=w id=subj placeholder=Subject>
<textarea id=body placeholder="Paste the customer email"></textarea><button onclick=submitEmail()>Draft a reply</button></div>
<div id=out></div>
<details><summary>What the agent has learned</summary><div id=learn class=muted></div></details>
<script>
async function j(u,o){const r=await fetch(u,o);return r.json()}
async function submitEmail(){
 const e={id:'m'+Date.now(),sender:from.value||'x@x.com',subject:subj.value,body:body.value};
 const d=await j('/emails',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(e)});
 const c=document.createElement('div');c.className='card '+(d.needs_human?'':'good');
 const meta=document.createElement('div');
 for(const t of [d.category,d.topic,d.brain_answered?'facts found':'no facts']){const s=document.createElement('span');s.className='tag';s.textContent=t;meta.append(s)}
 const why=document.createElement('div');why.className='muted';why.textContent=d.reason+(d.sources.length?' · sources: '+d.sources.join(', '):'');
 const ta=document.createElement('textarea');ta.value=d.body;
 const send=document.createElement('button');send.textContent='Send';
 const drop=document.createElement('button');drop.textContent='Discard';
 const res=document.createElement('span');res.className='muted';
 send.onclick=async()=>{const r=await j('/drafts/'+d.draft_id+'/resolve',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({final_body:ta.value})});res.textContent=' '+r.outcome+(r.lesson_id?' · learned a new rule':'');loadLearn()};
 drop.onclick=async()=>{const r=await j('/drafts/'+d.draft_id+'/resolve',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({final_body:null})});res.textContent=' discarded'};
 c.append(meta,why,ta,send,' ',drop,res);out.prepend(c)}
async function loadLearn(){const l=await j('/lessons');const a=await j('/autonomy');
 learn.textContent='';for(const x of l.lessons){const p=document.createElement('div');p.textContent='['+x.category+'] '+x.rule+' ('+x.status+')';
 if(x.status=='active'){const b=document.createElement('button');b.textContent='Undo';b.onclick=async()=>{await j('/lessons/'+x.id+'/disable',{method:'POST'});loadLearn()};p.append(' ',b)}learn.append(p)}
 for(const k of a.kinds){const p=document.createElement('div');p.textContent=k.category+'/'+k.topic+': '+k.state+', streak '+k.streak+'/20';learn.append(p)}}
loadLearn();
</script>"""
