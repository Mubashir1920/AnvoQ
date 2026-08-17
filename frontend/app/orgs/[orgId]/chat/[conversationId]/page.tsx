"use client";

import { FormEvent, KeyboardEvent, useCallback, useEffect, useRef, useState } from "react";
import { useParams } from "next/navigation";
import { motion } from "framer-motion";
import { conversations, kbs, chatUrl, type Citation, type Message } from "@/lib/api";
import { streamChat } from "@/lib/sse";
import { useResource, errorMessage } from "@/lib/useResource";
import { AnswerBlock } from "@/components/AnswerBlock";
import { CitationRail } from "@/components/CitationRail";
import { LoadError } from "@/components/ui/LoadError";
import { Button } from "@/components/ui/Button";
import { PageFade } from "@/components/PageFade";
import { staggerContainer, listItem, fadeIn } from "@/lib/motion";

type Turn = { role: "user" | "assistant"; content: string; citations: Citation[] | null };

export default function ChatThreadPage() {
  const { orgId, conversationId } = useParams<{ orgId: string; conversationId: string }>();
  const [turns, setTurns] = useState<Turn[] | null>(null);
  // Only meaningful while turns is still null — an empty array is a real,
  // successfully-loaded "no messages yet" state, not an error.
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [question, setQuestion] = useState("");
  const [streamingText, setStreamingText] = useState("");
  const [isStreaming, setIsStreaming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);

  const fetchSelectedKbs = useCallback(async () => {
    const [conversation, allKbs] = await Promise.all([
      conversations.get(orgId, conversationId),
      kbs.list(orgId),
    ]);
    const byId = new Map(allKbs.map((kb) => [kb.id, kb.name]));
    return conversation.kb_ids.map((id) => byId.get(id) ?? "Unknown KB");
  }, [orgId, conversationId]);
  const { data: selectedKbNames } = useResource(fetchSelectedKbs);

  const loadHistory = useCallback(() => {
    setHistoryError(null);
    conversations
      .messages(orgId, conversationId)
      .then((msgs: Message[]) => {
        // If the user already submitted a question before this (slow, but
        // possibly stale-by-the-time-it-resolves) history fetch landed,
        // don't clobber the optimistic turn(s) already on screen with it.
        setTurns((prev) =>
          prev !== null ? prev : msgs.map((m) => ({ role: m.role, content: m.content, citations: m.citations }))
        );
      })
      .catch((err) => {
        // If the user already started chatting (turns is a real array by
        // now), a failed history fetch shouldn't blank the screen — it
        // only matters as a blocking error while turns is still null.
        setHistoryError(errorMessage(err, "Couldn't load this conversation's history."));
      });
  }, [orgId, conversationId]);

  useEffect(() => {
    // Mount-time bootstrap from the API, not a cascading setState.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    loadHistory();
  }, [loadHistory]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: "end" });
  }, [turns, streamingText]);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    const q = question.trim();
    if (!q || isStreaming) return;

    setError(null);
    setQuestion("");
    setTurns((prev) => [...(prev ?? []), { role: "user", content: q, citations: null }]);
    setIsStreaming(true);
    setStreamingText("");

    let finalText = "";
    let finalCitations: Citation[] = [];
    let streamError: string | null = null;
    try {
      for await (const event of streamChat(chatUrl(orgId, conversationId), q)) {
        if ("token" in event) {
          finalText += event.token;
          setStreamingText(finalText);
        } else if ("citations" in event) {
          finalCitations = event.citations;
        } else if ("error" in event) {
          streamError = event.error;
        }
      }
    } catch {
      // Connection dropped before the backend could even send a clean
      // {error} event (network blip, server killed mid-response) — same
      // "answer may be incomplete" framing as a reported error below.
      streamError = "The connection dropped before the answer finished.";
    } finally {
      // Whatever text streamed in before the failure is real and already
      // persisted server-side (chat_chain.py) — keep it on screen instead of
      // discarding it, same as what a reload of this conversation will show.
      if (finalText) {
        setTurns((prev) => [...(prev ?? []), { role: "assistant", content: finalText, citations: finalCitations }]);
      }
      if (streamError) {
        setError(finalText ? `${streamError} The answer above may be incomplete.` : `${streamError} Try asking again.`);
      }
      setIsStreaming(false);
      setStreamingText("");
    }
  }

  function handleKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSubmit(e as unknown as FormEvent);
    }
  }

  return (
    <PageFade as="div" motionKey={conversationId} className="flex h-full flex-col">
      {selectedKbNames && selectedKbNames.length > 0 && (
        <div className="sticky top-0 z-10 flex flex-wrap items-center gap-2 border-b border-line bg-paper px-6 py-3">
          <span className="font-mono text-xs uppercase tracking-wide text-text-muted">Knowledge bases</span>
          {selectedKbNames.map((name, i) => (
            <span
              key={i}
              className="rounded-sm border border-wine/40 bg-wine/10 px-2 py-0.5 text-xs font-medium text-wine"
            >
              {name}
            </span>
          ))}
        </div>
      )}
      <div className="w-full max-w-4xl flex-1 px-6 py-8">
        <motion.div className="flex flex-col gap-8" initial="hidden" animate="visible" variants={staggerContainer}>
          {turns === null && !historyError && <p className="text-sm text-text-muted">Loading…</p>}
          {turns === null && historyError && <LoadError message={historyError} onRetry={loadHistory} />}
          {turns?.length === 0 && !isStreaming && (
            <p className="text-sm text-text-muted">
              Ask a question below. The answer will draw from every knowledge base you selected, with
              sources marked <span className="citation-marker">[1]</span> inline.
            </p>
          )}

          {turns?.map((turn, i) => (
            <motion.div key={i} variants={listItem}>
              <p className="font-mono text-xs uppercase tracking-wide text-text-muted">
                {turn.role === "user" ? "You" : "AnvoQ"}
              </p>
              {turn.role === "user" ? (
                <p className="mt-1.5 whitespace-pre-wrap text-text">{turn.content}</p>
              ) : (
                <div className="mt-1.5">
                  <AnswerBlock text={turn.content} />
                  {turn.citations && <CitationRail citations={turn.citations} />}
                </div>
              )}
            </motion.div>
          ))}

          {isStreaming && (
            <motion.div initial="hidden" animate="visible" variants={fadeIn}>
              <p className="font-mono text-xs uppercase tracking-wide text-text-muted">AnvoQ</p>
              <div className="mt-1.5">
                <AnswerBlock text={streamingText} streaming />
              </div>
            </motion.div>
          )}

          {error && <p className="text-sm text-wine">{error}</p>}
          <div ref={bottomRef} />
        </motion.div>
      </div>

      <div className="sticky bottom-0 border-t border-line bg-paper px-6 py-4">
        <form onSubmit={handleSubmit} className="flex max-w-4xl items-end gap-3">
          <textarea
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder="Ask across the selected knowledge bases…"
            rows={1}
            className="max-h-40 flex-1 resize-none rounded-sm border border-line bg-paper-raised px-3 py-2 text-sm outline-none focus-visible:border-wine"
          />
          <Button type="submit" disabled={isStreaming || !question.trim()}>
            {isStreaming ? "Asking…" : "Ask"}
          </Button>
        </form>
      </div>
    </PageFade>
  );
}
