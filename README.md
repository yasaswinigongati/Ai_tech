# AI Tech Consultant

One system that knows the product, handles the inbox, and turns meetings into scopes of work.
Three services. Tasks 2 and 3 call Task 1 over HTTP only.

| | What | Port | Folder |
|---|---|---|---|
| 1 | **Knowledge Brain**: crawls a help center (text and screenshots), stays fresh daily, answers with sources or says "I don't know", sends unknown questions to a human expert | 8001 | `task1_brain` |
| 2 | **Inbox Agent**: drafts replies from Brain facts, learns from every human edit, earns autonomy for safe kinds of email and loses it when quality drops | 8002 | `task2_inbox` |
| 3 | **Meeting to Scope**: team of agents turns transcripts into scope, hours and a proposal; a follow-up meeting shows what changed and what to quote extra; a human approves first | 8003 | `task3_scope` |

All three are Python (the brief allows this if TypeScript is not your language). Free stack: SQLite, local embeddings (fastembed), Gemini free tier. Claude plugs in by changing one env var.

## Run it
```bash
cp .env.example .env        # paste a free key from https://aistudio.google.com/apikey
./run.sh                    # creates a venv, installs, starts all three
# first time only, fill the memory (polite: ~1.5s per page):
cd task1_brain && python -m brain.cli crawl --limit 30      # remove --limit for the full help center
```
Open http://localhost:8001 (chat), :8002 (inbox), :8003 (scope). API docs at `/docs` on each.

## Test
```bash
make test        # 40 tests, no network and no key needed
```
Evals need a key and a crawled memory. See `EVALS.md`.

## Where things are
`DESIGN.md` problem, choices, diagram, what breaks. `EVALS.md` how it was measured. `AI_LOG.md` how AI was used.
`task1_brain/API.md` how another developer calls the Brain.
