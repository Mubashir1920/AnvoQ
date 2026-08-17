# AnvoQ

A multi-tenant Retrieval-Augmented Generation platform: organizations upload
documents into one or more **Knowledge Bases (KBs)**, and users can query a
single KB or several at once and get back a streamed, cited answer that
draws fairly from whichever KB actually has the information — not "pick one
KB and hope it's the right one."

That last part is the core technical bet of the project. Querying multiple
KBs at once is easy to build badly: naively you either restrict to one KB,
or you pool results and let whichever KB scored best on average dominate the
answer. AnvoQ instead pools every candidate chunk from every selected KB and
scores each one fresh with a cross-encoder reranker against a measured
relevance floor, so a chunk earns its place in the answer because it's
actually relevant to the question — not because of which KB it came from.
The system was hardened against its own real data along the way: several of
the fixes below were found by running the actual pipeline against real
documents and a real database, not just synthetic test cases — see
[Real bugs found and fixed](#real-bugs-found-and-fixed).

## What it does

- Org → Knowledge Base → Document hierarchy, PDF upload and ingestion.
- Ask a question against one or many KBs at once; get a streamed answer with
  inline `[1][2]` citations, each attributable to its source KB and document.
- OCR fallback so text trapped inside scanned pages or embedded images
  (screenshots, styled callout boxes) still ends up in retrievable chunks.
- Invite-only, provisioned multi-tenancy: platform admin → org admin →
  members, no public signup.

## Architecture

```
Next.js (App Router)
    │
    ├─ Org/KB management UI — create KB, upload docs, manage members
    ├─ Multi-KB chat UI — select 1+ KBs, ask, get a cited streamed answer
    │
FastAPI backend
    │
    ├─ Auth — server-side Postgres sessions, org/role scoped per request
    │
    ├─ Ingestion (LlamaIndex) — parse → OCR fallback → chunk → embed → store
    │
    ├─ Retrieval + generation (LangChain)
    │     fan out across selected KBs (parallel)
    │     → hybrid dense+sparse search per KB, RRF-fused server-side in Qdrant
    │     → pool every KB's candidates → cross-encoder rerank, relevance floor
    │     → build prompt (grouped by source) + history → Groq, stream tokens
    │
    ├─ Postgres (Supabase) — orgs, members, KBs, documents, conversations,
    │                        messages, query logs
    │
    └─ Qdrant — one collection per KB, named "dense" + "sparse" vectors
```

| Layer | Choice |
|---|---|
| Frontend | Next.js 16 (App Router), React 19, Tailwind |
| Backend | FastAPI (Python), SQLAlchemy (async) + Alembic |
| Metadata DB | PostgreSQL (Supabase) |
| File storage | Supabase Storage |
| Vector DB | Qdrant — one collection per KB |
| Embedding | BGE-M3, local — dense + sparse in one model call |
| Reranker | NVIDIA-hosted cross-encoder NIM |
| LLM generation | Groq (streamed) |
| Ingestion orchestration | LlamaIndex |
| Retrieval/generation orchestration | LangChain |
| Auth | Self-built — argon2 + server-side sessions, no JWT, no auth-as-a-service |

## Key engineering decisions

- **Hybrid retrieval, fused server-side.** Dense + sparse (lexical) search
  within each KB is fused with Reciprocal Rank Fusion in a single Qdrant
  `query_points()` call (`Prefetch` + `FusionQuery`), not merged client-side
  — one round trip per KB instead of two-plus-manual-merge.
- **Cross-KB fairness by construction.** Rather than normalizing scores
  across KBs (which papers over incomparable scoring scales without fixing
  them), every pooled candidate is judged fresh by a cross-encoder with no
  notion of which KB it came from — plus a relevance floor so the pipeline
  can legitimately return 2 chunks for a narrow question instead of always
  padding out to a fixed count.
- **BGE-M3 for embeddings, run locally.** One model produces both dense and
  sparse representations natively — most hosted embedding APIs are
  dense-only. Also deliberately kept off a third-party embedding API: this
  product exists to hold organizations' own sensitive documents, and sending
  chunk text to an external embedding service on every ingest/query was
  judged not worth the convenience.
- **Auth is self-built, on purpose.** Provisioned tenancy, not self-serve
  signup: a platform admin creates orgs, an org admin invites members via a
  one-time password (relayed out-of-band, never emailed — mirrors AWS IAM's
  initial-credentials pattern). Argon2 password hashing and server-side
  Postgres sessions, not JWT.
- **OCR fallback for image-only PDF content**, two-tiered: whole-page OCR
  for scanned pages under a character floor, and per-embedded-image OCR for
  a styled callout box or pasted screenshot sitting inside an otherwise-text
  page — the case a page-level check alone can't catch. See below for the
  real bug that shaped this.

## Real bugs found and fixed

The pattern behind most of these: verify against the running system with
real inputs, not just unit-level reasoning about what the code *should* do.

- **OCR silently missed real content in a real PDF.** A shaded policy
  callout box came back solid black instead of OCR-readable — root-caused
  to the box using a PDF soft mask (`smask`) for its shading, which a raw
  embedded-image pixmap pull ignores entirely. Fixed by rendering the
  image's actual on-page region instead, which composites the mask
  correctly. A second, independent bug stacked on top of it: the original
  size floor rejected the box outright (wide-but-short shape fell below a
  naive "both sides ≥ 200px" check) — replaced with an area + min-side floor
  verified against every embedded image actually present in the test PDF.
- **Citations leaking in from the wrong Knowledge Base.** Retrieval used to
  always return a fixed number of chunks regardless of relevance, so a
  narrow query with only 2-3 genuinely relevant chunks would get padded out
  with the next-best-scoring — but still weak — chunks from an unrelated KB.
  Fixed with a relevance floor on the reranker's output. The first
  calibration attempt (treating the score as a 0-1 probability) was
  empirically *wrong* — verified against ~8 real queries across two real
  KBs, the correct floor turned out to be a raw-logit threshold, not a
  sigmoid cutoff — and was corrected after a user report caught the
  regression it introduced.
- **Chat failures were silent.** The SSE endpoint commits its `200
  text/event-stream` response before generation even starts, so a failure
  mid-generation (LLM/retrieval/rerank error) used to just end the stream
  with zero signal — indistinguishable from "the model returned nothing."
  Fixed with an explicit error event plus persistence of whatever was
  already generated, so a failure never looks like silence and a reload
  never loses an answer the user already watched stream in.
- **Database latency, measured rather than assumed.** Profiled the actual
  round-trip cost against the live Postgres pooler and found two concrete
  wins: collapsing two sequential per-request queries into one join, and
  discovering `pool_pre_ping` was silently doubling every DB round trip.
  Combined, the auth check that runs on nearly every request went from a
  measured 1.62s to 0.40s.
- **A live model deprecation, caught the day it happened.** Groq
  deprecated the deployed LLM; confirmed the resulting `404` live against
  the production API key the same day (not just from Groq's changelog),
  switched to the recommended replacement, and verified the new model
  didn't leak reasoning tokens into the streamed output before calling it
  fixed.

## Running locally

**Backend** (needs Postgres/Supabase, Qdrant, a Groq key, an NVIDIA key for
reranking, and optionally Tesseract for OCR):

```
cd backend
python -m venv .venv && .venv/Scripts/activate
pip install -r requirements.txt
cp .env.example .env   # fill in DB/Qdrant/Groq/NVIDIA credentials
alembic upgrade head
uvicorn app.main:app --reload
```

**Frontend:**

```
cd frontend
npm install
npm run dev
```

## Deliberately deferred

Scoped out for now, not overlooked: a real job queue for ingestion (Celery/
arq) in place of FastAPI's in-process `BackgroundTasks`, per-KB access
control (currently org-level membership only), parent/child chunking for
better context retrieval, and multi-vector (ColBERT-style) embeddings as a
retrieval-quality lever if hybrid dense+sparse isn't enough. Retrieval
constants (`PER_KB_TOP_K`, `FINAL_TOP_N`) are reasoned starting defaults,
not yet tuned against real query volume.
