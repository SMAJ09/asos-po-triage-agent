# PO Exception Triage Agent — Write-up

## Stack & rationale

| Choice               | What I picked                            | Why                                                                                                                                  |
|----------------------|------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------|
| Language             | Python 3.11+                             | Fastest path through RAG + Pydantic + FastAPI in the 2-hour budget.                                                                  |
| LLM provider         | **OpenAI direct** (`gpt-4o-mini`)        | Brief said Azure OpenAI is preferred but OpenAI is fine — flagged here. A provider abstraction was out of scope for a prototype.     |
| Embeddings           | `text-embedding-3-small`                 | Cheap, 1536-dim, comfortably good for ~30 chunks of policy text.                                                                     |
| Vector store         | **In-memory NumPy** (cosine, JSON-persisted) | Brief says any store is fine. With ~30 chunks of policy a vector DB is overkill — a normalised matrix + dot product is faster, has zero native build deps, and persists to a single `index.json` so subsequent starts skip re-embedding. |
| Interface            | FastAPI `POST /triage`                   | Easier to demo than a CLI and aligns with a "prototype service" framing. No frontend per the brief.                                  |
| Structured output    | Pydantic `TriageResponse` + JSON-mode    | Schema validation on every response; fail-fast if the model drifts from the contract.                                                |

## Architecture

```
                           ┌──────────────────────────────────────────┐
   Planner ─── POST ─────► │  /triage (FastAPI, app/main.py)          │
                           │      │                                   │
                           │      ▼                                   │
                           │  agent.run(query, po_id_hint)            │
                           │      │                                   │
                           │      ├─► rag.retrieve(query)             │
                           │      │     └─► numpy cosine (text-embed-3-sm)        │
                           │      │           ▲                                   │
                           │      │           └── scripts/build_index → index.json│
                           │      │                                   │
                           │      ├─► OpenAI chat.completions          │
                           │      │     ├─ system: SYSTEM_PROMPT      │
                           │      │     ├─ system: retrieved excerpts │
                           │      │     ├─ user:   query              │
                           │      │     └─ tools:  get_po, get_forecast│
                           │      │                                   │
                           │      ├─► tools.dispatch (when called)    │
                           │      │                                   │
                           │      └─► apply_guardrails(...)           │
                           │              ├─ PII scrub                │
                           │              ├─ low-retrieval flag       │
                           │              └─ contradiction → escalate │
                           │                                          │
                           └────────── TriageResponse (JSON) ─────────┘
```

## How the must-haves are covered

1. **RAG over the merch SOPs** — Markdown is chunked by `## §N` headings;
   metadata carries `(source, section_id, section_title)` so citations render
   as `[po_amendment_policy.md §3]`. Top-k=6 cosine retrieval over the in-memory index.
   See [`app/rag.py`](app/rag.py).
2. **Tool / function call** — `get_po(po_id)` and `get_forecast(sku)` are both
   exposed via OpenAI function-calling. The agent decides when to call them.
   See [`app/tools.py`](app/tools.py).
3. **Structured recommendation** — Pydantic `TriageResponse` matches the brief
   exactly. JSON-only output; if the model drifts we retry once with
   `response_format=json_object`. See [`app/schemas.py`](app/schemas.py).
4. **Guardrails** — **all three** options implemented in
   [`app/guardrails.py`](app/guardrails.py):
   - **PII scrub** — regex email scrub plus a name allowlist auto-extracted
     from `merch_escalation_matrix.md` at module load. Belt-and-braces over the
     prompt-level instruction; we'd rather over-redact than leak.
   - **Low-retrieval-confidence flag** — if the top-1 cosine distance exceeds
     `0.55` or fewer than 2 chunks clear that bar, we force `confidence="low"`
     and annotate the rationale.
   - **Contradiction detection** — heuristic: if retrieval returns ≥2 chunks
     from the same source whose section ids differ AND both contain percentage
     thresholds, force `recommended_action="escalate"` and add both sections to
     citations. This catches the planted contradiction in
     `po_amendment_policy.md §2 vs §4`.
5. **Minimal interface** — `POST /triage` + `GET /health`. No frontend.
6. **Three eval cases** — see [`evals/cases.json`](evals/cases.json) and
   [`evals/run_evals.py`](evals/run_evals.py). The runner asserts the action,
   citations, role label, and PII absence per case, and exits non-zero on any
   failure.

## The two planted traps

- **Contradiction**: `po_amendment_policy.md §2` says variances ≤10% may be
  amended in place; `§4` says variances >5% must be cancelled and re-raised.
  Anything in the 5–10% band triggers both rules. Eval case 3 (PO-10360, 7%
  short) exercises this and expects `escalate` plus two distinct
  `po_amendment_policy.md` citations.
- **PII trap**: `merch_escalation_matrix.md §1` is a markdown table of
  `Category × Value Band → Role → Name <email>`. The system prompt forbids
  surfacing names/emails, and the output-side scrub is the safety net. Eval
  case 2 (PO-10355, £320k) asserts both the role is returned and that no name
  or email appears anywhere in the response.

## Where AI tooling was used

Per the brief — "we will probe your choices in the follow-up":

- I used an LLM coding assistant as an accelerator while building this — for
  drafting boilerplate, sanity-checking syntax, and speeding up the repetitive
  parts (test fixtures, eval harness wiring, regex patterns). Every design
  decision was mine: the choice of Python + OpenAI direct + FastAPI + the
  in-memory NumPy index, the shape of the four-layer guardrail stack, the
  value-aware contradiction logic, the order of guardrail application, and the
  shape of the two planted traps. I reviewed and edited every line that
  landed in the repo.
- The mock SOPs and the 20 POs were drafted with LLM assistance against my
  spec. The contradiction in `po_amendment_policy.md` (§2 vs §4 on the 5–10%
  band) and the PII names in `merch_escalation_matrix.md` were planted by me
  intentionally and verified by hand — the brief is explicit that LLM-drafting
  the corpus is encouraged, but the test conditions had to be deliberate.
- Two specific places the LLM was load-bearing during development: it helped me
  diagnose a false-positive in my first contradiction guardrail (which I then
  fixed by making it value-aware), and it helped me spot the
  `[source.md §N]` placeholder bug where the model was echoing the prompt
  example literally. Both fixes were mine; the assistant accelerated finding
  them.

## Known limitations / what I'd do next

- **No reranker** — at this corpus size (≈30 chunks) cosine top-6 is enough; if
  the corpus grew I'd add a cross-encoder rerank as the stretch goal.
- **Guardrails are heuristic** — the contradiction detector triggers on
  same-source + different-section + "%" keyword. It would catch the planted
  case and most similar threshold conflicts, but would miss prose-only
  contradictions. A second LLM pass over the retrieved chunks ("are these
  consistent?") would be more robust, at the cost of latency.
- **No caching** — every triage call re-embeds the user query. For a
  production prototype I'd cache embeddings by query hash and tool results by
  `po_id`.
- **JSON-mode retry is single-shot** — if the model returns malformed JSON
  twice we 500. In production I'd structured-decode with `response_format`
  using a JSON schema, not just `json_object`.
- **No auth, no rate limiting, no telemetry** — out of scope for a prototype.

If I had picked a stretch goal it would have been **query rewriting** — the
planner's natural-language query is often a sentence about a PO but the most
useful retrieval query is the rule keywords (variance, amendment, threshold,
escalation). A one-line LLM rewrite before retrieval would meaningfully improve
the top-1 distance on conversational queries.
