# AnvoQ — Build Spec Updates (Auth & Tenancy)

This document captures scope changes to `build-spec.md`. Where a section here contradicts the original spec, this one wins.

---

## 1. What Changed

Two decisions moved from the original spec:

**A) Tenancy model — self-serve → provisioned tenancy.**
Self-serve is right for consumer/PLG products, but wrong for a B2B product handling organizational documents. Provisioned tenancy trades signup friction for a verified provisioning event.

**B) MVP boundary — full admin surface → thin but architecturally correct MVP.**
The full three-tier architecture is designed and documented, but MVP ships only what the RAG differentiator actually needs. Operator-side tooling (the Super Admin panel) is deferred; its data model and permission checks exist from day one. This is a deliberate MVP-scoping decision, not a limitation — see §6.

---

## 2. Three User Tiers (Architecture)

```
Super Admin (platform operator) ─ EXISTS in schema/permissions; no UI in MVP
    │
    │ creates & manages
    ↓
Organization (tenant) ── has ── Org Admin (assigned at creation)
    │
    │ Org Admin provisions
    ↓
Members (invited by Org Admin, first-login password reset required)
```

- **Super Admin** — platform-level role, outside any organization. Creates orgs, assigns initial Org Admin. **MVP: seeded and operated via CLI/DB script, not a UI.**
- **Org Admin** — tenant-level role. Provisions members, manages members within their org.
- **Member** — tenant-level role. Queries KBs their org owns.

**Public self-signup is removed.** Users only exist because a higher-tier role provisioned them.

---

## 3. Schema Changes (MVP)

### New table: `platform_admins`
```sql
platform_admins (
    id uuid PK,
    user_id uuid FK → users UNIQUE,
    created_at timestamptz
)
```
Separate table (not a `users.is_super_admin` boolean) so platform authority lives on a distinct code path — tenant-scoped queries physically cannot leak it. Populated by CLI in MVP.

### Modified: `users`
Add:
- `must_reset_password boolean DEFAULT true`
- `password_reset_at timestamptz`
- `invited_by uuid FK → users`

### Modified: `org_members`
- Change role CHECK to `('org_admin','member')` — `'owner'` removed.
- Add `invited_at timestamptz`
- Add `joined_at timestamptz` (null until first login is completed)

**Deferred (not in MVP):** `removed_at` (soft-delete) — hard-delete membership for MVP; soft-delete added when audit compliance requires it.

### `organizations` — no MVP additions
`status`, `max_members`, `max_kbs` fields all deferred until suspend/billing/tiering are real needs. Adding them now creates surface that isn't exercised.

### New table: `provisioning_events`
```sql
provisioning_events (
    id uuid PK,
    actor_user_id uuid FK → users,   -- who did it
    action text,                      -- 'org_created', 'member_invited',
                                      -- 'password_reset', 'role_changed',
                                      -- 'member_removed', etc.
    target_org_id uuid,
    target_user_id uuid,
    metadata jsonb,
    created_at timestamptz
)
```
Audit log for every provisioning action. Kept in MVP — retrofitting audit logs later loses history that came before the retrofit.

---

## 4. Provisioning Flows (MVP)

### 4.1 Org creation — CLI / DB script (MVP)
1. Operator runs a CLI command with org name + initial Org Admin email.
2. Script writes `organizations` row, provisions the Org Admin user, writes `org_members` row with `role='org_admin'`, writes `provisioning_events` entry.
3. Same OTP-generation logic as member provisioning (see 4.2) applies to the initial Org Admin.

Rationale: the interesting engineering is at the tenant layer, not operator tooling. A CLI is enough for MVP; the admin panel is deferred.

### 4.2 Member provisioning — OTP mode only (MVP)
1. Org Admin enters member email + name via the Org Dashboard.
2. System generates cryptographically random OTP (`secrets.token_urlsafe(16)`, 16+ chars).
3. Writes `users` row (`must_reset_password=true`), `org_members` row (`role='member'`, `joined_at=null`), `provisioning_events` entry.
4. **Password shown ONCE to the Org Admin**, delivered out-of-band. Never emailed.
   - Rationale: email is persistent, forwardable, breach-prone. Mirrors AWS IAM initial credentials — deliberate, not a limitation.

**Deferred:** signed invite-link mode (Mode B in earlier draft). Adds a whole email/token flow that MVP doesn't need — OTP is complete on its own.

### 4.3 Member first login
1. Member authenticates with OTP.
2. Auth middleware sees `must_reset_password=true` → redirects to `/reset-password`.
3. Every other route returns 403 until reset completes.
4. On successful reset: `must_reset_password=false`, `joined_at=NOW()`, `password_reset_at=NOW()`, audit event written.

