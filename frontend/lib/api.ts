const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000";
const TOKEN_COOKIE = "rag_token";

export function getToken(): string | null {
  if (typeof document === "undefined") return null;
  const match = document.cookie.match(new RegExp(`(?:^|; )${TOKEN_COOKIE}=([^;]*)`));
  return match ? decodeURIComponent(match[1]) : null;
}

// Secure is safe unconditionally here (not just in prod): it just means the
// cookie is only ever set/read on an HTTPS page, and local dev already runs
// http://127.0.0.1 with no Secure requirement conflict since the browser
// only enforces Secure on https:// pages in the first place.
export function setToken(token: string) {
  // 24h, matches the backend's JWT_EXPIRE_MINUTES default (1440).
  document.cookie = `${TOKEN_COOKIE}=${encodeURIComponent(token)}; path=/; max-age=86400; SameSite=Lax; Secure`;
}

export function clearToken() {
  document.cookie = `${TOKEN_COOKIE}=; path=/; max-age=0; SameSite=Lax; Secure`;
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

// Auto-retry is scoped to GET — it's the only method safe to replay blindly.
// POST/PATCH/DELETE never retry here: a network failure after the server
// already processed the write (e.g. a delete that succeeded but the response
// didn't make it back) would otherwise resubmit and double the side effect.
// Those still fail fast with a real error, same as before — every call site
// already surfaces that via a caught ApiError and a "Retry" button/state
// the user drives explicitly.
const GET_RETRIES = 2;
const RETRY_BASE_MS = 400;
const RETRYABLE_STATUS = new Set([502, 503, 504]);

async function fetchWithRetry(url: string, init: RequestInit, retryable: boolean): Promise<Response> {
  for (let attempt = 0; ; attempt++) {
    let res: Response;
    try {
      res = await fetch(url, init);
    } catch (err) {
      if (!retryable || attempt >= GET_RETRIES) throw err;
      await new Promise((resolve) => setTimeout(resolve, RETRY_BASE_MS * 2 ** attempt));
      continue;
    }
    if (res.ok || !retryable || !RETRYABLE_STATUS.has(res.status) || attempt >= GET_RETRIES) {
      return res;
    }
    await new Promise((resolve) => setTimeout(resolve, RETRY_BASE_MS * 2 ** attempt));
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const token = getToken();
  const headers = new Headers(init?.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init?.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const method = (init?.method ?? "GET").toUpperCase();
  const res = await fetchWithRetry(`${API_URL}${path}`, { ...init, headers }, method === "GET");

  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = body.detail ?? detail;
    } catch {
      // response wasn't JSON — keep statusText
    }
    throw new ApiError(res.status, detail);
  }

  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

// ---- Types (mirror backend/app/schemas/*.py) ----

export type User = {
  id: string;
  email: string;
  name: string | null;
  must_reset_password: boolean;
  is_platform_admin: boolean;
};

export type Organization = { id: string; name: string; created_at: string };

export type Member = {
  id: string;
  user_id: string;
  email: string;
  name: string | null;
  role: "org_admin" | "member";
  created_at: string;
};

export type MemberInviteResult = Member & { one_time_password: string };

export type KnowledgeBase = {
  id: string;
  org_id: string;
  name: string;
  description: string | null;
  status: "active" | "archived";
  created_at: string;
  document_count: number;
};

export type DocumentStatus = "pending" | "indexing" | "ready" | "error";

export type KBDocument = {
  id: string;
  kb_id: string;
  org_id: string;
  title: string;
  file_type: string;
  status: DocumentStatus;
  progress_message: string | null;
  chunk_count: number | null;
  created_at: string;
};

export type Conversation = {
  id: string;
  org_id: string;
  user_id: string;
  title: string | null;
  kb_ids: string[];
  created_at: string;
  updated_at: string;
};

export type Citation = {
  n: number;
  kb_id: string;
  kb_name: string;
  document_id: string;
  document_title: string;
  excerpt: string;
};

export type Message = {
  id: string;
  role: "user" | "assistant";
  content: string;
  citations: Citation[] | null;
  created_at: string;
};

// ---- Auth ----

export const auth = {
  login: (email: string, password: string) =>
    request<{ session_token: string; must_reset_password: boolean }>("/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }),
  logout: () => request<void>("/auth/logout", { method: "POST" }),
  resetPassword: (newPassword: string) =>
    request<User>("/auth/reset-password", {
      method: "POST",
      body: JSON.stringify({ new_password: newPassword }),
    }),
  me: () => request<User>("/auth/me"),
};

// ---- Orgs ----

export const orgs = {
  list: () => request<Organization[]>("/orgs"),
  members: (orgId: string) => request<Member[]>(`/orgs/${orgId}/members`),
  invite: (orgId: string, email: string, name?: string) =>
    request<MemberInviteResult>(`/orgs/${orgId}/members`, {
      method: "POST",
      body: JSON.stringify({ email, name }),
    }),
};

// ---- Platform admin ----

export type AdminOrgListItem = { id: string; name: string; created_at: string; member_count: number };

export type AdminOrgCreateResult = {
  organization: AdminOrgListItem;
  admin_email: string;
  one_time_password: string;
};

export const admin = {
  listOrgs: () => request<AdminOrgListItem[]>("/admin/orgs"),
  createOrg: (orgName: string, adminEmail: string, adminName?: string) =>
    request<AdminOrgCreateResult>("/admin/orgs", {
      method: "POST",
      body: JSON.stringify({ org_name: orgName, admin_email: adminEmail, admin_name: adminName }),
    }),
};

// ---- Knowledge bases ----

export const kbs = {
  list: (orgId: string) => request<KnowledgeBase[]>(`/orgs/${orgId}/kbs`),
  get: (orgId: string, kbId: string) => request<KnowledgeBase>(`/orgs/${orgId}/kbs/${kbId}`),
  create: (orgId: string, name: string, description: string) =>
    request<KnowledgeBase>(`/orgs/${orgId}/kbs`, {
      method: "POST",
      body: JSON.stringify({ name, description }),
    }),
  archive: (orgId: string, kbId: string) =>
    request<KnowledgeBase>(`/orgs/${orgId}/kbs/${kbId}/archive`, { method: "PATCH" }),
  delete: (orgId: string, kbId: string) =>
    request<void>(`/orgs/${orgId}/kbs/${kbId}`, { method: "DELETE" }),
};

// ---- Documents ----

async function downloadBlob(path: string): Promise<Blob> {
  const token = getToken();
  const headers = new Headers();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const res = await fetchWithRetry(`${API_URL}${path}`, { headers }, true);
  if (!res.ok) throw new ApiError(res.status, res.statusText);
  return res.blob();
}

export const documents = {
  list: (orgId: string, kbId: string) =>
    request<KBDocument[]>(`/orgs/${orgId}/kbs/${kbId}/documents`),
  get: (orgId: string, kbId: string, documentId: string) =>
    request<KBDocument>(`/orgs/${orgId}/kbs/${kbId}/documents/${documentId}`),
  upload: (orgId: string, kbId: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<KBDocument>(`/orgs/${orgId}/kbs/${kbId}/documents`, {
      method: "POST",
      body: form,
    });
  },
  download: (orgId: string, kbId: string, documentId: string) =>
    downloadBlob(`/orgs/${orgId}/kbs/${kbId}/documents/${documentId}/download`),
  delete: (orgId: string, kbId: string, documentId: string) =>
    request<void>(`/orgs/${orgId}/kbs/${kbId}/documents/${documentId}`, { method: "DELETE" }),
};

// ---- Conversations ----

export const conversations = {
  list: (orgId: string) => request<Conversation[]>(`/orgs/${orgId}/conversations`),
  get: (orgId: string, conversationId: string) =>
    request<Conversation>(`/orgs/${orgId}/conversations/${conversationId}`),
  create: (orgId: string, kbIds: string[], title?: string) =>
    request<Conversation>(`/orgs/${orgId}/conversations`, {
      method: "POST",
      body: JSON.stringify({ kb_ids: kbIds, title }),
    }),
  messages: (orgId: string, conversationId: string) =>
    request<Message[]>(`/orgs/${orgId}/conversations/${conversationId}/messages`),
  delete: (orgId: string, conversationId: string) =>
    request<void>(`/orgs/${orgId}/conversations/${conversationId}`, { method: "DELETE" }),
};

export function chatUrl(orgId: string, conversationId: string) {
  return `${API_URL}/orgs/${orgId}/conversations/${conversationId}/chat`;
}
