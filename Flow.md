# AnvoQ — Current System Flow

This documents how the system actually behaves today, traced through the real code
(not the aspirational spec). Backend: `backend/app/`. Frontend: `frontend/app/`,
`frontend/lib/`.

---

## 1. Provisioning — how an org and its people come to exist

There is no self-serve signup. Every user is created by a script or by an Org Admin.

### 1.1 Creating an org

Org creation happens through the `/admin` UI only. The old operator CLI,
`backend/scripts/provision_org.py`, did the same insert sequence and was
removed once the UI could replace it — no code referenced it besides these
docs.

- A dedicated login at `/admin` (`app/admin/page.tsx`) — separate from
  `/login`, though it hits the same `POST /auth/login` (auth
  isn't role-differentiated server-side). On success, if the account isn't a
  platform admin (`is_platform_admin: false`), the frontend immediately clears
  the session (`useAuth().clearSession()`) and shows "This account doesn't
  have platform admin access" — valid credentials alone aren't enough to pass
  this gate. Platform admins land on `/admin/orgs`. `/admin` is the *only*
  entry point for them — a platform-admin account is redirected off `/orgs*`
  unconditionally (see §1.3), so there's no other way in.
  `/admin/orgs` is backed by `POST /admin/orgs` (`app/routers/admin.py`),
  gated by `require_platform_admin` (`app/auth/dependencies.py`) — checks the
  `platform_admins` table, 403s otherwise. `GET /admin/orgs` lists every org
  with a member count for the same page.

Since the UI path requires an existing platform admin and `platform_admins`
starts empty, `scripts/create_platform_admin.py` is the one remaining CLI
path — it exists solely to bootstrap the very first platform admin, who can
then create orgs through `/admin` like everyone after them.

`app/routers/admin.py:create_org` — in one DB transaction:
1. Inserts `organizations` row.
2. Generates an OTP (`generate_otp()` → `secrets.token_urlsafe(16)`,
   `app/auth/security.py:26-29`).
3. Inserts a `users` row for the admin: `password_hash = argon2(otp)`,
   `must_reset_password = true`.
4. Inserts `org_members(role='org_admin')` linking them.
5. Inserts a `provisioning_events(action='org_created')` audit row.
6. Prints the org id and the OTP **once**, to stdout — this is the only place it's
   ever visible. The operator relays it out-of-band.

`scripts/create_platform_admin.py` does the same for platform-level operators
(`platform_admins` table) and is the bootstrap path for the very first operator.

### 1.2 Inviting a member (Org Admin, via UI)

`frontend/app/orgs/[orgId]/members/page.tsx` → `orgs.invite(orgId, email, name)`
(`lib/api.ts`) → `POST /orgs/{org_id}/members`.

`app/routers/orgs.py:52-97` (`invite_member`):
- Gated by `require_role("org_admin")` (`app/auth/dependencies.py:56-63`) — members
  can't invite.
- Rate-limited 10/hour, keyed off the caller's bearer token (`app/core/limiter.py`).
- 409s if the email already exists.
- Otherwise: generates an OTP, creates the `users` row (`must_reset_password=true`,
  `invited_by = <inviter's user id>`), creates `org_members(role='member',
  invited_at=now())`, writes a `provisioning_events(action='member_invited')` row.
- Returns the OTP **once** in the response body (`MemberInviteResponse.one_time_password`,
  `app/schemas/org.py`). The frontend shows it in a dismissible banner
  (`members/page.tsx`, `lastInvite` state) — it is never persisted or shown again.

### 1.3 First login / forced password reset

`frontend/app/login/page.tsx` → `useAuth().login()` (`lib/auth.tsx:57-64`) →
`POST /auth/login`.

`app/routers/auth.py:18-28` (`login`):
- Rate-limited 5/min per IP.
- Looks up the user by email, verifies the OTP/password with argon2
  (`verify_password`, `app/auth/security.py:16-20`).
- On success: inserts a `sessions` row (`create_session`,
  `app/auth/security.py:32-40` — `id = secrets.token_urlsafe(32)`, this **is** the
  bearer token, `expires_at = now + SESSION_EXPIRE_MINUTES` (default 1440)).
- Returns `{session_token, must_reset_password}`.

Frontend stores `session_token` in a non-httpOnly cookie (`rag_token`,
`lib/api.ts:setToken`) and sends it as `Authorization: Bearer <token>` on every
request (`lib/api.ts:request`).

**The reset gate:** `AuthProvider` (`lib/auth.tsx:47-54`) has a `useEffect` that
redirects to `/reset-password` any time the loaded user has `must_reset_password:
true`, regardless of which page it lands on. On the backend, `get_current_user`
(`app/auth/dependencies.py:32-40`) — the dependency **every router except
`auth.py` itself uses** — raises `403 password_reset_required` for the same flag.
So even if the frontend redirect were somehow bypassed, every other API route
still refuses to serve the user. `/auth/me`, `/auth/logout`, and
`/auth/reset-password` depend on the lower-level `get_session_user`
(`dependencies.py:15-35`) instead, so they stay reachable pre-reset.
`get_session_user` resolves the session and its user in one joined query
rather than two sequential lookups — this dependency runs on nearly every
request, and each round trip to the Supabase pooler costs ~200-300ms, so it's
the single highest-leverage place in the app to cut one (see build-spec.md's
API latency note).

`POST /auth/reset-password` (`app/routers/auth.py:54-77`):
- Re-hashes the new password with argon2, flips `must_reset_password=false`,
  stamps `password_reset_at`.
- Backfills `org_members.joined_at = now()` for any membership row of this user
  where it's still null (this is what "joined" means — first successful reset,
  not account creation).
