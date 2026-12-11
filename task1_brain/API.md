# Knowledge Brain API

Base URL: `http://localhost:8001`. Interactive docs with every field: `/docs`.
No login (add a reverse proxy with auth before exposing it).

## Ask a question
```bash
curl -s localhost:8001/ask -H 'content-type: application/json' \
  -d '{"question": "How do I change my payment gateway?"}'
```
```json
{
  "answer": "1. Open Admin > Settings > Payment Gateways ...",
  "can_answer": true,
  "confidence": 0.81,
  "sources": [{"n": 1, "url": "https://...", "title": "Payment gateways", "kind": "text", "score": 0.81,
               "snippet": "...", "image_url": null}],
  "expert_task_id": null,
  "prompt_version": "qa-v2"
}
```
- `can_answer=false` means the Brain does not know. It never guesses. `answer` then says so, `sources` are the
  closest pages, and (unless you pass `"create_task": false`) `expert_task_id` points to a task for a human.
- `kind: "image"` sources are screenshots; `image_url` is the picture and `snippet` is what it shows.
- `kind: "expert"` sources are answers a human expert gave earlier.
- `confidence` is the best retrieval similarity (0 to 1). Below `BRAIN_MIN_SCORE` (default 0.55) the Brain refuses without calling the model.

## Search without the model
`GET /search?q=refund+policy&k=5` returns ranked chunks only. Cheap and fast. Use it when you want to do your own reasoning.

## Keep it fresh
| Call | What it does |
|---|---|
| `POST /crawl?limit=50` | First full read. Polite (1.5s between requests, robots.txt, backoff). Resumable: stop and call again, finished pages are skipped. |
| `POST /sync` | The daily diff. Reads the sitemap, fetches only new or changed pages, removes pages that are gone. Runs in the background. |
| `GET /health` | Model name, embedder, counts of pages, chunks, images, queue. |

The same from a terminal: `python -m brain.cli crawl|sync|stats|ask "..."`. The server also runs a sync every 24 hours;
a cron job calling `POST /sync` is more reliable in production.

## Human experts
```bash
curl localhost:8001/experts/tasks                       # open questions
curl -X POST localhost:8001/experts/tasks/3/answer -H 'content-type: application/json' \
     -d '{"answer": "Yes. Go to Settings > Add-ons and enable Flux."}'
```
The answer is stored as memory immediately; the next person asking gets it with `kind: "expert"`.

## Errors
`422` bad input (question shorter than 3 or longer than 2000 characters). `404` unknown expert task or already answered.
If the model provider is down, `/ask` returns `500`; callers should retry or fall back to a human. The Inbox Agent does the latter.
