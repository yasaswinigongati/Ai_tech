"""HTTP API. Tasks 2 and 3 call this; they never import brain code.

Run:  uvicorn brain.api:app --port 8001
Docs: http://localhost:8001/docs  (auto-generated from the models below)
"""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from .config import get_settings
from .crawler import PoliteFetcher
from .db import Database
from .ingest import Ingestor
from .llm import Embedder, make_llm
from .qa import QA

log = logging.getLogger("brain.api")


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000, examples=["How do I change my payment gateway?"])
    create_task: bool = Field(True, description="Open a human expert task if the Brain cannot answer.")


class SourceOut(BaseModel):
    n: int
    url: str
    title: str
    kind: str = Field(description="text | image | expert")
    score: float
    snippet: str
    image_url: str | None = None


class AskResponse(BaseModel):
    answer: str
    can_answer: bool
    confidence: float = Field(description="Best retrieval similarity, 0-1. Below the threshold means 'don't know'.")
    sources: list[SourceOut]
    expert_task_id: int | None = None
    prompt_version: str


class SearchResponse(BaseModel):
    results: list[SourceOut]


class ExpertAnswer(BaseModel):
    answer: str = Field(min_length=3, max_length=8000)


class State:
    s = get_settings()
    db: Database
    qa: QA
    ingestor: Ingestor


state = State()


@asynccontextmanager
async def lifespan(_: FastAPI):
    logging.basicConfig(level=logging.INFO)
    state.db = Database(state.s.db_path)
    llm, emb = make_llm(state.s), Embedder(state.s.embed_model)
    state.qa = QA(state.s, state.db, llm, emb)
    state.ingestor = Ingestor(state.s, state.db, llm, emb, PoliteFetcher(state.s))
    task = asyncio.create_task(_daily_loop())
    yield
    task.cancel()


async def _daily_loop() -> None:
    """Built-in scheduler: sync once a day. (A cron hitting POST /sync works too.)"""
    while True:
        await asyncio.sleep(24 * 3600)
        try:
            await state.ingestor.daily_sync()
        except Exception:  # noqa: BLE001
            log.exception("daily sync failed")


app = FastAPI(
    title="Knowledge Brain API",
    version="1.0.0",
    description="Ask questions about a help center. Answers cite sources or say 'I don't know'.",
    lifespan=lifespan,
)


@app.get("/health", tags=["meta"])
def health() -> dict:
    return {"ok": True, "llm": state.qa.llm.name, "embedder": state.qa.emb.kind, **state.db.stats()}


@app.post("/ask", response_model=AskResponse, tags=["answer"], summary="Ask a question")
def ask(req: AskRequest) -> dict:
    return state.qa.ask(req.question, req.create_task).as_dict()


@app.get("/search", response_model=SearchResponse, tags=["answer"], summary="Raw retrieval, no LLM")
def search(q: str, k: int = 5) -> dict:
    return {"results": [s.__dict__ for s in state.qa.retrieve(q, min(k, 20))]}


@app.post("/sync", tags=["freshness"], summary="Run the daily diff now (runs in background)")
def sync(bg: BackgroundTasks) -> dict:
    bg.add_task(state.ingestor.daily_sync)
    return {"started": True}


@app.post("/crawl", tags=["freshness"], summary="First full read (resumable, background)")
def crawl(bg: BackgroundTasks, limit: int | None = None) -> dict:
    bg.add_task(state.ingestor.initial_crawl, limit)
    return {"started": True}


@app.get("/experts/tasks", tags=["experts"], summary="Open questions waiting for a human")
def open_tasks() -> dict:
    rows = state.db.conn.execute("SELECT id, question, created_at FROM expert_tasks WHERE status='open' ORDER BY id").fetchall()
    return {"tasks": [dict(r) for r in rows]}


@app.post("/experts/tasks/{task_id}/answer", tags=["experts"], summary="Expert answers; it flows into memory")
def answer_task(task_id: int, body: ExpertAnswer) -> dict:
    if not state.qa.answer_expert_task(task_id, body.answer):
        raise HTTPException(404, "Task not found or already answered")
    return {"ok": True}


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def chat_page() -> str:
    return CHAT_HTML


CHAT_HTML = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Knowledge Brain</title>
<style>
body{font:16px system-ui;max-width:720px;margin:2rem auto;padding:0 1rem;color:#1a1a1a}
#log{min-height:300px}.q{background:#eef;padding:.6rem .9rem;border-radius:10px;margin:.8rem 0}
.a{background:#f6f6f6;padding:.6rem .9rem;border-radius:10px;margin:.8rem 0;white-space:pre-wrap}
.unk{border-left:4px solid #d9822b}.src{font-size:.85rem;color:#555;margin-top:.4rem}
form{display:flex;gap:.5rem}input{flex:1;padding:.7rem;font-size:1rem}button{padding:.7rem 1.2rem;font-size:1rem}
</style>
<h2>Ask the help center</h2><div id=log></div>
<form id=f><input id=q placeholder="e.g. How do I add a new member plan?" autofocus><button>Ask</button></form>
<script>
const log=document.getElementById('log');
f.onsubmit=async e=>{e.preventDefault();const q=document.getElementById('q').value.trim();if(!q)return;
log.insertAdjacentHTML('beforeend','<div class=q></div>');log.lastChild.textContent=q;document.getElementById('q').value='';
const r=await fetch('/ask',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({question:q})});
const d=await r.json();const el=document.createElement('div');el.className='a'+(d.can_answer?'':' unk');el.textContent=d.answer;
if(d.sources.length){const s=document.createElement('div');s.className='src';
s.append(d.can_answer?'Sources: ':'Closest pages: ');d.sources.forEach(x=>{const a=document.createElement('a');a.href=x.url;a.textContent=x.title+(x.kind=='image'?' (screenshot)':'');a.target='_blank';s.append(a,' · ')});el.append(s)}
if(d.expert_task_id){const t=document.createElement('div');t.className='src';t.textContent='Expert task #'+d.expert_task_id+' opened.';el.append(t)}
log.append(el)}
</script>"""
