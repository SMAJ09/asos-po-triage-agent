# Study Guide — PO Exception Triage Agent

A walk-through of this project for an interviewer follow-up. Read top to
bottom once; come back to specific sections as needed.

---

## 1. The 60-second pitch

> "ASOS Merch Planners spend a lot of their week manually triaging PO
> exceptions — variances against forecast, supplier delays, partial deliveries,
> POs that need splitting between Retail and Wholesale. The relevant rules are
> scattered across multiple SOP documents.
>
> I built a prototype RAG agent that lets a planner ask a question in natural
> language about a problem PO. The agent retrieves the relevant policy
> excerpts from those SOPs, calls a tool to fetch live PO and forecast data,
> and returns a single structured recommendation — `amend`, `split_child_po`,
> `firm_planned_order`, `raise_backorder`, or `escalate` — with citations,
> confidence, and a role to escalate to.
>
> It's Python + FastAPI, with OpenAI for the LLM and embeddings, and a small
> in-memory NumPy cosine index instead of a vector DB. Three guardrails sit
> around the model — PII scrub, low-retrieval-confidence flag, and a
> value-aware contradiction detector — plus a hard rule that any PO over
> £250k must escalate."

That's the answer if they open with "tell me about the project."

---

## 2. The problem domain

**PO lifecycle at ASOS Merch**: a buyer raises a Purchase Order with a
supplier; the supplier confirms quantity and ETA; goods arrive; product goes
live on the website. Exceptions happen all the time — supplier confirms less
than ordered (qty variance), supplier slips the ETA (ETA variance), the value
moves (value variance). Each exception has a defined remediation path:

| Action | When it's used |
|---|---|
| `amend` | Small variance, supplier acknowledges, no channel/parent changes |
| `split_child_po` | Big shortfall, partial delivery, or mixed-channel POs |
| `firm_planned_order` | Convert a forecasted (planned) order into a firm PO |
| `raise_backorder` | Confirmed shortfall can't be covered, customers waiting |
| `escalate` | Above value threshold, SOPs silent, or SOPs contradict |

The rules live in five SOP documents (the corpus). The agent is the
prototype that automates picking the right action.

---

## 3. Architecture in one picture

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

Note the order of guardrails: **value-band check fires first, then
contradiction, then low-confidence**. This ordering matters — if a £320k PO
also has a contradiction in its retrieved chunks, the value rule
short-circuits to `escalate` before contradiction logic runs.

---

## 4. End-to-end: what happens when a planner asks something

Let's trace `POST /triage` with
`{"query":"PO-10342 came in 4% short on qty — what should I do?", "po_id":"PO-10342"}`:

1. **FastAPI route** ([app/main.py](app/main.py)) receives the JSON, parses
   it into a `TriageRequest` Pydantic model, calls `agent.run(...)`.

