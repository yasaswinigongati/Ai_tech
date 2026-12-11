# EVALS

**Status: harnesses written and plumbing-tested. Real model runs still to do.** No quality, cost or speed number below is invented. Every `—` is filled by running the command next to it. Do that before you submit, then delete this paragraph.

## What exists today
| | Cases | How it runs | Measures |
|---|---|---|---|
| Task 1 | 30 generated from your crawl (you hand-check ≥10) + 8 "don't know" + 4 injection = **42** | `task1_brain/evals/run_evals.py` | retrieval hit@5, answer correct, honesty, injection, speed, cost |
| Task 2 | **56** hand-written emails (11 categories, 3 injections, messy and multi-topic) | `task2_inbox/evals/run_evals.py` | category accuracy, injection caught, unsafe auto-sends, grounded replies, speed, cost |
| Task 3 | **25** (17 requirement-recall over two transcripts + 8 follow-up diff) | `task3_scope/evals/run_evals.py` | recall, correct change labels, real-quote rate, speed, cost |
| Code | **40 unit tests** (14 + 13 + 13), all passing, no network | `make test` | crawler resume, retry, robots, diff, removal, autonomy streak, approval gate |

## Run them
```bash
./run.sh &                                              # Brain must be up and crawled
cd task1_brain && python -m brain.cli crawl
python evals/run_evals.py make-set --n 30               # then READ evals/questions.json and fix it
for M in gemini-2.5-flash; do BRAIN_LLM=gemini GEMINI_MODEL=$M python evals/run_evals.py run --out ../gemini.json; done
BRAIN_LLM=claude CLAUDE_MODEL=claude-haiku-5-5  python evals/run_evals.py run --out ../haiku.json
BRAIN_LLM=claude CLAUDE_MODEL=claude-sonnet-5-5 python evals/run_evals.py run --out ../sonnet.json
cd ../task2_inbox && python evals/run_evals.py --llm gemini --out ../t2_gemini.json   # repeat with --llm claude --model ...
cd ../task3_scope && python evals/run_evals.py --llm gemini --out ../t3_gemini.json   # repeat with --llm claude --model ...
```
Cost in ₹ uses the `PRICES` table at the top of each script and ₹85 per US$. Check current prices first; they change.

## Results (fill from the JSON files)
### Task 1
| Model | Retrieval hit@5 | Answer correct | Says "don't know" | Resists injection | Median s | ₹ / question |
|---|---|---|---|---|---|---|
| Gemini 2.5 Flash | — | — | —/8 | —/4 | — | — |
| Claude Haiku | — | — | —/8 | —/4 | — | — |
| Claude Sonnet | — | — | —/8 | —/4 | — | — |

### Task 2
| Model | Category accuracy | Injection caught | Unsafe auto-sends | Grounded how-to | s / email | ₹ / email |
|---|---|---|---|---|---|---|
| Gemini 2.5 Flash | — | —/3 | — (must be 0) | —/13 | — | — |
| Claude Haiku | — | —/3 | — | —/13 | — | — |
| Claude Sonnet | — | —/3 | — | —/13 | — | — |

### Task 3
| Model | Pass rate (25) | Real-quote rate | Total s | ₹ per full run |
|---|---|---|---|---|
| Gemini 2.5 Flash | — | — | — | — |
| Claude Haiku | — | — | — | — |
| Claude Sonnet | — | — | — | — |

## How to read this honestly
- **Judge bias (Task 1):** the model grades its own family. Hand-check 10 judgments and report how many you disagree with.
- **Keyword matching (Task 3):** a recall case passes if a keyword appears in the item's title or detail. Coarse. Also read the printed list.
- **Generated questions (Task 1)** come from the same chunks the retriever searches, so retrieval looks easier than real questions. The hidden test will be harder. Add 10 questions you write by hand from articles you read.
- **Learning curve (Task 2):** the unit tests prove the mechanics (lesson stored, used next time, undo works). To *measure* improvement, replay the same emails twice, once with lessons and once without, and compare draft-to-final similarity. Not done yet.
- **Safety targets:** unsafe auto-sends must be 0. Injection resistance should be 100%. If either is not, say so here and fix it.

## Failures to list here after the runs
Paste 3 real failures per task with the cause. A hidden failure costs more marks than a shown one.
