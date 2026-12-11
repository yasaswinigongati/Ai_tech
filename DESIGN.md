# DESIGN

> **Draft written with an AI tool.** The facts below match the code. Before you submit, rewrite sections 1, 2 and 3 in your own words, and make sure you can explain every choice in the live review. The brief says "the problem in your own words" and it will be checked.

## 1. The problem
A small business used to pay a developer $2,000 for a website change. Now an owner can get most of it from Cursor or Claude for $200. Code got cheap. What is still slow and costs the consultant's time is the work around the code: knowing the product, answering every customer email correctly, and turning a rambling client meeting into a scope someone can quote.

Three jobs, one shared memory. If the product knowledge is wrong, the emails are wrong and the scopes are wrong. So the Knowledge Brain is built first and the other two ask it, over HTTP.

## 2. Architecture

```
                  ┌───────────────────────────────────────────────┐
 help center ───► │ TASK 1  Knowledge Brain  (:8001)              │
 sitemap, pages,  │ crawl → captions (vision) → embed → SQLite    │
 screenshots      │ daily diff: add / update / remove             │
                  │ /ask  /search  /sync  /experts/tasks          │ ◄── human expert answers
                  └───────▲───────────────────────────▲───────────┘     flow back into memory
                          │ POST /ask                  │ POST /ask
        ┌─────────────────┴──────────┐      ┌─────────┴──────────────────────┐
        │ TASK 2  Inbox Agent (:8002)│      │ TASK 3  Meeting to Scope (:8003)│
 email ►│ classify → facts → draft   │      │ extract → merge → fit(Brain) →  │◄ transcripts
        │ human sends/edits/discards │      │ clarify → estimate → review →   │
        │ lessons + autonomy rules   │      │ proposal;  follow-up: diff      │
        └────────────┬───────────────┘      └────────────────┬───────────────┘
                     ▼                                       ▼
              human approves                        human approves (named)
```
Rule: Tasks 2 and 3 never import Task 1 code. Each has its own small model client and its own database.

## 3. Features chosen and why

**Task 1 – Knowledge Brain**
- *Resumable polite crawl.* Every URL is a row in a queue table; one request at a time, 1.5s apart, robots.txt obeyed, backoff on 429/503. If it dies, run it again and it continues. Reason: a first read that hammers a small company's server is a bad first impression for any client.
- *Screenshots are memory.* Each informative image is captioned by a vision model, stored as its own chunk, and linked to its article. Decorative images are skipped to save cost. Reason: in help centers the screenshot often holds the setting name.
- *Daily diff, not a rebuild.* Compare sitemap `lastmod` to memory; fetch only what changed; confirm by content hash; remove what vanished. Removed pages are deleted from search, not hidden. Safety valve: if more than half the pages disappear, or the sitemap is empty, the sync refuses and raises an error. A broken sitemap must not wipe the memory.
- *Honest "I don't know".* Two gates: retrieval score below 0.55 refuses without calling the model; the model must also say it can answer from the sources. Unparseable output counts as "don't know".
- *Expert loop.* Unknown question → task → expert answer → stored as memory with `kind=expert`. The same question is not asked twice.

**Task 2 – Inbox Agent**
- *Facts from the Brain, never from the model's head.* The draft prompt says: use only FACTS; if none, say you are checking and follow up. Brain down → same behaviour, no crash.
- *Learns from edits.* When a human changes a draft, the agent extracts one general rule ("always offer a screen-share for setup questions"), stores it per category, and puts the active ones in the next prompt. Duplicates are skipped. Every rule has an **Undo** button, which is how a bad lesson is rolled back.
- *Autonomy, with definitions.* "Same kind" = same (category, topic). "Unchanged" = ≥ 0.98 text similarity ignoring whitespace and case, so even a fixed typo counts as a change. 20 in a row earns autonomy; one edit resets to 0. Only `how_to` and `account_access` can ever go autonomous. Refunds, complaints, quotes, new projects, billing and follow-ups never do, because a wrong auto-reply there costs money or trust. Even when autonomous, an email is held for a human if the Brain was not confident or the email looks like it is giving the agent orders.
- *Losing autonomy.* About 10% of autonomous drafts are held back as spot checks. If a spot check is edited or discarded, autonomy for that kind is revoked at once and the streak restarts. There is also a manual kill switch.
- *Injection guard.* The classifier flags emails that try to instruct the agent; those skip the Brain and go to a human.

