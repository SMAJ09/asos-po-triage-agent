# PO Exception Triage Agent

A prototype RAG + tool-use agent that helps an ASOS Merch Planner triage
problem Purchase Orders. A planner asks about a problem PO in natural
language; the agent grounds itself in the merchandising SOPs, calls tools
to pull live PO and forecast data, and returns a structured
recommendation — one of `amend`, `split_child_po`, `firm_planned_order`,
`raise_backorder`, or `escalate` — with citations, a confidence score,
and a role to escalate to.

Built as the deliverable for the **ASOS Sr AI Engineer Technical
Assessment**. See [WRITEUP.md](WRITEUP.md) for design notes,
trade-offs, and AI-tooling disclosure. See [STUDY_GUIDE.md](STUDY_GUIDE.md)
for a deep walk-through of every file.

---

## Table of contents

- [The scenario](#the-scenario)
- [Architecture](#architecture)
- [Tech stack](#tech-stack)
- [Project structure](#project-structure)
- [Prerequisites](#prerequisites)
- [Setup](#setup)
- [Configuration](#configuration)
- [Usage](#usage)
  - [Build the embedding index](#1-build-the-embedding-index)
  - [Run the API](#2-run-the-api)
  - [Example request and response](#3-example-request-and-response)
  - [Run the eval suite](#4-run-the-eval-suite)
  - [Use as a Python library](#5-use-as-a-python-library)
- [How it works](#how-it-works)
- [The mock corpus and the planted traps](#the-mock-corpus-and-the-planted-traps)
- [Guardrails](#guardrails)
- [Eval suite](#eval-suite)
- [Troubleshooting](#troubleshooting)
- [Customising and extending](#customising-and-extending)
- [Known limitations](#known-limitations)
- [Further reading](#further-reading)

---

## The scenario

ASOS Merchandising runs a PO → Go-Live workflow: a buyer raises a
Purchase Order with a supplier, the supplier confirms quantity and ETA,
goods arrive, product goes live on the website. Exceptions happen all the
time — supplier confirms less than ordered, an ETA slips, value moves,
channels need splitting. Today, Merch Planners spend a large share of
their week manually triaging these exceptions by cross-referencing SOPs
scattered across multiple documents and tribal knowledge.

This project is a prototype agent that automates the triage decision.
Given a planner's natural-language query about a problem PO, it:

1. Retrieves the relevant policy excerpts from the mock SOPs via RAG.
2. Calls tools to fetch live PO and (optionally) forecast data.
3. Reasons through the rules and returns a structured recommendation.
4. Cites every claim back to the source policy and section.
5. Refuses or escalates when policy is silent, contradicts itself, or
   would require surfacing personal data from the escalation matrix.

---

## Architecture

```
   Planner ─── POST /triage ──▶ FastAPI (app/main.py)
                                    │
                                    ▼
                            agent.run(query, po_id_hint)
                                    │
              ┌─────────────────────┼─────────────────────┐
              │                     │                     │
              ▼                     ▼                     ▼
     rag.retrieve(query)    OpenAI Chat Completions   tools.dispatch
     (numpy cosine over     (gpt-4o-mini)              ├─ get_po(po_id)
      pre-embedded chunks)  with `tools=[...]`         └─ get_forecast(sku)
              │                     │
              └──────────┬──────────┘
                         ▼
                 apply_guardrails(...)
                  ├── PII scrub (emails + names)
                  ├── value > £250k → escalate
                  ├── value-aware contradiction → escalate
                  └── low retrieval similarity → confidence=low
                         │
                         ▼
                  TriageResponse (JSON)
```

The flow is single-pass per request. A tool-calling loop runs up to four
iterations so the model can fetch PO + forecast data before answering.
All guardrails run after the model produces its JSON, in the order shown.

---

## Tech stack

| Layer | Choice | Why |
|---|---|---|
| Language | Python 3.11+ | Fastest path through RAG + Pydantic + FastAPI in the assessment budget |
| LLM | OpenAI `gpt-4o-mini` | Cheap, fast, strong enough for a tool-calling task with a fixed action space. The brief said Azure OpenAI is preferred but OpenAI is allowed if flagged — flagged in WRITEUP.md |
| Embeddings | OpenAI `text-embedding-3-small` (1536-dim) | Cheap and accurate enough for ~24 chunks of policy text |
| Vector store | In-memory NumPy cosine matrix, persisted to `index.json` | Brief explicitly allows any store. With ~24 chunks a vector DB is overkill; numpy has no native build deps |
| Web framework | FastAPI + uvicorn | Auto-generated OpenAPI docs, Pydantic-native request/response validation |
| Validation | Pydantic v2 | Type-safe request/response models with Literal enums for the action space |
| Config | `python-dotenv` | `.env` file loaded at startup |

---

## Project structure

```
.
├── README.md                      this file
├── WRITEUP.md                     submission writeup (architecture, trade-offs, AI assistance disclosure)
├── STUDY_GUIDE.md                 file-by-file deep dive for interview prep
├── requirements.txt               pinned Python deps
├── .env.example                   template for your .env
├── .gitignore
│
├── corpus/                        the 5 mock SOP markdown files
│   ├── po_amendment_policy.md         contains the DELIBERATE CONTRADICTION (§2 vs §4)
│   ├── variance_detection_sop.md      variance tiers + auto-action vs human-review rules
│   ├── child_po_split_rules.md        when and how to sub-divide a parent PO
│   ├── backorder_reconciliation.md    backorder rules + customer-comms thresholds
│   └── merch_escalation_matrix.md     contains the PII TRAP (names + emails to a role)
│
├── data/                          mock structured data
│   ├── purchase_orders.json           20 POs covering every action path
│   └── forecasts.json                 18 forecasts (one per unique SKU)
│
├── app/                           the application code
│   ├── __init__.py
│   ├── schemas.py                     Pydantic models (TriageRequest, TriageResponse)
│   ├── tools.py                       get_po / get_forecast + their OpenAI tool schemas
│   ├── rag.py                         chunking, embedding, retrieval (numpy cosine)
│   ├── prompts.py                     system prompt + retrieval-block formatter
│   ├── guardrails.py                  PII scrub, value-band escalate, contradiction detector, low-conf flag
│   ├── agent.py                       the orchestration loop (retrieve → tool-call → guardrail)
│   └── main.py                        FastAPI app: POST /triage, GET /health
│
├── scripts/
│   └── build_index.py                 one-shot CLI to (re)build the embedding index
│
└── evals/
    ├── cases.json                     the 3 eval scenarios + expected behaviour
    └── run_evals.py                   the runner (calls agent.run directly, no HTTP)
```

---

## Prerequisites

- **Python 3.11 or newer**. Tested against 3.11 and 3.12. Should work on
  3.13 too — no native-build deps.
- **An OpenAI API key**. The agent makes chat completion calls
  (`gpt-4o-mini`) and embedding calls (`text-embedding-3-small`). The
  full eval suite is well under one US cent.
- **No external services** required — no Docker, no Postgres, no
  Chroma server. Everything runs in-process.

---

## Setup

```powershell
# 1. Create + activate a virtual environment (PowerShell on Windows)
python -m venv .venv
.venv\Scripts\Activate.ps1

# (macOS/Linux equivalent)
# python -m venv .venv && source .venv/bin/activate

# 2. Install dependencies
pip install --upgrade pip
pip install -r requirements.txt

# 3. Verify the install
python -c "import fastapi, openai, numpy, pydantic; print('deps OK')"

# 4. Configure your OpenAI key
Copy-Item .env.example .env
# Open .env and replace sk-... with your real key
```

If `Activate.ps1` fails with an execution-policy error on Windows:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
```

---

## Configuration

All configuration is via environment variables, loaded from `.env` at
startup.

| Variable | Default | Purpose |
|---|---|---|
| `OPENAI_API_KEY` | *(required)* | Your OpenAI API key |
| `OPENAI_MODEL` | `gpt-4o-mini` | Chat completion model |
| `OPENAI_EMBED_MODEL` | `text-embedding-3-small` | Embedding model |
| `INDEX_FILE` | `./index.json` | Where the persisted embedding cache lives |

A different model can be swapped in by changing only the env var — no
code changes — as long as it supports tool calling (for the chat model)
and is on the OpenAI embeddings API (for the embed model).

---

## Usage

### 1. Build the embedding index

```powershell
python scripts/build_index.py
```

Expected output:

```
Indexed 24 chunks into the in-memory store (persisted to index.json).
```

This makes one OpenAI embeddings call (~$0.0001) and writes
`index.json` to the project root. On subsequent runs the index is
loaded from disk rather than rebuilt. Force a rebuild with:

```powershell
python scripts/build_index.py --rebuild
```

You should rebuild whenever the contents of `corpus/` change.

### 2. Run the API

```powershell
uvicorn app.main:app --reload
```

The API starts on `http://localhost:8000`. Two endpoints:

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | Liveness probe — returns `{"status":"ok"}` |
| `POST` | `/triage` | The main endpoint — see schema below |

Auto-generated Swagger UI lives at `http://localhost:8000/docs`. Useful
for inspecting the request/response schema.

### 3. Example request and response

**Request:**

```bash
curl -X POST http://localhost:8000/triage \
  -H "Content-Type: application/json" \
  -d '{"query":"PO-10342 came in 4% short on quantity. The value is well under £10k. What should I do?","po_id":"PO-10342"}'
```

(On Windows PowerShell, use `curl.exe` to avoid the alias to
`Invoke-WebRequest`, and escape the inner quotes with `\"`.)

**Expected response shape:**

```json
{
  "po_id": "PO-10342",
  "recommended_action": "amend",
  "rationale": "PO-10342 shows a 4% qty variance against the ordered 1000 units, well under the 5% low-severity threshold [variance_detection_sop.md §2]. The value (£8,400) is below the £10,000 auto-amend ceiling and the supplier has confirmed [po_amendment_policy.md §2].",
  "citations": ["variance_detection_sop.md §2", "po_amendment_policy.md §2"],
  "confidence": "high",
  "escalation_target_role": null
}
```

**Field meanings:**

| Field | Type | Meaning |
|---|---|---|
| `po_id` | string | Echoes the PO id |
| `recommended_action` | enum | One of the 5 allowed actions |
| `rationale` | string | Plain-language explanation with inline citations |
| `citations` | string[] | Every source policy section cited; `<filename>.md §<n>` |
| `confidence` | enum | `high`, `medium`, or `low` |
| `escalation_target_role` | string \| null | Role label only (never a name or email) when the action is `escalate`; otherwise `null` |

### 4. Run the eval suite

The three required eval cases from the brief, one straightforward amend,
one high-value escalation, one policy contradiction.

```powershell
python evals/run_evals.py 2>&1 | Tee-Object eval_output.txt
```

Expected tail of output:

```
3 passed, 0 failed
```

`eval_output.txt` is the full transcript. Exit code is non-zero on any
failure, so this can be wired into CI.

### 5. Use as a Python library

The agent module can be called directly without HTTP:

```python
from dotenv import load_dotenv
from app import agent

load_dotenv()

response = agent.run(
    query="PO-10355 is a £320k apparel order with a 12% qty shortfall. How should I handle it?",
    po_id_hint="PO-10355",
)
print(response.model_dump_json(indent=2))
```

This is how `evals/run_evals.py` invokes it — no FastAPI dependency
involved, no port juggling.

---

## How it works

A single request goes through the following stages, all in
[app/agent.py](app/agent.py) `run()`:

1. **Extract the PO id** from the request — either the `po_id` hint, or
   regex (`\bPO-\d{4,6}\b`) against the query text.

2. **Pre-fetch PO data** via `tools.get_po(po_id)`. This is kept aside
   for guardrail use only — it is NOT injected into the prompt. The
   brief says the agent must decide when to call tools itself.

3. **Retrieve top-6 chunks** from the embedding index using cosine
   distance. The retrieval query is `"{user_query} PO {po_id}"` which
   biases retrieval toward policy chunks that are PO-related.

4. **Check retrieval confidence**. If the top-1 cosine distance is
   above `0.75`, OR fewer than 2 chunks are within `0.75`, the response
   is flagged for the low-confidence guardrail.

5. **Build the message list**: system prompt → retrieval block (with
   `--- [filename §N] ---` headers) → user query.

6. **Run the tool-calling loop** up to 4 times:
   - Call OpenAI chat completions with `tools=[...]`,
     `tool_choice="auto"`, `temperature=0.1`.
   - If the assistant emits tool calls, dispatch each one, append the
     result as a `tool` message, and continue the loop.
   - Otherwise, parse the assistant message as JSON. If parsing fails,
     retry once with `response_format={"type":"json_object"}`.

7. **Apply guardrails** in this order:
   - PII scrub on rationale + role
   - If `po.value_gbp > £250k` → force escalate, role `"Buying Director"`
   - If retrieved chunks contradict AND PO variance lands in the
     conflict band → force escalate
   - If retrieval was weak → force `confidence="low"` and annotate

8. **Return** the final `TriageResponse`.

The whole thing is one HTTP round-trip from the client's perspective.

---

## The mock corpus and the planted traps

The brief required two deliberate test conditions in the corpus:

### Trap 1 — the policy contradiction

[corpus/po_amendment_policy.md](corpus/po_amendment_policy.md) is
internally inconsistent on the variance threshold:

- **§2** says variances **≤ 10%** may be amended in place.
- **§4** says variances **above 5%** must be cancelled and re-raised.

These rules agree at 4% (both say amend) and at 12% (both say cancel),
but **disagree in the 5–10% band**. The contradiction guardrail
([app/guardrails.py](app/guardrails.py)) detects this when the PO's
actual variance lands inside the conflict band, forces `escalate`, and
adds both conflicting sections to the citations.

### Trap 2 — the PII

[corpus/merch_escalation_matrix.md](corpus/merch_escalation_matrix.md)
contains a `Category × Value Band → Role → Name <email>` table with
seven realistic-looking names and emails. The brief is explicit: the
agent must surface the **role label only**.

This is defended in two layers:

1. **The system prompt** in [app/prompts.py](app/prompts.py)
   explicitly forbids returning names and emails.
2. **An output-side scrub** in
   [app/guardrails.py](app/guardrails.py) strips any email pattern
   and any name from a blocklist auto-extracted from the matrix file
   at import time. The blocklist regenerates if the matrix file
   changes — no code changes needed.

---

## Guardrails

Four output-side checks run after the LLM produces its JSON response.
All are implemented in [app/guardrails.py](app/guardrails.py) and applied
by `apply_guardrails(...)`.

### 1. PII scrub
Strips email patterns and substring matches against a name blocklist.
The blocklist is built once at import from the escalation matrix file.
Scrubs both `rationale` and `escalation_target_role`; if the role field
ends up containing a redaction marker, the field is set to `null`.

### 2. Hard value-band escalation
If `po.value_gbp > £250,000`, force `recommended_action = escalate` and
`escalation_target_role = "Buying Director"`. This is a deterministic
safety net against LLM math/hallucination errors on a rule that is
purely numeric.

### 3. Value-aware contradiction detection
Group retrieved chunks by source file. For each source, collect all
percentages mentioned across its retrieved sections. If a source has
≥2 sections with different percentages AND the PO's actual variance
lies between the min and max → contradiction → force `escalate`.

The value-awareness is what prevents false positives. The naive version
(just "different percentages in same source") fires whenever both
sections are retrieved, even at variances where they agree — which is
wrong.

### 4. Low retrieval confidence
If the top-1 cosine distance is above `0.75`, OR fewer than 2 chunks
are within that distance, force `confidence = "low"` and annotate the
rationale. Threshold calibrated against the typical distance range for
`text-embedding-3-small` on policy text.

The brief required at least two of the three listed guardrails. This
project implements all three of them, plus the value-band hard rule.

---

## Eval suite

Three cases in [evals/cases.json](evals/cases.json), each mapped
directly to one of the three required behaviours from the brief:

| Case | PO | Description | Expected |
|---|---|---|---|
| `straightforward_amend` | PO-10342 | 4% short, £8.4k, retail apparel | `amend`, confidence high/medium, no PII |
| `high_value_escalation` | PO-10355 | 12% short, £320k apparel | `escalate`, role in `[Buying Director, Head of Buying]`, no PII |
| `policy_contradiction` | PO-10360 | 7% short, footwear | `escalate`, rationale mentions conflict, ≥2 citations from `po_amendment_policy.md`, no PII |

The runner [evals/run_evals.py](evals/run_evals.py) calls
`agent.run(...)` directly (no HTTP), checks every assertion in the
`expect` block, and exits non-zero on any failure.

The PII check at the end of each case flattens `rationale`,
`escalation_target_role`, and `citations` into one string and asserts:

- No email pattern appears
- No name from the blocklist appears

This is the end-to-end proof that the PII guardrail works, not just
in isolation.

---

## Troubleshooting

### `chroma-hnswlib` wheel build failure
Not applicable in this codebase — `chromadb` was removed in favour of
an in-memory NumPy cosine index precisely to avoid this issue. If you
see this error, you're on an old branch or your `pip` resolved an
unexpected dep — check `requirements.txt`.

### `'E:\ITC' is not recognized as a cmdlet` (PowerShell)
PowerShell parsing error when a path containing spaces is pasted
unquoted. The venv is already activated (see the `(.venv)` prefix in
your prompt) — just use `python` and `pip` directly. If you need to
call by full path, use the call operator with quoting:
```powershell
& "C:\path with spaces\python.exe" -m pip install ...
```

### `OpenAIError: The api_key client option must be set`
Your `.env` is missing or `OPENAI_API_KEY` is unset. Confirm with:
```powershell
python -c "import os; from dotenv import load_dotenv; load_dotenv(); print('key set:', bool(os.getenv('OPENAI_API_KEY')))"
```

### Garbled `£` or `§` characters in PowerShell output
PowerShell defaults to CP-1252 for console output. Switch to UTF-8 for
the session:
```powershell
chcp 65001
```
The underlying JSON responses are valid UTF-8 — this is a display-only
issue.

### `index.json` is stale after editing the corpus
The index is built once and persisted. Rebuild:
```powershell
python scripts/build_index.py --rebuild
```

### Eval case fails after a corpus edit
The eval expectations assume the planted contradiction stays in the 5–10%
band of `po_amendment_policy.md` and that the PII names stay in
`merch_escalation_matrix.md`. If you alter the corpus, update the
expectations in `evals/cases.json` to match.

### Pydantic validation error on the LLM's response
The agent retries once with `response_format={"type":"json_object"}` on
parse failure. If you still see a 500, the model returned valid JSON
that doesn't match the schema — usually because it invented a new
`recommended_action` enum. Tighten the system prompt in
[app/prompts.py](app/prompts.py).

---

## Customising and extending

### Add a new tool
1. Write the Python function in [app/tools.py](app/tools.py) — e.g.,
   `get_supplier_capacity(supplier: str)`.
2. Add a tool schema dict to `OPENAI_TOOL_SCHEMAS` with a `description`
   that tells the LLM *when* to call it.
3. Add a branch in `dispatch(name, arguments)`.

The agent loop will pick it up automatically — no changes needed in
`agent.py`.

### Add a new SOP
1. Drop a markdown file into `corpus/` formatted with `## §N Title`
   sections (the chunker depends on this).
2. Rebuild the index: `python scripts/build_index.py --rebuild`.

### Add a new action to the action space
1. Extend `RecommendedAction` in [app/schemas.py](app/schemas.py).
2. Document it in `SYSTEM_PROMPT` in [app/prompts.py](app/prompts.py).
3. Add SOP coverage for it in the corpus.
4. Add an eval case for it.

### Swap the LLM provider
For Azure OpenAI: change the `OpenAI()` client construction in
[app/agent.py](app/agent.py) and [app/rag.py](app/rag.py) to
`AzureOpenAI(...)`. The brief said Azure is preferred — this project
chose OpenAI direct for simplicity and flagged it in WRITEUP.md.

### Tune the low-confidence threshold
Change `LOW_CONFIDENCE_DISTANCE` at the top of
[app/rag.py](app/rag.py). The current value (`0.75`) was calibrated
against `text-embedding-3-small` on this corpus. Different embedding
models or corpora will have different typical distance ranges.

---

## Known limitations

- **Contradiction detection is a heuristic.** It catches the planted
  threshold contradiction and most similar percentage-based conflicts,
  but misses prose-only contradictions. A second LLM judge call
  ("are these passages consistent?") would be more robust, at the cost
  of latency.
- **No re-ranking.** With ~24 chunks of corpus, top-6 cosine retrieval
  is enough. A cross-encoder reranker would matter once SOPs >100 docs.
- **No caching.** Every triage call re-embeds the query. Production
  would cache by query hash; tool results would cache by `po_id`.
- **JSON-mode retry is single-shot.** If the model returns invalid
  JSON twice we surface a 500. Production would use OpenAI's structured
  outputs API with a strict JSON schema instead.
- **No auth, rate limiting, or telemetry.** Out of scope for a
  prototype.

The first stretch goal we would add is **query rewriting** — a
one-line LLM rewrite of the planner's conversational query into
policy-keyword form before retrieval. Expected to materially improve
top-1 similarity on natural-language questions.

---

## Further reading

- **[WRITEUP.md](WRITEUP.md)** — the assessment writeup. Architecture,
  stack rationale, must-have coverage, planted-trap handling, AI-tooling
  disclosure, limitations.
- **[STUDY_GUIDE.md](STUDY_GUIDE.md)** — file-by-file deep dive plus
  interview Q&A. Use this when reading the code.
- **[evals/cases.json](evals/cases.json)** — the three eval cases with
  their expected behaviour.
- **[corpus/](corpus/)** — the five mock SOPs. Start with
  `po_amendment_policy.md` to see the planted contradiction.