- Writes a `provisioning_events(action='password_reset')` row.
- Rate-limited 5/hour by IP **and** 5/hour by session token (two stacked
  `@limiter.limit` decorators).

Every password `<input>` in the app (`TextField` with `type="password"` —
login, `/admin` login, both fields on the reset form) renders a show/hide eye
toggle baked into the component itself (`components/ui/TextField.tsx`), so
new password fields get it automatically rather than needing to opt in.

After a successful reset, `reset-password/page.tsx` redirects to `/admin/orgs`
if the (freshly returned) user is a platform admin, otherwise `/orgs` — so
someone who reached the forced reset via the `/admin` entry point doesn't land
in the tenant app instead.

**Platform admins never see `/orgs`.** `AuthProvider` (`lib/auth.tsx`) has a
second global effect, alongside the reset-password one: whenever the loaded
user `is_platform_admin` (and isn't mid-reset), any `/orgs*` path gets
`router.replace("/admin/orgs")`'d — regardless of whether that account also
happens to hold an org membership. `/orgs` is the tenant app; `/admin` is the
operator console; a platform-admin account stays confined to the latter. The
"Admin" link that used to appear on `/orgs` for platform admins was removed
since it's now unreachable — they're redirected off `/orgs` before ever
rendering it. `logout()` also branches on this: a platform admin signing out
lands back on `/admin`, not `/login`.

**And the reverse: no one but a platform admin sees `/admin`.** A third
`AuthProvider` effect is the mirror image of the one above — an authenticated
user who is *not* a platform admin gets `router.replace("/orgs")`'d off any
`/admin*` path. This matters because `proxy.ts` only gates on cookie
presence, not role (Next.js middleware can't see `is_platform_admin` without
its own backend round-trip, and the codebase's stated principle is
cookie-presence-only routing there) — so without this effect, any logged-in
org member could load `/admin/orgs`. The backend's `require_platform_admin`
dependency already 403s the underlying API calls either way, so no data ever
leaked, but the page shell itself (the create-org form, layout, etc.) would
still have painted. `app/admin/orgs/page.tsx` additionally guards its own
render — `if (authLoading || !user?.is_platform_admin) return null;` — so
that content never paints even in the gap before the redirect effect fires.

**`/orgs` itself is a pure pass-through, not a list page.** Every
non-platform-admin account belongs to exactly one organization — `invite_member`
(`app/routers/orgs.py:53-99`) 409s if the invited email already has a `users`
row, and `POST /admin/orgs` only ever creates a brand-new user, so there is
no path that ever gives someone a second `org_members` row.
`app/orgs/page.tsx` calls `GET /orgs` (still returns an array, for forward
compatibility) and immediately `router.replace`s to `/orgs/{that one org's
id}` — it never renders a list. `login/page.tsx` and `reset-password/page.tsx`
still push to plain `/orgs`; that hop is invisible to the user, just a redirect
chain. `OrgShell` (the sidebar shown on every `/orgs/{orgId}/*` page) had its
"Switch organization" link removed for the same reason (there's never
anything to switch to), and its logo now links to the current org's root
(`/orgs/{orgId}`) instead of back through `/orgs`.

### 1.4 Logout / session revocation

`POST /auth/logout` (`app/routers/auth.py:38-45`) deletes the `sessions` row
matching the bearer token. Because sessions are looked up fresh on every request
(no JWT-style self-contained validity), this is instant — the same token is
immediately rejected (401) on the next request. `AuthProvider.logout()`
(`lib/auth.tsx:71-78`) calls this best-effort, then clears the cookie client-side
regardless of whether the API call succeeded.

---

## 2. Route protection (frontend)

`frontend/proxy.ts` (Next's middleware-equivalent in this Next version) runs on
every request matching `/`, `/orgs/:path*`, `/admin`, `/admin/:path*`,
`/login`, `/reset-password`:
- `/admin` (bare) mirrors `/login`'s own rule but in the other direction:
  already has the cookie → redirect to `/admin/orgs`; no cookie → let the
  admin login form render.
- No cookie + hitting `/admin/*` (anything past bare `/admin`, e.g.
  `/admin/orgs`) → redirect to `/admin?next=<path>`, **not** `/login` — stays
  inside the admin entry point rather than dropping into the regular one.
- No cookie + hitting `/orgs/*` or `/reset-password` → redirect to
  `/login?next=<path>`.
- Has the cookie + hitting `/login` → redirect to `/orgs`.

This only checks **cookie presence**, not validity or role — an
expired/revoked token still passes proxy.ts and gets a 401 from the API,
which `AuthProvider.loadUser()` (`lib/auth.tsx`) catches and clears locally.
Actual authorization (org membership, role, platform-admin status) is
enforced entirely server-side per-request; the frontend guards described in
§1.3 (the `/orgs*` ↔ `/admin*` mutual redirects, and `/admin/orgs`'s own
`return null` while unresolved) are UX/access-gating on top of that, not the
security boundary itself — even the `/admin` login form only rejects a
non-platform-admin *after* a real `POST /auth/login` succeeds (see §1.1). If
those client-side guards were ever bypassed, the backend's `require_role` /
`require_platform_admin` / `get_org_member` dependencies still 403 the
underlying requests, same as any other authorization failure in this app.

---

## 3. Org / KB / Document management

### 3.1 Membership check on every org-scoped request

Every `/orgs/{org_id}/...` route depends on `get_org_member`
(`app/auth/dependencies.py:43-53`), which 403s unless the caller has an
`org_members` row for that `org_id`. Role-gated actions (`require_role`,
`dependencies.py:56-63`) additionally check `role == 'org_admin'`.

Members are view/download-only: they can list orgs, list/get KBs, list/get
documents, and download a document's PDF. Everything that adds or removes
data in a KB is `org_admin`-only — inviting members, creating a KB
(`kbs.py:18-38`), archiving a KB (`kbs.py:64-77`), deleting a KB
(`kbs.py:80-99`), uploading a document (`documents.py:28-73`), and deleting a
document (`documents.py:125-137`) all depend on `require_role("org_admin")`,
not plain `get_org_member`.

This is enforced server-side (the actual boundary), but the frontend also
hides the corresponding UI for members rather than showing it and letting it
403: `app/orgs/[orgId]/page.tsx` and `app/orgs/[orgId]/kbs/[kbId]/page.tsx`
both fetch `orgs.members(orgId)`, find the caller's own row, and gate the
"New knowledge base" button/form, the upload dropzone, and the two delete
buttons behind `role === "org_admin"` (a per-page `isOrgAdmin` boolean —
the same pattern `members/page.tsx` already used to gate its "Add a member"
form). Download stays visible to everyone.

### 3.2 Creating a KB

`app/routers/kbs.py:18-38` (`create_kb`): inserts the `knowledge_bases` row, then
calls `create_kb_collection` (`app/services/ingestion.py:40-54`), which creates a
Qdrant collection `kb_{kb_id}` with two named vectors — `dense` (1024-dim,
cosine) and `sparse` — plus a keyword payload index on `document_id` (required
for the delete-by-document filter later). The collection name gets written back
onto the row.

### 3.3 Uploading a document

`app/routers/documents.py:28-73` (`upload_document`):
1. PDF-only check (422 otherwise — MVP only supports PDF).
2. Uploads the raw bytes to Supabase Storage (`services/storage.py:20-25`), path
   `{org_id}/{kb_id}/{uuid}_{filename}`.
3. Inserts a `documents` row, `status='pending'`.
4. Schedules `run_ingestion` as a FastAPI `BackgroundTask` and returns
   immediately (202-style UX via `pending` status — HTTP status is 201 but
   ingestion continues after the response).

`run_ingestion` (`app/services/ingestion.py:138-198`), running in the
background with its **own** DB session (the request's session is already
closed):
1. `status → 'indexing'`.
2. Downloads the file back from Storage, parses it (`PDFReader`, wrapped in
   `asyncio.to_thread` since it's sync) into one text block per page, then an
   OCR fallback pass (`_parse_pdf`, `ingestion.py:88-138`) covers two cases:
   - **Whole-page images** (scanned pages, or a page that's just a photo of a
     document): any page whose extracted text is under `OCR_MIN_CHARS` (20
     chars — real text pages never land this low) gets re-rendered to a
     300dpi image via PyMuPDF and OCR'd with `pytesseract` (`_ocr_full_page`),
     replacing that page's text entirely.
   - **Embedded images on an otherwise-text page** (a pasted screenshot/photo,
     or a styled callout box exported as an image, inside a page that also
     has real text — so the page as a whole clears `OCR_MIN_CHARS` and the
     whole-page check above never fires): every embedded raster image
     clearing both `OCR_MIN_IMAGE_AREA` (40,000px²) and `OCR_MIN_IMAGE_SIDE`
     (60px on its shorter side) is individually OCR'd (`_ocr_embedded_images`)
     and its recovered text appended to the page. That two-part floor (area +
     min-side, not a single "both sides ≥ N" check) is deliberate: it catches
     wide-but-short real content — found via a live bug where a shaded
     "Contribution Structure" callout box in an actual policy PDF was
     583×156px and got missed by an earlier "≥200px on each side" floor —
     while still skipping thin decorative rules/underlines and small
     logos/icons. OCR results under `OCR_MIN_IMAGE_TEXT_CHARS` (3 chars) are
     also dropped as noise from non-text decorative images. Each image is
     OCR'd by rendering its on-page placement rect via the page itself
     (`page.get_pixmap(clip=rect, ...)`), not by pulling the raw embedded
     XObject (`pymupdf.Pixmap(doc, xref)`) — the latter comes back solid
     black for any image using a soft mask (`smask`) for shading/transparency,
     since the mask lives in a separate PDF object the raw pixmap ignores;
     rendering the page region composites it correctly, same as a PDF viewer
     would. This was the actual root cause of that callout box going missing
     from chunks, on top of the size-floor miss above.
   Tesseract itself is a system binary, not a Python package — must be
   installed separately (this repo's dev machine has it via `winget install
   UB-Mannheim.TesseractOCR`), with its path set via `TESSERACT_CMD` in
   `.env` if it's not already on PATH (`app/config.py`). If it's missing
   entirely, OCR raises and the document lands in `status='error'` with that
   message, same as any other ingestion failure — no separate error path
   needed.
3. Chunks with LlamaIndex `SentenceSplitter` (size 512, overlap 50).
4. Embeds in batches of 16 via the shared `EmbeddingService` (BGE-M3,
   `asyncio.to_thread` — `FlagEmbedding` isn't async-native), producing dense
   + sparse vectors per chunk.
5. Upserts all chunks into `kb_{kb_id}` as Qdrant points — payload carries
   `text`, `chunk_index`, `org_id`, `kb_id`, `document_id`, `document_title`.
6. `status → 'ready'`, `chunk_count` set. Any exception anywhere in this →
   `status='error'`, `progress_message = str(exc)`.

Frontend polls `GET .../documents` every 3s while any document is
`pending`/`indexing` (`kbs/[kbId]/page.tsx`) to reflect progress.

### 3.4 Deleting a KB / document

KB delete (`kbs.py:80-99`, org_admin-only): deletes every document's file from
Storage, drops the entire Qdrant collection, deletes all `documents` rows, then
the `knowledge_bases` row. Document delete (`documents.py:125-137`,
org_admin-only): removes just that document's points from Qdrant via a
`document_id` filter (`delete_document_points`), deletes the Storage object,
deletes the row.

---

## 4. Chat — retrieval + generation

### 4.1 Starting a conversation

`frontend/app/orgs/[orgId]/chat/page.tsx`: user multi-selects from active KBs
that also have at least one document — `KBResponse.document_count` (computed
server-side in `kbs.py::list_kbs` via an outer-join count against
`documents`, since a KB with zero uploads has nothing to retrieve against)
filters the options down to `status === "active" && document_count > 0`
client-side. An empty KB (or an archived one) never appears in this list. →
`conversations.create(orgId, kbIds)` → `POST /orgs/{org_id}/conversations`
(`app/routers/conversations.py:15-41`) validates every `kb_id` belongs to this
org, inserts a `conversations` row (`title=null` initially), redirects to
`/orgs/{orgId}/chat/{conversationId}`.

### 4.2 Asking a question

`frontend/app/orgs/[orgId]/chat/[conversationId]/page.tsx`: on submit, optimistically
appends the user turn, then streams from `chatUrl(orgId, conversationId)` via
`lib/sse.ts` (`fetch` + `ReadableStream`, not `EventSource`, since this is a
POST with a body).

`POST /orgs/{org_id}/conversations/{conversation_id}/chat`
(`app/routers/chat.py:21-46`):
- Looks up the conversation (404 if wrong org).
- Opens a **fresh** DB session inside the streaming generator itself — the
  request-scoped session from FastAPI's `Depends(get_db)` is already torn down
  by the time `StreamingResponse` actually iterates the generator.
- Builds `MultiKBRetriever` + `MultiKBChatChain` per-request (cheap — they just
  wrap the shared model singletons) and streams from
  `stream_chat_and_persist` (`app/services/chat_chain.py:166-208`).

**Retrieval** (`app/services/retriever.py`, `MultiKBRetriever.retrieve`,
lines 110-136):
1. Embed the query once (BGE-M3, dense+sparse, `asyncio.to_thread`).
2. Fan out to every selected KB **in parallel** (`asyncio.gather`). Per KB
   (`KBSearcher.search`, lines 46-77): a single Qdrant `query_points()` call
   with two `Prefetch` legs (dense top-10, sparse top-10) fused server-side via
   `FusionQuery(fusion=Fusion.RRF)` — one round trip per KB, not two-plus-merge.
3. Pool every KB's top-10 results together.
4. **Skip-rerank guard**: if the pooled count is already ≤ `FINAL_TOP_N` (6),
   return it as-is — nothing would be cut, so reranking would only reorder, not
   filter.
5. Otherwise, rerank the whole pool via NVIDIA's hosted reranking NIM
   (`RerankerService.compute_scores`, `app/services/model_singletons.py:52-72` —
   a real async HTTP call, batched 32 at a time, no `to_thread` needed), sort
   descending, take the top 6. This is what makes cross-KB ranking fair — the
   reranker scores every `(query, chunk)` pair fresh with no notion of which KB
   it came from.

**Generation** (`app/services/chat_chain.py`):
- `LangChainMultiKBRetriever` (lines 41-73) wraps the above into LangChain's
  `BaseRetriever` shape (async-only; the sync path deliberately raises).
- `format_context` (76-86) numbers the retrieved chunks `[1]..[N]` in pool
  order and labels each with `KB name — document title`.
- `build_prompt` (89-102) assembles: system prompt (instructs the model to cite
  every claim with the matching bracketed number, `SYSTEM_PROMPT` lines 26-38)
  + prior conversation turns (loaded from Postgres, **not** LangChain memory) +
  a final human turn containing the numbered context + the question.
- Streams from Groq (`ChatGroq`, `llama-3.3-70b-versatile` by default) via
  `.astream()`, yielding `{"token": "..."}` per chunk.
- If retrieval returned nothing at all, skips generation entirely and yields a
  fixed "couldn't find anything relevant" message.
- After the stream ends, yields one final `{"citations": [...]}` — one entry
  per retrieved chunk, `n` matching its `[n]` marker, `excerpt` = first 200
  chars of that chunk's text.

**Persistence** (`stream_chat_and_persist`, same file, lines 166-208): after
the generator above finishes, in the *same* background DB session — inserts
the user message, the assistant message (with citations as JSONB), a
`query_logs` row, sets the conversation's title (first-question-derived, only
if not already set) and bumps `updated_at`. All committed together, after
streaming, not incrementally.

Each SSE frame reaching the frontend is `data: {"token": "..."}\n\n` or
`data: {"citations": [...]}\n\n` (`app/routers/chat.py:44`) — the exact same
wire format the prior single-KB project used.

### 4.3 Listing / deleting conversations

`GET /orgs/{org_id}/conversations` — only the caller's own conversations in
that org, newest-first. `DELETE .../{conversation_id}` — 403s if you don't own
it, otherwise deletes its messages then itself.

---

## 5. What's not wired up yet

- **Super Admin UI** — only the org-creation slice exists (`/admin/orgs`,
  gated by `platform_admins` via `require_platform_admin`). No drill-into-org,
  member management, or org suspension from the admin side yet — those stay
  deferred per `build-spec-updates.md` §7.
- **PDF only** — `file_type` is hardcoded to `"pdf"` end to end; other types are
  rejected at upload.
- **No automated test suite** — verification throughout this project has been
  manual (curl/httpx) and `tsc`/`eslint` on the frontend, not `pytest`.
- **Rate-limit storage is in-memory** (slowapi default) — fine for the current
  single-process dev setup, resets on restart, won't work correctly if the API
  is ever scaled to multiple processes without a shared backend (e.g. Redis).
