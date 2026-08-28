# Multi-Tenant Knowledge Base RAG Platform — Build Spec

## 1. Product Summary

A RAG platform for organizations to store their documents (PDFs, etc.) as one or more **Knowledge Bases (KBs)** per org. Users can query a single KB or multiple KBs at once — the system retrieves across all selected KBs, ranks results fairly regardless of source, and returns an answer with citations clearly attributed to the KB (and document) each piece of information came from.

**Core differentiator:** true multi-KB querying with fair cross-KB ranking and per-KB citation attribution — not just "pick one KB to chat with."

This is a rebuild-from-scratch of a prior single-tenant project (`ChatWithBooks`, a single-book RAG chat app), generalized to multi-tenant/multi-KB and rebuilt using LangChain + LlamaIndex instead of hand-rolled orchestration.

---

## 2. Confirmed Tech Stack

| Layer | Choice |
|---|---|
| Frontend | Next.js (latest, App Router) |
| Backend | FastAPI (Python) |
| Metadata DB | PostgreSQL (hosted on Supabase) |
| File storage | Supabase Storage |
| Auth | Self-built, provisioned tenancy — argon2 password hashing, server-side Postgres sessions, OTP-based provisioning (no self-signup); see §10 |
| Vector DB | Qdrant (collection per KB) |
| Embedding model | BGE-M3 (`BAAI/bge-m3`) — dense + sparse, 1024-dim dense |
| Reranker | `BAAI/bge-reranker-v2-m3` (cross-encoder) |
| Chunking | LlamaIndex `SentenceSplitter` |
| Parsing | LlamaIndex `PDFReader`, per-page + OCR fallback for image-only pages (PyMuPDF render + `pytesseract`, see §6) |
| Ingestion orchestration | LlamaIndex |
| Retrieval/generation orchestration | LangChain |
| LLM generation | Groq |
| Fusion (dense+sparse, within a KB) | Reciprocal Rank Fusion (RRF) |
| Cross-KB ranking | Cross-encoder rerank (pool all KBs' candidates, rerank together) |

---

## 3. Architecture Overview

```
Frontend (Next.js latest)
    │
    ├─ Org/KB management UI (create KB, upload docs, manage members)
    ├─ Multi-KB query UI (select 1+ KBs, ask, get answer + per-KB citations)
    │
Backend (FastAPI)
    │
    ├─ Auth/Org layer — org_id + role scoped per request
    │
    ├─ Ingestion (LlamaIndex) — parse → chunk → embed → store, per document
    │
    ├─ Retrieval + Orchestration (LangChain)
    │     - fan out across selected KBs (parallel)
    │     - hybrid dense+sparse search per KB → RRF fuse (within KB)
    │     - pool all KBs' results → cross-encoder rerank (across KBs)
    │     - build prompt (grouped by KB) + conversation history → Groq
    │     - stream tokens via SSE, emit citations at the end
    │
    ├─ Postgres — organizations, org_members, knowledge_bases, documents,
    │             conversations, messages, query_logs (metadata only)
    │
    └─ Qdrant — one collection per KB (`kb_{kb_id}`), named vectors:
                "dense" (1024-dim, cosine) + "sparse"
```

---

## 4. Postgres Schema

Provisioned tenancy (§10) changed the auth-adjacent tables below from the
original self-serve design — role values, and the new `must_reset_password`/
`invited_by`/`invited_at`/`joined_at`/audit/session columns and tables, all
exist to support CLI/OTP provisioning instead of anonymous signup.
`organizations` gets no MVP additions — `status`, `max_members`, `max_kbs`
are deferred until suspend/billing/tiering are real needs — and
`org_members.removed_at` (soft-delete) is likewise deferred; removal is a
hard-delete in MVP.

```sql
organizations (
    id uuid PK,
    name text,
    created_at timestamptz
)

org_members (
    id uuid PK,
    org_id uuid FK → organizations,
    user_id uuid FK → users,
    role text CHECK (role IN ('org_admin','member')),
    invited_at timestamptz,
    joined_at timestamptz,        -- null until first login's password reset completes
    created_at timestamptz,
    UNIQUE(org_id, user_id)
)

users (
    id uuid PK,
    email text UNIQUE,
    name text,
    password_hash text,           -- argon2, not bcrypt
    must_reset_password boolean DEFAULT true,
    password_reset_at timestamptz,
    invited_by uuid FK → users,
    created_at timestamptz
)

platform_admins (
    id uuid PK,
    user_id uuid FK → users UNIQUE,
    created_at timestamptz
)
-- Separate table, not a users.is_super_admin boolean, so platform authority
-- lives on a distinct code path — tenant-scoped queries physically cannot
-- leak it. Populated by CLI in MVP (backend/scripts/create_platform_admin.py).

provisioning_events (
    id uuid PK,
    actor_user_id uuid FK → users,
    action text,                  -- 'org_created', 'member_invited',
                                   -- 'password_reset', etc.
    target_org_id uuid,
    target_user_id uuid,
    metadata jsonb,
    created_at timestamptz
)
-- Audit log for every provisioning action, kept in MVP — retrofitting later
-- loses history that came before the retrofit.

sessions (
    id text PK,                   -- the opaque bearer token itself
    user_id uuid FK → users,
    created_at timestamptz,
    expires_at timestamptz,
    revoked_at timestamptz
)
-- Server-side sessions, not JWT — deleting a row is instant revocation,
-- which matters once org membership can be granted/pulled by an admin.

knowledge_bases (
    id uuid PK,
    org_id uuid FK → organizations,
    name text,
    description text,
    qdrant_collection text,      -- e.g. "kb_<uuid>"
    status text CHECK (status IN ('active','archived')),
    created_at timestamptz
)

documents (
    id uuid PK,
    kb_id uuid FK → knowledge_bases,
    org_id uuid FK → organizations,   -- denormalized for fast access checks
    title text,
    file_path text,
    file_type text,
    status text CHECK (status IN ('pending','indexing','ready','error')),
    progress_message text,
    chunk_count int,
    created_at timestamptz
)

conversations (
    id uuid PK,
    org_id uuid FK → organizations,
    user_id uuid FK → users,
    title text,
    kb_ids uuid[],                -- which KB(s) this conversation queries
    created_at timestamptz,
    updated_at timestamptz
)

messages (
    id uuid PK,
    conversation_id uuid FK → conversations,
    role text CHECK (role IN ('user','assistant')),
    content text,
    citations jsonb,              -- includes kb_id/kb_name per citation
    created_at timestamptz
)

query_logs (
    id uuid PK,
    org_id uuid FK → organizations,
    user_id uuid FK → users,
    kb_ids uuid[],
    question text,
    created_at timestamptz
)
```

**Access control for MVP:** org-level membership only — anyone in the org can query/see any KB in that org. No per-KB permissions (`kb_members`) for MVP; see §6 for the future upgrade path.

---

## 5. Pipeline Detail

### 5.1 Ingestion (per document)

```
Upload → parse (LlamaIndex PDFReader, per-page; OCR fallback via
PyMuPDF + pytesseract for pages with no text layer) → chunk
(SentenceSplitter, size=512, overlap=50) → embed (BGE-M3, dense+sparse,
batch=16) → store (Qdrant upsert, both named vectors + payload metadata)
```

- Runs as a FastAPI `BackgroundTask` (or a real queue post-MVP) — upload endpoint returns immediately, `documents.status` tracks progress (`pending` → `indexing` → `ready`/`error`).
- Payload stored per point: `text`, `chunk_index`, `org_id`, `kb_id`, `document_id`, `document_title`.
- `create_kb_collection()` runs once, when a KB is created — not per document.
- `IngestionEmbedder` (BGE-M3) must be a **singleton loaded once at app startup**, shared between ingestion and query-time embedding — not reloaded per request.

### 5.2 Retrieval (per query)

```
Query → embed (BGE-M3, same model as ingestion)
      → fan out to each selected KB (asyncio.gather, parallel)
           per KB: ONE query_points() call — Prefetch(dense, top 10) +
                   Prefetch(sparse, top 10), fused server-side by Qdrant
                   (FusionQuery(fusion=Fusion.RRF)) → top 10 per KB
      → pool all KBs' fused candidates
      → cross-encoder rerank (NVIDIA-hosted nv-rerank-qa-mistral-4b NIM) on full pool
      → drop anything below RERANK_SCORE_THRESHOLD, take final top 10
      → each result carries {kb_id, kb_name, document_id, document_title, text, score}
```

- `PER_KB_TOP_K = 10`, `FINAL_TOP_N = 10` — starting defaults, tune later. RRF's internal `k` constant is no longer a tunable client-side parameter — Qdrant's `FusionQuery` fusion happens server-side and doesn't expose it.
- **Relevance floor (implemented):** `MultiKBRetriever.retrieve` (`app/services/retriever.py`) always reranks the pooled candidates — even when the pool already fits within `final_n` — and filters out anything below `RERANK_SCORE_THRESHOLD` before truncating to `final_n`. This closes a real cross-KB citation bug: with multiple KBs selected, `retrieve()` used to always return exactly `final_n` chunks regardless of whether they were actually relevant, so a narrow query with only 2-3 genuinely relevant chunks in the correct KB would get padded out with the next-best-scoring — but still weak or off-topic — chunks from an unrelated KB, which then showed up as citations and undermined user trust ("it says X in KB A, why are there citations from KB B").
  The threshold value itself went through two rounds against real KBs (Provident Policy, Leaves Policy). First attempt: `sigmoid(logit) > 0.5`, treating the reranker's output as a calibrated probability — wrong. The reranker (NVIDIA `nv-rerank-qa-mistral-4b`) returns a raw cross-encoder logit, not a calibrated probability, and genuinely relevant chunks routinely score negative depending on query phrasing (e.g. "How many leaves are allowed?" against the chunk holding the actual leave-entitlement numbers scored -5.07 logit) — the 0.5 sigmoid cutoff silently dropped correct answers, reproducing the exact "nothing relevant found" symptom the floor was meant to prevent, just for the opposite reason. Measured across ~8 real queries against both KBs instead: off-topic/wrong-KB chunks consistently land below ~-9 logit (usually -11 to -22), genuinely relevant chunks — even loosely phrased — land above ~-6 (observed range -5.07 to +4.96). `RERANK_SCORE_THRESHOLD = -6.0` (raw logit, no sigmoid) sits in that gap. This is specific to this reranker model's score distribution, not a universal constant — recalibrate the same way (sample real queries against real KBs, look at the logit gap between on-topic and off-topic) if the reranker model ever changes.
  **Update (2026-08):** NVIDIA retired all the `nv-rerank-qa-mistral-4b*` / `llama-3.2-nv-rerankqa` hosted endpoints (they now 404/410). The reranker is now `nvidia/llama-nemotron-rerank-vl-1b-v2`, whose logit scale is far more compressed (relevant ≳ -3, off-topic ≲ -5.3 in calibration), so `RERANK_SCORE_THRESHOLD` moved to `-4.0`. That value was calibrated on synthetic HR-style query/passage pairs, not the live KBs — re-check it against real queries.
  Confirmed working end-to-end: a Provident-only query returns only Provident chunks, a Leaves-only query (including loosely-phrased ones like "How many leaves are allowed?") returns only Leaves chunks, and a query neither KB can answer returns zero chunks — `chat_chain.py` already handles that case ("I couldn't find anything relevant in the selected knowledge bases.").
- Dense+sparse fusion within a KB is one Qdrant round trip, not two — `KBSearcher.search()` sends a single `query_points()` call with both legs as `Prefetch` entries and `query=FusionQuery(fusion=Fusion.RRF)`; there's no client-side fusion code left in the retriever.
- Reranker and embedder calls are **synchronous/blocking** (`FlagEmbedding` isn't async-native) — must run via `asyncio.to_thread()` inside async route handlers.

### 5.3 Generation (per query)

```
Reranked chunks → group by kb_name → build prompt
    (system prompt + conversation history + context-by-KB + question)
    → stream from Groq (ChatGroq, streaming=True)
    → emit tokens via SSE
    → emit citations (kb_id, kb_name, document_id, excerpt) at the end
```

- Conversation history loaded from Postgres by the backend and passed in explicitly — **not** LangChain's built-in memory classes. Backend owns history, same as prior project; frontend never sends it.
- SSE event shape: `{"token": "..."}` repeated, then a final `{"citations": [...]}` — same protocol as the prior single-KB project.
- **Structured answers render as real markdown, not raw syntax.** Root cause
  found from a user report of garbled-looking answers: `AnswerBlock`
  (`frontend/components/AnswerBlock.tsx`) used to be plain text — it only
  parsed `[n]` citation markers out of the string, nothing else — so when
  the model (gpt-oss-120b, naturally inclined to format structured content
  like a multi-part policy summary) used `**bold**`/`- bullets`, those
  showed up as literal asterisks/dashes on screen instead of formatting.
  First fix tried was suppressing markdown at the prompt (plain prose only)
  — technically correct for the old renderer, but traded away genuine
  readability: a real answer enumerating five leave types with day counts
  reads far worse as one run-on paragraph than as a list. Reverted that in
  favor of the other option: `AnswerBlock` now renders real markdown via
  `react-markdown`, with `SYSTEM_PROMPT` explicitly encouraging structure
  (bullets/bold/short paragraphs) for multi-part answers while staying
  prose for simple ones. Citation markers (`[n]`) are rewritten into markdown
  links (`[[n]](#citation-n)`) before rendering so they still resolve to the
  same `#citation-n` anchors `CitationRail` renders — verified end-to-end
  (backend → citation-link rewrite → react-markdown → static HTML) that a
  real 5-item bulleted answer with inline citations renders correctly:
  `<a href="#citation-1" class="citation-marker">[1]</a>` inside a real
  `<ul>`/`<li>` structure. `npm audit` clean after adding the dependency.

### 5.4 API latency (plain CRUD routes — no LLM/embedding involved)

Investigated after a real report that simple routes (select a KB, delete a
conversation) were taking 5-6s despite doing no ML work. Measured directly
against the live DB rather than guessed:

- Raw network round trip to the Supabase pooler (`aws-0-ap-northeast-1`) is
  ~200-300ms per query, even on an already-open connection — that's just
  physical distance to the pooler's region, not fixable in app code.
  Establishing a fresh connection (cold pool slot, or one the pooler dropped)
  costs ~4s on top of that.
- A route like `DELETE /conversations/{id}` chains several of these round
  trips *sequentially* through the auth-dependency graph before it even gets
  to its own query: session lookup → user lookup → org-membership check →
  conversation lookup → delete → commit. At ~200-300ms each, that chain alone
  explains most of the reported 5-6s, especially on a cold connection.
- **Fixed:** `get_session_user` (`app/auth/dependencies.py:15-35`) used to do
  two sequential `db.get()` calls (session, then its user) — collapsed into
  one joined query. Measured on the real DB: 1.62s → 1.08s for that one
  dependency, which runs on nearly every authenticated request. (The
  session→user join also means "session exists but its user doesn't" is
  unreachable — `users.id` is an FK target of `sessions.user_id` — so that
  branch was folded into the same "invalid session" 401 rather than kept as
  dead code.)
- **Not changed, flagged for later:** `pool_pre_ping=True` (`db/base.py`)
  adds one liveness-check round trip on every connection checkout, trading
  latency for protection against stale/dropped connections. Whether that
  trade is worth it here wasn't measured in isolation — worth revisiting if
  latency is still an issue after the join fix.

### 5.5 Error handling and frontend retry

Prompted by a real report: "when the API fails I get nothing." Most CRUD
call sites already had proper try/catch + user-visible error state (see
`useResource`/`errorMessage` in `frontend/lib/useResource.ts`, used
throughout) — the actual gap was narrower and more specific:

- **Root cause: the chat SSE stream had no failure path.**
  `POST .../chat` (`app/routers/chat.py`) commits its `200 text/event-stream`
  headers before generation even starts. Once that's sent, an uncaught
  exception during retrieval/reranking/Groq generation can't become an HTTP
  error status anymore — it just ends the stream. The frontend's reader loop
  (`lib/sse.ts`) then sees a clean end-of-stream with zero events, which is
  indistinguishable from "the model returned nothing," so `chat/[conversationId]/page.tsx`
  pushed an empty assistant turn with no error text. That's the literal "I
  get nothing."
- **Fixed on the backend, two layers:** `stream_chat_and_persist`
  (`app/services/chat_chain.py`) now wraps the generation loop — a failure
  there yields an explicit `{"error": "..."}` SSE event and still persists
  whatever tokens were already generated (so a reload doesn't lose an answer
  the user already watched stream in; verified directly — a simulated
  mid-stream failure left the partial text in Postgres, an immediate failure
  before any token left nothing persisted). `chat.py`'s `event_stream` wraps
  the whole block as an outer safety net for failures outside generation
  itself (a missing conversation row, a DB commit failure), same `{"error":
  ...}` shape. Both log the real exception server-side via `logging` and
  never put internal details on the wire.
- **Backend-wide safety net:** `app.exception_handler(Exception)` in
  `main.py` catches anything not already an intentional `HTTPException`,
  logs it, and returns a generic `{"detail": "Something went wrong..."}`
  500 — mainly to guarantee internal error text (a SQL fragment, a stack
  frame) never reaches the client on a code path nobody anticipated.
  `HTTPException`s (401/403/404 etc., used throughout the routers already)
  are unaffected — FastAPI matches the more specific handler first.
- **Frontend:** `lib/sse.ts` recognizes the new `{error}` event; the chat
  page keeps any partial answer on screen (it's already persisted
  server-side, so this matches what a reload would show) and displays the
  real error message alongside it instead of silently swallowing it.
- **Retry logic (frontend):** `lib/api.ts`'s `request()` now retries
  automatically — but only GET requests, and only on network failure or
  502/503/504 (bounded, exponential backoff). POST/PATCH/DELETE deliberately
  never auto-retry: a network failure after the server already processed a
  write (e.g. a delete that succeeded but the response was lost) would
  otherwise resubmit and double the side effect — those still fail fast into
  the existing try/catch + manual "Retry" UI at each call site.
  `lib/sse.ts` applies the same bounded retry to *establishing* the chat
  connection only — never after tokens have started streaming, since
  retrying there would resubmit the question and risk a duplicate answer.

### 5.6 Further DB latency work — `pool_pre_ping` and missing indexes

Follow-up to §5.4, prompted by "duplicate API calls in the network tab" and
"still slower than Node."

- **Duplicate requests are React 19 Strict Mode, not a bug.** Confirmed
  against this repo's actual Next.js docs (`node_modules/next/dist/docs`):
  Strict Mode defaults to `true` under the App Router and deliberately
  mounts → unmounts → remounts once in development to surface unsafe
  effects, so every mount-time fetch fires twice. Production builds
  (`next build && next start`) don't do this remount cycle — nothing to fix.
- **`pool_pre_ping` disabled** (`app/db/base.py`) — measured in isolation
  (two engines, same live pooler, same warm-connection query): `True` averaged
  1.25s per checkout, `False` averaged 0.64s. It was adding a full extra
  round trip (a liveness ping) before every real query, and each round trip
  to this pooler costs ~200-300ms on its own. Combined with the §5.4 join
  fix, `get_session_user` — the dependency nearly every request pays for —
  went from the original 1.62s baseline to 0.40s. The risk this traded away
  (a query landing on a connection the pooler silently dropped between
  `pool_recycle` cycles) is exactly what §5.5's GET auto-retry and error
  handling now catch instead of the app needing to avoid it proactively.
  This was a real risk/speed trade-off, not a free win — confirmed with the
  user before changing it.
- **Missing indexes added** (`alembic/versions/0003_query_indexes.py`):
  `documents.kb_id`, `messages(conversation_id, created_at)`,
  `conversations(org_id, user_id, updated_at)`, `org_members.user_id`.
  Postgres doesn't auto-index FK columns, and these four are the ones the
  app actually filters/sorts on repeatedly. Current table sizes are tiny
  (single digits to low tens of rows) — this isn't fixing today's latency,
  it's heading off a sequential-scan cliff once `messages`/`documents` grow
  with real usage. `app/db/models.py` updated to match (`index=True` /
  `Index(...)` in `__table_args__`) so the ORM stays authoritative.

---

## 6. Decisions Made, With Alternatives Considered

### Vector DB → Qdrant
Chosen for: open-source, managed free tier, native LangChain/LlamaIndex integration, **named vectors** (dense+sparse in one collection), collection-per-KB maps cleanly onto org→KB isolation.
Alternatives: Pinecone (more locked-in/paid-first), Weaviate (steeper self-host ops), Postgres+pgvector (used previously, dropped in favor of a purpose-built vector DB for named dense+sparse vectors).

### Embedding model → BGE-M3
Chosen for: single model outputs dense + sparse (+ optional multi-vector) representations, 1024-dim (meaningful step up from MiniLM's 384 without 4096-dim storage cost), MIT license, strong multilingual/long-context (8K tokens).
Alternatives: `all-MiniLM-L6-v2` (used previously, dense-only, 384-dim, lower ceiling), Qwen3-Embedding (flexible dims 32–4096, strong benchmarks, but no native sparse output), OpenAI `text-embedding-3-large` (great quality, closed-source, per-token cost, sends org data to a third party — a real concern for a product built around org-owned sensitive documents), Nomic Embed v2 (CPU-friendly, dense-only).

### Chunking → LlamaIndex `SentenceSplitter`
Chosen for: simple, predictable, sentence-boundary aware, good enough for MVP.
Alternatives: `SemanticSplitter` (better idea-cohesion, more compute at ingestion), `HierarchicalNodeParser` (parent/child chunks — retrieve small, return larger parent for context) — **flagged as a v2 quality upgrade**, not needed for MVP.

### Parsing → LlamaIndex `PDFReader`, with an OCR fallback for image content
Chosen for: stays inside LlamaIndex's `Document`/`Node` object model, less glue code, metadata (page numbers, source) flows automatically into the chunker.
**Known tradeoff:** `PDFReader` is a thin wrapper (`pypdf`-backed) that only reads a PDF's embedded text layer — it produces empty text for scanned pages or pages that are just an image of a document, with no error, no signal that anything was missed.
**OCR fallback (implemented):** `app/services/ingestion.py::_parse_pdf` inspects `PDFReader`'s per-page output and handles two cases. (1) Whole-page images: any page under `OCR_MIN_CHARS` (20 chars — a real text page never lands this low) is re-rendered to a 300dpi image via PyMuPDF and OCR'd with `pytesseract` (`_ocr_full_page`), replacing that page's text entirely — covers scanned pages and fully-scanned PDFs. (2) Embedded images on an otherwise-text page: every embedded raster image clearing both `OCR_MIN_IMAGE_AREA` (40,000px²) and `OCR_MIN_IMAGE_SIDE` (60px on its shorter side) is OCR'd individually (`_ocr_embedded_images`) and its text appended to the page — covers a pasted screenshot/photo, or a styled callout box exported as an image, inside a page that also has real text, which case (1) can't catch since the page's real text alone already clears `OCR_MIN_CHARS`. That two-part floor (not a single "both sides ≥ N" check) is deliberate — a real-world test case (a shaded "Contribution Structure" box in an actual PDF, 583×156px) is wide but short, and an earlier "≥200px on each side" floor missed it entirely; area+min-side catches that shape while still skipping thin decorative rules and small logos/icons. OCR results under `OCR_MIN_IMAGE_TEXT_CHARS` (3 chars) are dropped as noise from non-text decorative images. Each candidate image is OCR'd by rendering its on-page placement rect via the page (`page.get_pixmap(clip=rect, ...)`) rather than pulling the raw embedded object (`pymupdf.Pixmap(doc, xref)`) — the latter returns solid black for any image using a soft mask (`smask`) for shading/transparency, since the mask is a separate PDF object a raw pixmap pull ignores; this was the actual root cause behind that same real-world callout box going missing from chunks, on top of the size-floor miss. Tesseract is a system binary (not pip-installable) and must be installed separately; `TESSERACT_CMD` in `.env` points at it if it's not on PATH. Missing/misconfigured Tesseract surfaces as a normal ingestion failure (`documents.status = 'error'`), not a crash.

### Fusion within a KB → RRF, server-side via Qdrant's Query API
Chosen for: rank-based, needs no raw score comparability between dense and sparse scoring scales, cheap (no extra model call), native Qdrant support. Implemented as a single `query_points()` call per KB using `Prefetch` (one leg per vector) + `query=FusionQuery(fusion=Fusion.RRF)`, so Qdrant does the fan-out and fusion in one round trip instead of the client issuing two searches and merging ranks in Python.
Alternatives rejected: raw score normalization (min-max/z-score blending) — doesn't fix underlying score incomparability, just papers over it. Client-side RRF (two `query_points()` calls per KB + manual rank merge in `KBSearcher`) — an earlier version of this code did this; moved to server-side fusion once `Prefetch`/`FusionQuery` were confirmed available on the installed `qdrant-client`, cutting per-KB round trips from 2 to 1.

### Cross-KB ranking → Cross-encoder rerank (`bge-reranker-v2-m3`)
Chosen for: judges every `(query, chunk)` pair fresh with no notion of which KB it came from — solves cross-KB fairness by construction, not by normalizing scores after the fact. Same model family as BGE-M3, consistent with the rest of the stack.
Alternatives rejected: score normalization across KBs (same flaw as above), skipping reranking and using RRF across KBs too (rejected because multi-KB fair ranking is the core product differentiator — worth the added ~50–200ms latency).

### Multi-vector (ColBERT-style) embeddings → Skipped for MVP
BGE-M3 supports this as a third representation type, but it's the most expensive to store/query. Dense+sparse hybrid already captures most of the quality gain. **Reserved as a v2 lever** if retrieval quality needs squeezing further.

### KB access control → Org-level only (MVP)
Chosen for: keeps MVP scope tight; org-level membership is a strict superset of per-KB permissions, so `kb_members` can be layered in later without breaking the existing model.
**Future upgrade path:** add a `kb_members` join table (KB-level roles/grants) when per-KB restriction becomes a real requirement — e.g. "admin sees all KBs, member only sees KBs explicitly granted."

### Backend framework → FastAPI (not NestJS)
Chosen specifically because BGE-M3, the reranker, LlamaIndex, and LangChain are all Python-first — keeps the ML-heavy parts of the pipeline in-process rather than needing a cross-language service call to a separate Python service (which NestJS would have required).

### Orchestration split → LlamaIndex (ingestion) + LangChain (retrieval/generation)
Chosen for: LlamaIndex's document loaders/node parsers/multi-index concepts fit ingestion and map naturally onto multi-KB structure; LangChain's chain/memory ecosystem fits the conversational/generation side better.
Alternative rejected: from-scratch orchestration (the prior project's approach) — deliberately moved away from this time given the larger scope of a multi-tenant system.

---

## 7. Infrastructure Decisions (Resolved)

- **Postgres hosting → Supabase.** Same as the prior ChatWithBooks project. Managed Postgres, so no self-hosting/ops overhead.
- **File storage → Supabase Storage.** Uploaded PDFs (and other doc types) are stored here; `documents.file_path` should hold the Supabase Storage path/key, not a local disk path.
- **Auth → Self-built** (deliberate choice, not a placeholder). Custom `users` table with `password_hash` as in the schema in §4 — not Supabase Auth, Clerk, or another auth-as-a-service provider. This is more upfront work than an auth-as-a-service option, but is the intended approach for this project. See §10 for the provisioned-tenancy/session-auth decisions layered on top.

---

## 8. Future Improvements / Fallbacks (Explicitly Deferred, Not Forgotten)

- **`HierarchicalNodeParser`** — parent/child chunking for better context retrieval, once base pipeline is proven (chunking upgrade).
- **`SemanticSplitter`** — embedding-similarity-based chunking if sentence-boundary splitting proves insufficient for dense/structured org docs (chunking upgrade).
- **Full PyMuPDF parsing (beyond the OCR fallback)** — swap `PDFReader`/`pypdf` for PyMuPDF as the primary text extractor if quality on complex layouts/tables/multi-column pages proves insufficient; PyMuPDF is already a dependency (used for OCR page/image rendering, §5.1/§6) so no new integration cost.
- **Multi-vector (ColBERT-style) BGE-M3 output** — third embedding representation, held in reserve if dense+sparse hybrid isn't enough for retrieval quality (retrieval upgrade).
- **`kb_members` table** — per-KB role/access grants, once org-level access alone is too coarse (access-control upgrade).
- **Real job queue for ingestion** (Celery, arq, etc.) — once `BackgroundTask` isn't enough for ingestion volume/reliability (infra upgrade).
- **Tune retrieval constants** — `PER_KB_TOP_K`, `FINAL_TOP_N`, `RRF_K` are starting defaults carried over from reasoning, not measured; revisit once there's real query/document volume to test against.
- **Groq model string (resolved, then broke, then resolved again):** the original placeholder `llama-3.3-70b-versatile` was shut down by Groq on 2026-08-16 and started returning `404 model_not_found` — confirmed live against the deployed API key, not just from Groq's announcement. Switched to `openai/gpt-oss-120b` (`app/config.py`), Groq's consistent recommended replacement across nearly all their 2026 model deprecations (console.groq.com/docs/deprecations): 131k context, tool-use support, and — checked directly, since it mattered — clean output. The other Groq-recommended option, `qwen/qwen3.6-27b`, streams its `<think>...</think>` reasoning straight into `content`, which would leak into the chat UI since `chat_chain.py` pipes `chunk.content` directly over SSE; gpt-oss-120b doesn't do that. Verified end-to-end post-switch: a real query against a live KB still generates a correct, properly cited answer. Availability/names on Groq's side can still change again — same caveat as before, just resolved for now.

---

## 9. Known Implementation Notes (From Prototyping)

- `FlagEmbedding` (BGE-M3 model + reranker) is **not async-native** — every call must be wrapped in `asyncio.to_thread()` inside async FastAPI routes/background tasks, or it blocks the event loop.
- Qdrant collections need **two named vectors per point** (`dense`, `sparse`) set up correctly at collection-creation time — this is a hard requirement for the hybrid search calls to work at all.
- The retrieval core (`MultiKBRetriever`) is intentionally **framework-agnostic** — LangChain only wraps it via a thin `BaseRetriever` adapter. This keeps retrieval logic testable in isolation and avoids full lock-in to LangChain's retriever abstraction.
- The LangChain retriever adapter is **async-only** — its sync path (`_get_relevant_documents`) intentionally raises, since KB fan-out depends on `asyncio.gather`. Use `.ainvoke`/`.astream` throughout, not `.invoke`.

---

## 10. Auth & Tenancy (Supersedes Self-Serve Signup)

Two scope changes from the original design, captured in full in
`build-spec-updates.md`: (A) self-serve signup → **provisioned tenancy**, and
(B) bcrypt+JWT → **argon2 + server-side Postgres sessions**. Condensed here
as the authoritative reference; see that document for the full rationale.

### 10.1 Three user tiers

```
Super Admin (platform operator) ─ EXISTS in schema/permissions; no UI in MVP
    │ creates & manages
    ↓
Organization (tenant) ── has ── Org Admin (assigned at creation)
    │ Org Admin provisions
    ↓
Members (invited by Org Admin, first-login password reset required)
```

Public self-signup is removed — `POST /orgs` and `POST /auth/signup` no
longer exist. Users only exist because a higher-tier role provisioned them.

### 10.2 Provisioning flows (MVP)

- **Org creation** — `POST /admin/orgs` (`/admin/orgs` UI), platform admin only
  (`require_platform_admin`). Creates the org, an initial Org Admin, and a
  `provisioning_events` row; returns the Org Admin's one-time password once.
  Bootstrapping the very first platform admin (before any exist to use that
  UI) is the one remaining CLI path: `backend/scripts/create_platform_admin.py`.
- **Member provisioning** — `POST /orgs/{org_id}/members`, Org Admin only
  (`require_role("org_admin")`). Generates a cryptographically random OTP
  (`secrets.token_urlsafe(16)`), creates the user with
  `must_reset_password=true`, and returns the OTP once in the response body
  for the Org Admin to relay out-of-band — **never emailed** (mirrors AWS
  IAM initial credentials; email is persistent/forwardable/breach-prone).
- **First login** — auth middleware (`get_current_user` in
  `app/auth/dependencies.py`) checks `must_reset_password` on every route
  except `/auth/me`, `/auth/logout`, `/auth/reset-password`, returning `403
  password_reset_required` until `POST /auth/reset-password` completes. The
  frontend mirrors this centrally in `AuthProvider` (`lib/auth.tsx`), which
  redirects to `/reset-password` whenever the loaded user still has the flag
  set, regardless of which page it lands on.
- **Removal** — hard-delete of the `org_members` row + a `provisioning_events`
  entry. Simple and correct for MVP volume; soft-delete (`removed_at`) is
  deferred until audit compliance requires historical membership records.

### 10.3 Locked auth decisions

1. **Password hashing** → `argon2-cffi` (`app/auth/security.py`), not bcrypt.
2. **Session strategy** → server-side sessions in Postgres (`sessions`
   table), not JWT — instant revocation matters once org membership can be
   granted/pulled by an admin.
3. **OTP generation** → `secrets.token_urlsafe(...)` only.
4. **Rate limiting** → `slowapi` (`app/core/limiter.py`). Login is IP-keyed
   and aggressive (5/min); invitation and password-reset endpoints are
   keyed off the caller's session token as a user-identity proxy, tighter
   than normal API traffic (10/hour, 5/hour respectively).

### 10.4 Deferred (not MVP)

Super Admin UI, signed invite-link mode, `org_members.removed_at`
(soft-delete), org suspend/soft-delete, `max_members`/`max_kbs`, MFA,
billing tiers, SSO/SAML, per-org password policy. Each has a clear trigger
for when to build it — see `build-spec-updates.md` §7.