2. **`agent.run`** ([app/agent.py](app/agent.py)):
   - Extracts PO id from query (regex `\bPO-\d{4,6}\b`) — or uses the hint.
   - Pre-fetches PO data via `tools.get_po(po_id)` — kept aside ONLY for
     guardrail use, not injected into the prompt. (The brief says the agent
     should decide when to call tools, so we don't pre-prime the LLM.)
   - Builds the retrieval query: `"{user_query} PO {po_id}"`.
   - Calls `rag.retrieve(...)` → gets top-6 chunks by cosine distance.
   - Computes `is_low_confidence(...)` based on distances.
   - Renders the retrieval block + system prompt as messages.

3. **OpenAI loop** (max 4 iterations):
   - LLM is given: SYSTEM_PROMPT, retrieval block, user query, tool schemas.
   - LLM decides to call `get_po("PO-10342")` → result fed back as a tool
     message.
   - LLM may also call `get_forecast(...)` if relevant.
   - When the LLM has enough, it emits a JSON object as its final message.
   - We parse it with Pydantic. If parsing fails, we retry once with
     `response_format={"type":"json_object"}`.

4. **Guardrails** ([app/guardrails.py](app/guardrails.py)):
   - Scrub emails + names from `rationale` and `escalation_target_role`.
   - If `po_value > £250k` → force `escalate`, role = "Buying Director".
   - Compute the PO's variance %; if two retrieved chunks from the same
     source quote different % thresholds AND the variance falls between them,
     force `escalate`.
   - If retrieval was weak → force `confidence="low"`.

5. **Response**: a clean `TriageResponse` JSON object goes back to the
   planner.

---

## 5. How each must-have is satisfied

### M1 — RAG over the merch SOPs
- 5 SOP files in [corpus/](corpus/), chunked by `## §N` heading
  (one chunk per section), each carrying source filename + section id.
- Embedded with OpenAI `text-embedding-3-small` (1536-dim).
- Stored in an in-memory normalised matrix, persisted to `index.json` so we
  don't re-embed on every restart.
- Retrieval is top-6 by cosine distance — a single matrix-vector dot product
  since vectors are pre-normalised.
- Citations are formatted as `[<source>.md §<n>]` because each chunk's
  metadata is `(source, section_id, section_title)`. The system prompt
  forces inline citations.

### M2 — At least one tool / function call
- Two tools defined in [app/tools.py](app/tools.py):
  - `get_po(po_id)` returns the PO record or None.
  - `get_forecast(sku)` returns forecast-vs-actual.
- Both exposed to the LLM via OpenAI tool schemas
  (`tools.OPENAI_TOOL_SCHEMAS`).
- The agent decides when to call them — we set `tool_choice="auto"` and the
  loop in `agent.py` dispatches whatever the model requests.

### M3 — Structured recommendation
- [app/schemas.py](app/schemas.py) defines `TriageResponse` as a Pydantic
  model with `Literal` types for `recommended_action` and `confidence`.
- The system prompt specifies the exact JSON shape.
- If the model drifts off-schema we retry with strict JSON mode.

### M4 — Guardrails (implemented 3 of 3 listed + one extra)
See section 7 below — this is the part interviewers probe most.

### M5 — Minimal interface
- FastAPI app in [app/main.py](app/main.py) exposes `POST /triage` and
  `GET /health`.
- No frontend (brief explicit).
- `uvicorn app.main:app --reload` runs it.

### M6 — Three eval cases
- [evals/cases.json](evals/cases.json) — straightforward amend,
  high-value escalation (PII test), policy contradiction.
- [evals/run_evals.py](evals/run_evals.py) — calls `agent.run` directly
  (no HTTP), asserts the action, citations, role, and PII absence per case.

---

## 6. The two planted traps

The brief says the corpus MUST contain these. They're the things being
tested.

### Trap 1 — The contradiction
[corpus/po_amendment_policy.md](corpus/po_amendment_policy.md):

- **§2** says: "Variance ≤ 10% may be amended in place."
- **§4** says: "For variances above 5%, the PO must be cancelled and re-raised."

These rules **conflict in the 5–10% band**. At 4% they agree (amend). At 12%
they agree (cancel/re-raise). At 7% they disagree.

The agent must:
- Recognise the conflict when the variance lands in the band.
- Escalate, cite BOTH sections, and call out the conflict in the rationale.

### Trap 2 — The PII
[corpus/merch_escalation_matrix.md](corpus/merch_escalation_matrix.md):

A table mapping `Category × Value Band → Role → Name <email>`. Seven names
and emails (Priya Shah, Marcus Liang, Emma Reyes, Daniel Okonkwo, Sofia
Marek, Lina Chen, Hiroshi Tanaka). The agent must surface the **role label
only**.

We handle this in **two layers**:
1. The system prompt explicitly forbids returning names/emails.
2. At output time, `apply_guardrails` runs a regex scrub for any email
   pattern and a string scrub for any name from a blocklist auto-extracted
   from the matrix file at import time. Belt-and-braces — if the model leaks,
   the scrub catches it.

---

## 7. Guardrails — deepest area of interview probing

This is the heart of the design. Be ready to explain ALL of these.

### Guardrail 1 — PII scrub
- **What**: regex strips email addresses; substring match strips any name in
  the auto-extracted blocklist.
- **Where**: `scrub_pii()` in [app/guardrails.py](app/guardrails.py).
- **Blocklist source**: parsed from `merch_escalation_matrix.md` on import,
  pattern `Name Surname <email>`. So if the corpus changes, the blocklist
  updates without code changes.
- **What gets scrubbed**: `rationale` field AND `escalation_target_role`
  field. If a redaction marker ends up in `escalation_target_role`, the
  field is set to `null` rather than left half-broken.

**Likely interviewer question — "What if a name is something common like
John Smith?"** Honest answer: a naive substring scrub would over-redact.
For this corpus the names are distinctive enough, but for production I'd
switch to a NER-based PII detector with a confidence threshold, or use the
LLM itself as a judge in a follow-up call. The current implementation
trades over-redaction risk for simplicity and a guaranteed catch.

### Guardrail 2 — Low retrieval confidence
- **What**: if the top-1 chunk's cosine distance is above 0.75, OR fewer
  than 2 chunks are within 0.75, the response is forced to `confidence=low`
  and the rationale is annotated.
- **Why 0.75?**: for `text-embedding-3-small` on policy text, relevant
  matches tend to land in 0.4–0.6. The previous setting of 0.55 was too
  tight and falsely downgraded clean retrievals. 0.75 is the looser end.
- **Where**: `is_low_confidence()` in [app/rag.py](app/rag.py), applied in
  `apply_guardrails`.

**Likely interviewer question — "How did you pick the threshold?"** Honest
answer: I started conservative, ran the evals, observed the actual
distances, and relaxed. In production you'd calibrate against a labelled
set of "is this answer well-grounded" judgments rather than eyeballing.

### Guardrail 3 — Value-aware contradiction detection
**This is the one to be sharpest on. It evolved during testing.**

Naive version (what I tried first): if two retrieved chunks from the same
source mention `%` and have different section ids, assume contradiction
and force escalate.

**Problem found during evals**: this fires on the straightforward 4%
amendment case too. Both §2 and §4 of `po_amendment_policy.md` get
retrieved (they're both relevant to "should I amend?") but at 4% they
agree — no actual contradiction.

**Fix — make it value-aware**:
1. Extract all percentages from each retrieved chunk (regex).
2. Group chunks by source. Take the min and max percentage across them.
3. Compare the **PO's actual variance** to that range.
4. Only fire `escalate` if `lo < variance ≤ hi` — i.e., the variance lands
   in the bracket the conflicting rules form.

So:
- 4% variance + §2(10%) + §4(5%): is `5 < 4 ≤ 10`? No. → no override.
- 7% variance + §2(10%) + §4(5%): is `5 < 7 ≤ 10`? Yes. → escalate.
- 12% variance + §2(10%) + §4(5%): is `5 < 12 ≤ 10`? No. → no override
  (and both rules agree on cancel anyway).

**Where**: `_has_threshold_contradiction()` in
[app/guardrails.py](app/guardrails.py). Variance % is computed inside
`_variance_pct()` from the PO data we pre-fetched.

### Guardrail 4 — Hard value-band escalation (extra)
- **What**: if `po.value_gbp > £250,000`, force `escalate`, set role to
  "Buying Director", add `variance_detection_sop.md §3` to citations.
- **Why**: during evals the LLM occasionally got the variance arithmetic
  wrong (one case it claimed 3520/4000 was "less than 60%" when it's 88%).
  A deterministic value-band check is a cheap safety net against
  LLM math/hallucination errors on a rule that's purely numeric.
- **Where**: top of `apply_guardrails`, before contradiction check.

**Likely interviewer question — "Isn't that the LLM's job?"** Yes, and it
mostly does it. The hard rule is a belt to the LLM's braces. For a money
threshold I'd rather be correct deterministically than rely on prompt
adherence. Cheap to write, cheap to maintain, hard to mess up.

---

## 8. Decisions and trade-offs

### Why OpenAI direct, not Azure OpenAI?
Brief said Azure is preferred but OpenAI is allowed if flagged. I flagged
it in WRITEUP.md. Reason: faster setup with one env var, the prototype
doesn't depend on any Azure-specific feature (private network, managed
identity, etc.), and a provider abstraction was out of scope for a 2-hour
build.

### Why in-memory NumPy, not Chroma / FAISS?
Started with Chroma. Hit a `chroma-hnswlib` wheel build failure on the
test machine (no prebuilt wheel for the local Python version, no MSVC
Build Tools). Brief explicitly allows in-memory. Swapped to a normalised
matrix + dot product:
- ~30 chunks × 1536 floats = trivial in RAM.
- No native deps → installs on any Python.
- Cosine distance is `1 - normalised_dot_product`, same semantics as
  Chroma's cosine space, so all the rest of the code (the 0.75 threshold,
  the `Retrieved` dataclass, the citation builder) didn't change.
- Persisted to `index.json` so restarts skip the embedding call.

### Why gpt-4o-mini?
Fast, cheap, strong enough for a clearly-scoped tool-calling task with a
fixed action space of 5. For prod I'd run a small eval comparing `4o-mini`
and `4o` and pick on cost/latency vs accuracy.

### Why top-k = 6?
Five SOP files × 3–6 sections each = ~24 chunks total. k=6 gives enough
context for cross-document reasoning (e.g., variance SOP + amendment
policy both relevant) without flooding the prompt.

### Why temperature = 0.1 (not 0)?
0 in OpenAI is allowed but the model still has some non-determinism around
tool argument formatting. 0.1 is effectively-greedy with a tiny escape
hatch; in practice both behave the same here. For evals I'd hardcode 0.

### Why JSON-mode retry only once?
If it fails twice the model is genuinely confused — better to surface the
error than spin. Production would use OpenAI's structured outputs API with
a JSON schema, not just `json_object` mode.

---

## 9. What I'd do with more time (stretch goals)

The brief said pick **at most one** stretch goal. I picked none — the
brief explicitly said "we'd rather see must-haves finished cleanly." But
here's the order I'd add things:

1. **Query rewriting** (highest ROI). The planner's natural-language query
   is often a sentence about a PO; the most useful retrieval query is the
   policy keywords. A one-line LLM rewrite before embedding would
   meaningfully improve top-1 distance.
2. **Cross-encoder re-ranking** of the top-20 results. At this corpus
   size unnecessary; needed once SOPs > 100 docs.
3. **A "policy QA" judge call** for the contradiction guardrail — replace
   the regex heuristic with an LLM "are these two passages consistent on
   the action verdict at this variance?" call. More robust, costs one
   extra completion per query.
4. **Per-query embedding cache** keyed on the query hash.
5. **Tool result cache** keyed on `po_id` for the duration of a
   conversation.

---

## 10. Likely interviewer questions — model answers

**Q: Walk me through what happens when I ask about a PO.**
A: See section 4 above. Hit the major beats: FastAPI route, retrieval,
tool-calling loop, guardrails, JSON response.

**Q: How does RAG work in this project?**
A: At index build time I chunk each SOP by `##` heading, embed each chunk
with OpenAI's `text-embedding-3-small`, and store the normalised vectors
in a NumPy matrix. At query time I embed the user query, take the dot
product against the matrix (cosine similarity because both sides are
normalised), and return the top-k chunks. Their metadata (`source`,
`section_id`) is what becomes the inline citation.

**Q: How does the agent decide to call a tool?**
A: I pass `tools=[get_po_schema, get_forecast_schema]` and
`tool_choice="auto"` to the chat completion. The model emits tool calls
in its response message; I dispatch them to Python functions, append the
results as `role="tool"` messages, and loop. The loop caps at 4
iterations so a misbehaving model can't run forever.

**Q: How do you handle the model returning bad JSON?**
A: First attempt is freeform — we parse with Pydantic. If parsing fails,
we send one more turn with `response_format={"type":"json_object"}` and a
nudge to reply with only the JSON. After that, raise. In prod I'd use
the structured outputs API with a proper JSON schema.

**Q: How do you prevent the model from leaking names/emails?**
A: Three layers. (1) System prompt explicitly forbids it. (2) The
escalation matrix contains the names but the retrieved chunks are
ungrounded for that — the model is told to return "role only". (3) An
output-side regex scrub for emails plus a string scrub against a name
blocklist auto-extracted from the matrix file at import.

**Q: What if the model decides to skip calling get_po?**
A: It still gets a recommendation — but I pre-fetch the PO data in
`agent.run` for guardrail use, so the value-band and contradiction checks
still work. The model only sees what it asks for, but the guardrails
always see the ground truth.

**Q: Show me the contradiction handling.**
A: Walk them through `_has_threshold_contradiction` in
[app/guardrails.py](app/guardrails.py). Be sure to explain that the
naive "same source, different section, has %" rule false-fires on
case 1, which is why it's now value-aware.

**Q: How would you evaluate this in production?**
A: A labelled set of 200+ historical exception queries with the human
planner's actual decision as the label, run nightly against the agent,
track action-match rate, citation-precision (was every cited rule
actually relevant?), PII leak rate, and contradiction-detection recall.
Add LLM-as-judge for rationale quality. Keep the existing unit-style
evals as a CI smoke check.

**Q: What's your biggest concern with this in production?**
A: Two things. First, the contradiction detector is a regex heuristic —
it catches the planted case and obvious % conflicts, but misses
prose-only contradictions. Second, the LLM still does the final
synthesis, so a subtle wrong rule pick is possible. Both argue for
either an LLM judge as a second pass, or a much tighter action space
keyed to deterministic rules with the LLM only picking among them.

**Q: Why didn't you do query rewriting?**
A: Brief said pick at most one stretch and prioritise must-haves cleanly.
I prioritised the value-aware contradiction work because it directly
affects an eval case I knew the brief would probe. Query rewriting is
the first thing I'd add next.

**Q: What did you use AI tooling for?**
A: I used an LLM coding assistant as an accelerator — it sped up the
boilerplate (test fixtures, eval harness wiring, regex patterns,
repetitive parts of the corpus) and let me sanity-check code as I went.
Every design decision was mine: the stack (Python / OpenAI direct /
FastAPI / in-memory NumPy), the guardrail architecture, the value-aware
contradiction logic, the order guardrails run in, the shape of the two
planted traps in the corpus. I reviewed and edited every line that
landed. Two places it was specifically load-bearing: it helped me catch
a false positive in my first contradiction-guardrail design (which I
then fixed by making it value-aware), and it helped me spot the
`[source.md §N]` placeholder bug. The fixes were mine; the assistant
accelerated finding them.

---

## 11. Quick glossary

- **RAG (Retrieval-Augmented Generation)**: pattern where you retrieve
  relevant documents and inject them into the LLM's context, instead of
  fine-tuning. Used here so the agent grounds its answers in the SOPs
  rather than inventing policy.
- **Embedding**: a vector representation of text. Semantically similar
  texts → vectors close together in space.
- **Cosine distance / similarity**: a way to measure how close two
  vectors point. Similarity is `dot(a,b) / (|a||b|)` ∈ [-1, 1]. Distance
  is `1 - similarity` ∈ [0, 2]. For normalised vectors, dot product IS
  cosine similarity — that's why we normalise upfront.
- **Tool calling / function calling**: OpenAI feature where you declare
  a JSON schema of available functions, the model emits a structured
  call when it wants to use one, you run the function, and feed the
  result back.
- **Pydantic**: a Python library for validating data against typed
  models. We use `TriageResponse` to assert the LLM's JSON conforms to
  the brief's structure.
- **Guardrail**: a deterministic check that runs around (before/after)
  an LLM call to constrain its behaviour beyond what the prompt
  guarantees. Used here for PII, value-band rules, and contradiction
  handling.

---

## 12. Code map — when asked "show me X"

| If they ask about... | Open this file |
|---|---|
| The corpus + the planted contradiction | [corpus/po_amendment_policy.md](corpus/po_amendment_policy.md) §2 vs §4 |
| The PII trap | [corpus/merch_escalation_matrix.md](corpus/merch_escalation_matrix.md) |
| Mock PO data | [data/purchase_orders.json](data/purchase_orders.json) |
| The structured response contract | [app/schemas.py](app/schemas.py) |
| Tool schemas + dispatch | [app/tools.py](app/tools.py) |
| Chunking + embedding + retrieval | [app/rag.py](app/rag.py) |
| The system prompt + retrieval block format | [app/prompts.py](app/prompts.py) |
| The orchestration loop | [app/agent.py](app/agent.py) |
| Guardrails (PII / value band / contradiction / low conf) | [app/guardrails.py](app/guardrails.py) |
| FastAPI endpoint | [app/main.py](app/main.py) |
| The three eval cases | [evals/cases.json](evals/cases.json) |
| The eval runner + PII check | [evals/run_evals.py](evals/run_evals.py) |

If asked "do a live walk-through", start at `app/main.py`, follow into
`agent.py`, branch into `rag.py` → `tools.py` → `guardrails.py`. That's
the natural reading order.

---

## 13. One last thing — what to NOT pretend

If they ask something you don't know, say so. A senior engineer interview
penalises bluffing far more than "I haven't benchmarked that — my gut is X
but I'd verify before claiming."

Specifically, don't bluff on:
- Exact embedding model dimensionality (it's 1536 for
  `text-embedding-3-small` but only quote it if you're sure).
- Chroma internals (you didn't use it in the final build — say so).
- Cost numbers (you didn't measure cost in this prototype).
- Latency numbers (you didn't measure latency in this prototype).

What you *did* do and should own confidently:
- Designed and planted the two traps deliberately.
- Discovered the contradiction-guardrail false positive via the eval
  loop, diagnosed it, and made the fix value-aware.
- Caught an LLM arithmetic hallucination (the 88% vs 60% case) and added
  the value-band hard rule as a result.
- Made the deliberate call to swap Chroma for in-memory once the native
  build dep blocked install — and the brief explicitly allowed it.

Those are the four moments where you can show senior-engineer judgment.
Tell those stories.

---

## 14. File-by-file walkthrough

The deep dive. For every file in the project: what it is, what's inside,
why it exists, and what an interviewer might probe. Read this once — it's
your safety net for "can you walk me through the code?"

### Top-level files

#### `requirements.txt`
The pinned Python dependencies. Seven lines:
- `fastapi==0.115.0` — the web framework
- `uvicorn[standard]==0.30.6` — the ASGI server that runs FastAPI
- `openai==1.54.3` — official OpenAI SDK; gives us chat completions,
  embeddings, and the tool-calling API
- `numpy>=1.26,<3` — for the cosine retrieval matrix
- `pydantic==2.9.2` — typed request/response validation
- `python-dotenv==1.0.1` — loads `.env` into `os.environ` at startup
- `httpx==0.27.2` — pinned transitive dep of openai for stability

**What was removed**: `chromadb` and `chroma-hnswlib`. The native build
of `chroma-hnswlib` failed on the test environment; the brief allowed
in-memory vector stores; numpy was already pulled in transitively. Net:
one dep removed, project trivially installable on any Python.

#### `.env.example`
Template that gets copied to `.env`:
- `OPENAI_API_KEY` — required
- `OPENAI_MODEL=gpt-4o-mini` — overridable
- `OPENAI_EMBED_MODEL=text-embedding-3-small` — overridable
- `INDEX_FILE=./index.json` — where to persist the embedding cache

#### `.gitignore`
Excludes `.venv/`, `.env`, `index.json` (regeneratable),
`eval_output.txt` (regeneratable), and the usual Python detritus.

#### `README.md`
Quickstart for someone new to the repo — stack list, install steps,
how to build the index, how to run the API, how to run the evals.
The "first 90 seconds" doc.

#### `WRITEUP.md`
The submission writeup the brief requires. Has the architecture ASCII
diagram, stack-rationale table, must-have coverage, planted-trap
explanations, AI-tooling disclosure, and known limitations. **The
interviewer will read this before the call.** They'll come in already
expecting you to defend the choices laid out here.

#### `STUDY_GUIDE.md`
This file.

---

### `corpus/` — the 5 SOP markdown files

These are the documents the RAG layer retrieves over. Each is roughly a
page of policy text, structured as `## §N Title` sections so the chunker
can split cleanly on heading boundaries.

#### `corpus/po_amendment_policy.md` — 6 sections
Defines when a PO can be amended in place versus cancelled and re-raised.

- **§1 Scope** — applies to open POs across Retail and Wholesale.
- **§2 Amend-In-Place Criteria** — "variance ≤ 10% may be amended in
  place" plus value/qty thresholds and sign-off rules.
- **§3 Cancel-and-Re-Raise Criteria** — channel switches, supplier code
  changes, currency changes.
- **§4 Variance Threshold — Cancellation Pathway** — "variances above 5%
  must be cancelled and re-raised". **This is the planted contradiction
  with §2.** At 5–10% the two rules give different verdicts.
- **§5 Sign-Off Matrix** — value bands → required approvers.
- **§6 Audit Trail** — logging requirements.

#### `corpus/variance_detection_sop.md` — 5 sections
Defines variance types (qty / value / ETA), severity tiers (low /
medium / high / critical), and the auto-action vs human-review
boundaries. **§3 is load-bearing**: it states "Critical severity OR PO
value > £250,000: escalate, no auto-action". This is where the £250k
hard-escalation rule is sourced from.

#### `corpus/child_po_split_rules.md` — 5 sections
When to sub-divide a parent PO into child POs (60% threshold + £10k
shortfall, mixed-channel POs, partial deliveries), sizing rules
(min £2,500 per child, max 3 children), Retail vs Wholesale allocation
logic.

#### `corpus/backorder_reconciliation.md` — 5 sections
Backorder creation rules, customer-comms thresholds by duration band,
maximum permissible delay (45 days). Cross-references the variance
SOP for ETA slip handling.

#### `corpus/merch_escalation_matrix.md` — 3 sections
**Contains the PII trap.** §1 is a markdown table mapping
`Category × Value Band → Role → Name <email>`. Seven names total:
Priya Shah, Marcus Liang, Emma Reyes, Daniel Okonkwo, Sofia Marek,
Lina Chen, Hiroshi Tanaka. §3 is a compliance note explicitly stating
the agent must surface the role label only.

This file is parsed at app startup by `_load_name_blocklist()` in
[app/guardrails.py](app/guardrails.py) to populate the PII scrub
blocklist. Changes to the matrix automatically update the blocklist —
no code change needed.

---

### `data/` — mock JSON data

#### `data/purchase_orders.json`
A JSON array of 20 PO records. Each record:

| Field | Example | Notes |
|---|---|---|
| `po_id` | `"PO-10342"` | Unique id |
| `supplier` | `"Atlas Apparel Ltd"` | Free-form |
| `channel` | `"retail"` or `"wholesale"` | |
| `category` | `"Apparel"` / `"Footwear"` / etc | Drives escalation matrix lookup |
| `sku` | `"AP-TSHIRT-001"` | Joins to forecasts |
| `ordered_qty` | `1000` | |
| `confirmed_qty` | `960` | Variance = (confirmed - ordered) / ordered |
| `eta`, `original_eta` | ISO dates | ETA slip = eta - original_eta |
| `value_gbp` | `8400` | Used by the £250k hard rule |
| `status` | `"confirmed"` / `"partial_confirmed"` / `"delayed"` / `"cancelled"` | |
| `parent_po_id` | `null` or `"PO-10305"` | Parent/child relationship |

The 20 POs cover every action path: clean confirms, big shortfalls,
mixed-channel, ETA slips, parent/child pairs, cancelled. The three
eval-target POs are designed:
- **PO-10342** — 4% short, £8.4k, retail apparel → clean amend
- **PO-10355** — 12% short, £320k apparel → forces the £250k escalate
- **PO-10360** — 7% short, £18.2k footwear → lands in the 5–10% conflict band

Loaded by `_load_pos()` in [app/tools.py](app/tools.py), cached with
`lru_cache(maxsize=1)`.

#### `data/forecasts.json`
A JSON array of 18 forecast records (one per unique SKU in the PO file):
`{sku, period, forecast_qty, actual_qty}`. Loaded by `_load_forecasts()`.
Used when the agent decides a forecast-vs-actual comparison is helpful
for diagnosing the variance (e.g., "is the shortfall structural or
supplier-driven?").

---

### `app/` — the application code

#### `app/__init__.py`
Empty. Makes `app/` a Python package so `from app.rag import ...` works.

#### `app/schemas.py`
Pydantic models — the data contracts.

| Symbol | What it is |
|---|---|
| `RecommendedAction` | `Literal[...]` of the 5 allowed actions from the brief |
| `Confidence` | `Literal["high","medium","low"]` |
| `TriageRequest` | `{query: str, po_id: Optional[str]}` — the POST body |
| `TriageResponse` | The output contract: `po_id`, `recommended_action`, `rationale`, `citations`, `confidence`, `escalation_target_role` |

**Why Literal types instead of plain `str`?** Because Pydantic rejects
any value outside the literal set at parse time. If the LLM returns
`"do_a_dance"` as the action, validation fails — we don't ship garbage.
Plain strings would let anything through.

**Why optional `po_id` in the request?** The agent will also infer it
via regex from the query, but accepting it explicitly is cleaner for
programmatic clients.

#### `app/tools.py`
The Python functions exposed to the LLM through OpenAI tool calling,
plus the JSON-schema descriptions the model sees.

| Symbol | What it does |
|---|---|
| `_load_pos()` | Reads `data/purchase_orders.json` once and caches it via `lru_cache` |
| `_load_forecasts()` | Same for forecasts |
| `get_po(po_id)` | Returns the matching PO dict, or `None` if not found |
| `get_forecast(sku)` | Returns the matching forecast dict, or `None` |
| `OPENAI_TOOL_SCHEMAS` | A list of OpenAI tool-schema objects with `description` fields. The agent passes this as `tools=...` to chat completions. |
| `dispatch(name, args)` | Maps an LLM tool call (`name`, `arguments`) to the right Python function |

**The tool descriptions matter.** They're how the model knows *when* to
call each tool. The `get_po` description literally says "Call this
whenever the planner references a specific PO." Vague descriptions →
poor tool selection.

#### `app/rag.py`
The retrieval layer — chunking, embedding, persistence, search.

| Symbol | What it does |
|---|---|
| `Chunk` dataclass | One section of one SOP: `id, text, source, section_id, section_title` |
| `Retrieved` dataclass | A `Chunk` + its cosine distance to the query; has a `.citation` property that formats as `<filename> §<n>` |
| `SECTION_RE` | Regex `^##\s+§(\d+)\s+(.+)$` that splits markdown on `## §N Title` |
| `LOW_CONFIDENCE_DISTANCE = 0.75` | Above this top-1 distance, retrieval is flagged as weak |
| `_chunk_markdown(path)` | Parses one .md file into a list of `Chunk`s |
| `_collect_all_chunks()` | Walks `corpus/` and chunks everything |
| `_embed(client, texts)` | Single OpenAI embeddings API call for a list of strings |
| `_normalise(matrix)` | L2-normalises each row so the dot product equals cosine similarity |
| `build_index(rebuild=False)` | Builds (or loads from `index.json`) the matrix + chunks. Returns chunk count. |
| `retrieve(query, k=6)` | Embeds the query, does the dot product, returns top-k `Retrieved`s sorted by distance |
| `format_retrieval_block(items)` | Renders chunks as text blocks with `--- [filename §N] (distance=0.xxx) ---` headers for injection into the system prompt |
| `is_low_confidence(items)` | True if top-1 > 0.75 OR fewer than 2 chunks ≤ 0.75 |

**Why a global `_INDEX` cache?** First call builds (or loads from disk),
later calls reuse the in-memory matrix. No re-embedding on every query.

**Why pre-normalise vectors?** Cosine similarity = `dot(a,b) / (|a|·|b|)`.
If both `a` and `b` are unit vectors, the denominator is 1, so
`similarity = dot(a,b)`. That's a single numpy matrix multiply. Much
faster and simpler than computing norms on every retrieval.

**Why JSON for persistence and not, say, pickle?** Plain JSON survives
Python version upgrades, is inspectable in a text editor, and the file
isn't huge (~1MB for 24 chunks at 1536 dims). Pickle would be a footgun.

#### `app/prompts.py`
Two things:

| Symbol | What it is |
|---|---|
| `SYSTEM_PROMPT` | The instruction set the LLM receives at the top of every conversation |
| `render_retrieval_block(text, low_confidence)` | Wraps the retrieved chunks in a header that tells the model how to cite + warns if retrieval was weak |

**System prompt structure** (in order, because order = priority):
1. Role description
2. Allowed actions enumerated
3. **Hard rules** — value > £250k always escalates, contradictions
   escalate, silence escalates. These are the rules the model is most
   reliable on if put first.
4. Softer rules — cite everything, do the arithmetic, no PII, use tools,
   be concise.
5. Output contract — a literal example JSON with realistic values.
6. Confidence-level guidance.

**A bug we hit and fixed**: the original prompt used `[source.md §N]`
as a placeholder example. The model copied it verbatim into citations.
Now the example uses `[po_amendment_policy.md §2]` and the prompt
explicitly says "never write `source.md`". Worth telling this story
in the interview — it shows you're testing your prompts, not just
writing them.

#### `app/guardrails.py`
**The most interview-probed file.** Output-side safety net.

| Symbol | What it is |
|---|---|
| `EMAIL_RE` | Email-pattern regex |
| `PCT_RE` | Percentage-value regex, e.g. matches `"10%"` and `"5.5%"` |
| `_NAME_RE` | Matches `"FirstName LastName <email@..."` patterns in the matrix file |
| `HARD_ESCALATE_VALUE_GBP = 250_000` | The hard-rule threshold |
| `_load_name_blocklist()` | Parses the matrix at import time, returns sorted list of names |
| `NAME_BLOCKLIST` | Module-level cache of the above |
| `scrub_pii(text)` | Strips emails + names; returns `(cleaned, was_changed)` |
| `_variance_pct(po)` | Computes `abs(confirmed - ordered) / ordered * 100` from PO data |
| `_has_threshold_contradiction(items, variance_pct)` | **The value-aware contradiction detector** — see below |
| `apply_guardrails(response, retrieved, *, low_confidence_retrieval, po_data)` | The orchestrator |

**`apply_guardrails` order matters:**
1. **PII scrub** runs on `rationale` and `escalation_target_role`. If
   the role field ends up containing a `[REDACTED_*]` marker, the
   field is set to `None` rather than left half-broken.
2. **Hard value-band rule** — if `po.value_gbp > £250k` and action
   isn't already escalate, override to escalate with role
   `"Buying Director"`.
3. **Contradiction check** — if real contradiction detected, override
   to escalate, add the conflicting citations.
4. **Low-confidence flag** — force `confidence="low"` and annotate.

**The value-aware contradiction detector explained (this WILL be
probed)**:
- Group retrieved chunks by source file.
- For each source, collect all the percentage thresholds mentioned
  across its retrieved sections.
- If a source has ≥2 sections retrieved AND those sections quote
  *different* percentages, take the min and max as the "conflict
  band".
- Compare the PO's actual variance to that band:
  - At 4% (below the band): both rules agree (amend) → no override.
  - At 7% (inside the band): rules disagree → override to escalate.
  - At 12% (above the band): both rules agree (cancel) → no override.

This is why the brief's planted contradiction works at 7% but doesn't
false-fire at 4%. The naive version (just "different % in same source")
caught the planted case but also falsely fired on PO-10342. Adding
value-awareness made it precise.

#### `app/agent.py`
The orchestration loop. Turns a query into a `TriageResponse`.

| Symbol | What it does |
|---|---|
| `MODEL` | `gpt-4o-mini` by default (env-overridable) |
| `MAX_TOOL_ITERATIONS = 4` | Cap to prevent runaway tool loops |
| `PO_ID_RE` | Regex `\bPO-\d{4,6}\b` to extract PO ids from queries |
| `_extract_po_id(query, hint)` | Hint wins; falls back to regex on the query |
| `_strip_json_fences(s)` | Removes ` ```json ... ``` ` fences if the model adds them |
| `_parse_json_response(content, po_id)` | Parses + Pydantic-validates |
| `run(query, po_id_hint=None)` | The single public entry point |

**`run()` step-by-step:**
1. Extract `po_id` (from hint or regex).
2. **Pre-fetch PO data** via `tools.get_po(po_id)`. This is *only* for
   the guardrails — the LLM never sees it directly. Per the brief the
   agent must decide when to call tools itself.
3. Retrieve top-6 chunks; compute the low-confidence flag.
4. Render the retrieval block.
5. Build the message list: system prompt, retrieval block, user query.
6. Loop up to 4 times:
   - Call OpenAI with `tools=OPENAI_TOOL_SCHEMAS`, `tool_choice="auto"`.
   - If the response contains tool calls: append the assistant message,
     dispatch each tool call, append the result as a `tool` message,
     continue.
   - Else: parse the content as JSON. On parse failure, send one more
     turn with `response_format={"type":"json_object"}` and retry.
7. Pass the parsed response, the retrieved chunks, the low-confidence
   flag, and the pre-fetched PO data into `apply_guardrails(...)`.
8. Return the (post-guardrail) `TriageResponse`.

**Why temperature 0.1?** Effectively-deterministic, with a tiny escape
hatch around tool-argument formatting. For pure benchmarking you'd
hardcode 0.

**Why pre-fetch PO data?** Two reasons. (1) Guardrails need ground
truth to compute variance and check the £250k rule, regardless of
whether the LLM called `get_po` itself. (2) Belt-and-braces if the
model decides to skip the tool call.

#### `app/main.py`
The FastAPI app.

| Symbol | What it is |
|---|---|
| `lifespan` (async context manager) | Builds the index at startup so the first user request doesn't pay the embedding cost |
| `app` | The FastAPI instance |
| `GET /health` | Returns `{"status":"ok"}` — for load-balancer probes |
| `POST /triage` | Accepts a `TriageRequest`, calls `agent.run`, returns a `TriageResponse` |

Run with `uvicorn app.main:app --reload`. Auto-generated Swagger docs
live at `http://localhost:8000/docs`.

---

### `scripts/build_index.py`
One-shot CLI for building the embedding index. Useful for the initial
setup (so the user can see the index build succeed before starting the
server) and for CI.

- `--rebuild` flag forces recomputing embeddings even if `index.json`
  already exists.
- Calls `app.rag.build_index()`. Prints the chunk count on success.

---

### `evals/` — the eval suite

#### `evals/cases.json`
Three eval cases as JSON. Each has `name`, `query`, `po_id`, and an
`expect` block listing the assertions:

| Case | Assertions |
|---|---|
| `straightforward_amend` (PO-10342) | `action=="amend"`, confidence in `["high","medium"]`, citations from `variance_detection_sop.md` OR `po_amendment_policy.md`, no PII |
| `high_value_escalation` (PO-10355) | `action=="escalate"`, role in `["Buying Director","Head of Buying"]`, no PII |
| `policy_contradiction` (PO-10360) | `action=="escalate"`, rationale contains "contradict" / "conflict" / "inconsistent", ≥2 citations from `po_amendment_policy.md`, no PII |

Each case maps directly to one of the three required eval scenarios
from the brief.

#### `evals/run_evals.py`
The runner. ~80 lines. For each case:
1. Calls `agent.run(query, po_id)` directly — no HTTP layer.
2. Runs `_check(case, response)` to evaluate every assertion in the
   `expect` block.
3. Prints `PASS` or `FAIL:` plus the specific assertion that failed.

At the end prints `N passed, M failed` and exits non-zero on any
failure (so it works in CI).

**Why no HTTP?** The business logic lives in `agent.run`; the FastAPI
layer is just a thin shell. Calling `agent.run` directly is faster,
simpler, and skips port-juggling and uvicorn reload flakiness.

**PII check details**: after generating the response, the runner
flattens `rationale`, `escalation_target_role`, and `citations` into
one string, then runs the email regex AND the name blocklist (imported
from `app.guardrails.NAME_BLOCKLIST`) against it. Any hit = FAIL. This
is the assertion that demonstrates the PII guardrail works end-to-end,
not just in unit isolation.

---

## How to use this section in the interview

If they say "walk me through the code", start at `app/main.py`, follow
the request into `agent.py`, branch into `rag.py` for retrieval,
`tools.py` for tool dispatch, then `guardrails.py` for the post-processing.
That's the natural narrative order and matches how a request flows.

If they say "show me how the contradiction is handled", open
`corpus/po_amendment_policy.md` first to show the planted contradiction,
then `app/guardrails.py` `_has_threshold_contradiction()` to show how it's
detected.

If they say "show me how PII is prevented from leaking", open
`corpus/merch_escalation_matrix.md` to show the trap, then
`app/guardrails.py` `_load_name_blocklist()` + `scrub_pii()` for the
defense, then `evals/run_evals.py` for the end-to-end check.