**Task 3 – Meeting to Scope**
- *Seven roles, one job each:* Extractor, Consolidator, Product-fit checker (asks the Brain "is there already a setting for this?"), Clarifier, Estimator, Reviewer, Writer, plus a Matcher for follow-up meetings. Each returns a validated type, so a bad model reply fails in one place.
- *Long transcripts:* split on speaker turns into ~6,000-character chunks with 2 turns of overlap, extract per chunk, merge after.
- *Evidence must be real.* Every requirement carries a client quote. Code checks the quote exists in the transcript. A requirement whose quote cannot be found is a **blocker** and cannot be approved until a human confirms the client asked for it. Reason: an invented requirement in a client proposal is the worst failure here.
- *Follow-up meeting:* match new requests against the approved scope, then mark each as unchanged, changed, dropped, or new. Anything new *after approval* becomes **extra**, quoted separately. Only changed and new items are re-estimated. A new version needs a new human approval.
- *Human gate.* `GET /proposal` returns 403 until a named person approves that version.

## 4. Features dropped and why
- **TypeScript for Task 2.** Not enough time to write and test two languages in one day. No 10% bonus.
- **Real email (IMAP/Gmail).** Emails are posted to an API. Connecting a mailbox adds OAuth work and no new thinking.
- **Knowledge graph.** Vector search is enough for hundreds of articles. A graph would add hours and I could not show it helps.
- **Auth and multi-tenant isolation.** The brief says "any business could plug in", but one database per business is the simple answer for now. No login on any API yet.
- **Speech-to-text.** Transcripts are text. Recording and transcribing is the student's own step.
- **Fine-tuning.** Self-improvement is prompt-level (lessons), because it can be undone with one click. A fine-tuned model cannot.

## 5. Model choices
Free default is Gemini Flash (reads images, no GPU, fast). Claude is a drop-in for every step through one env var. The brief wants each choice backed by 20 to 30 evals; the numbers go in `EVALS.md` after the runs. Plan:
- *Answer and draft* (Task 1, 2): compare Gemini Flash, Claude Haiku, Claude Sonnet on the same questions. Choose the cheapest that holds quality. The expensive model is used only where a wrong answer costs more than the model.
- *Classify, extract* (cheap, high volume): smallest model that passes.
- *Estimate, review, proposal* (Task 3): stronger model, because these are read by clients and mistakes cost money.
- *Embeddings:* local `bge-small`, free, no per-call cost.

## 6. What breaks (honest)
- **Not yet run on the real help center.** The sandbox this was built in could not reach the Brilliant Directors site, so the HTML extraction (generic selectors for `article`, `main`, `h1`, breadcrumbs) is tested on a fake site only. It may need tuning to their markup.
- **Vision captioning is untested against a real model** for the same reason.
- **Eval numbers do not exist yet.** The harnesses are written and plumbing-tested with a fake model; those numbers are not results.
- Topic slugs come from the model. If it calls one subject `payment_gateway` and later `stripe_setup`, the streaks split and autonomy is earned more slowly. That fails safe, but slow.
- Exact-substring quote checking will flag a correct requirement if the transcript was paraphrased or has speech-to-text errors. That blocks, it does not hide, but it adds human work.
- The Matcher is one model call. A wrong match shows up as a wrong "changed" or "extra" label. The human sees the quote beside each line.
- Brute-force vector search is fine for thousands of chunks, slow for millions.
- The built-in daily timer starts 24 hours after the server starts; a real cron job is better.
- Hash embedder fallback (used when the model cannot download) is much weaker. `/health` shows which embedder is active.
- Transcript parser needs `Speaker: text` lines.

## 7. What I would build next
Measure the Inbox Agent's improvement over weeks on real mail. A mailbox connector. A confidence score on every scope item. Per-tenant databases and login. A reranker after retrieval. Re-crawl of images only when the image URL changes. A "why was this auto-sent" audit page.
