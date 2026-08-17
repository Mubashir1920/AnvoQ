import { getToken } from "./api";

export type ChatEvent =
  | { token: string }
  | { citations: import("./api").Citation[] }
  | { error: string };

// Retries only cover *establishing* the connection — a network blip or the
// server briefly unavailable (502/503/504) before a single byte comes back.
// Once tokens have started streaming, a drop is never retried here: retrying
// would resubmit the question and risk a duplicate answer, so a mid-stream
// failure surfaces as a normal error/{error} event instead and the caller
// decides whether to let the user ask again.
const CONNECT_RETRIES = 2;
const RETRY_BASE_MS = 500;
const RETRYABLE_STATUS = new Set([502, 503, 504]);

function isRetryableStatus(status: number): boolean {
  return RETRYABLE_STATUS.has(status);
}

/** POST-based SSE reader — EventSource only supports GET, and the chat
 * endpoint needs a JSON body + Authorization header. */
export async function* streamChat(url: string, question: string): AsyncGenerator<ChatEvent> {
  const token = getToken();
  const init: RequestInit = {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify({ question }),
  };

  let res: Response | undefined;
  let lastErr: unknown;
  for (let attempt = 0; attempt <= CONNECT_RETRIES; attempt++) {
    try {
      res = await fetch(url, init);
      if (res.ok || !isRetryableStatus(res.status)) break;
      lastErr = new Error(`Chat request failed: ${res.status} ${res.statusText}`);
    } catch (err) {
      lastErr = err;
      res = undefined;
    }
    if (attempt < CONNECT_RETRIES) {
      await new Promise((resolve) => setTimeout(resolve, RETRY_BASE_MS * 2 ** attempt));
    }
  }

  if (!res) throw lastErr ?? new Error("Chat request failed: no response");
  if (!res.ok || !res.body) {
    throw new Error(`Chat request failed: ${res.status} ${res.statusText}`);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    let sep;
    while ((sep = buffer.indexOf("\n\n")) !== -1) {
      const rawEvent = buffer.slice(0, sep);
      buffer = buffer.slice(sep + 2);

      const line = rawEvent.split("\n").find((l) => l.startsWith("data: "));
      if (!line) continue;
      yield JSON.parse(line.slice(6)) as ChatEvent;
    }
  }
}