### 4.4 Removal (MVP)
Member removal → hard-delete of `org_members` row + audit event. Simple and correct for MVP volume.

**Deferred:** soft-delete via `removed_at`; org suspension; org soft-delete. Add when audit compliance or reversible-action requirements arrive.

---

## 5. Self-Built Auth — Pre-Build Decisions (Locked)

Self-built auth is kept. To make it defensible instead of risky, four decisions are locked before build starts:

1. **Password hashing** → `argon2-cffi` (preferred) or `passlib[bcrypt]`. No hand-rolled hashing.
2. **Session strategy** → **server-side sessions stored in Postgres**, not JWT.
   - Rationale: server-side sessions can be revoked instantly when a member is removed. Under provisioned tenancy where authority can be pulled at any time, instant revocation matters more than JWT statelessness.
3. **OTP generation** → `secrets.token_urlsafe(...)` only. Never `random`, never string manipulation on `uuid4`.
4. **Rate limiting** → `slowapi` (or equivalent FastAPI middleware).
   - Login endpoints: IP-keyed, aggressive.
   - Invitation endpoints: authenticated-user-keyed, tighter than normal API traffic.
   - Password reset endpoints: both IP- and user-keyed.

---

## 6. Engineering Decisions Worth Defending (Interview-Facing)

Every one of these is a deliberate architectural choice with a specific "why":

1. **Provisioned tenancy over self-serve** — verified provisioning event vs. anonymous org creation; correct tradeoff for a product handling org-owned sensitive documents.
2. **`platform_admins` as a separate table, not a `users.is_super_admin` flag** — hard boundary between platform and tenant authority; no tenant query can accidentally leak platform-level rights.
3. **One-time passwords shown once, out-of-band** — email is a persistent, forwardable, breach-prone channel; mirrors AWS IAM initial credentials pattern.
4. **`must_reset_password` enforced at auth middleware, not per-route** — centralizes the security invariant; new routes cannot accidentally bypass it.
5. **Audit log (`provisioning_events`) as a first-class table on day one** — retrofitting loses all history that came before the retrofit; security review will ask for it.
6. **`org_admin` role name instead of `owner`** — platform admin is the real owner under provisioned tenancy; naming reflects the true permission model.
7. **Rate-limit invitation and password-reset endpoints separately** — real abuse potential (mass provisioning, enumeration) if an Org Admin account is compromised.
8. **Server-side sessions, not JWTs** — instant revocation matters under provisioned tenancy where authority is granted and withdrawn actively.
9. **Self-built auth kept intentionally** — an auth-as-a-service provider (Clerk, Auth0, Supabase Auth) would save ~40% of the work but not handle the 60% that matters here: provisioned-only creation, platform-vs-tenant authority separation, custom OTP flow, in-database audit joinable with app data, per-endpoint rate limits. Also aligns with the product's data-sovereignty posture.
10. **MVP scope judgment — thin but architecturally correct** — the full three-tier architecture is designed and specified, but MVP ships only the tenant-facing surface. The Super Admin data model, permission checks, and audit log exist from day one; the Super Admin UI does not. This is deliberate scoping to protect the RAG differentiator (the actual product story) from being crowded out by operator tooling. The architecture supports the full model — MVP just doesn't build every surface for it yet.

---

## 7. Deferred (Not MVP, Reserved for Later)

Everything below is intentionally cut from MVP. Each has a clear trigger for when to build it:

- **Super Admin UI / admin panel** — build when operator workflow needs to move off CLI (e.g. multiple operators, or non-technical operators).
- **Signed invite-link mode** — build when OTP out-of-band delivery becomes a friction point at scale.
- **`removed_at` on `org_members`** — build when audit compliance requires historical membership records.
- **Org suspend / soft-delete via `status`** — build when reversible org-level actions become a real need.
- **`max_members` / `max_kbs`** — build when billing tiers are wired in.
- **MFA (TOTP)** — worth adding once base auth is stable.
- **Billing tiers** — later.
- **SSO/SAML** — enterprise-only; provisioning model is compatible when needed.
- **Configurable per-org password policy** — MVP uses a single platform-wide policy.

---

## 8. Sections in `build-spec.md` That Need Rewriting

For the handoff, these sections of the original build-spec should be updated in line with the changes above:

- **§4 Postgres Schema** — apply the schema changes in §3 of this doc (note: `organizations`, `removed_at`, `max_members`, `max_kbs` are all deferred, not in MVP).
- **§7 Infrastructure Decisions** — the "Self-built" auth line stays, but reference §5 of this doc for the locked implementation decisions.
- **New section (§10 or similar) — Auth & Tenancy** — pull in §2, §4, §5, §6 of this doc as the authoritative flows/decisions.
