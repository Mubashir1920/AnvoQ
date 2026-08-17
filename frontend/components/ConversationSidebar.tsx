"use client";

import Link from "next/link";
import { useParams, usePathname, useRouter } from "next/navigation";
import { useCallback, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { conversations, type Conversation } from "@/lib/api";
import { useResource, errorMessage } from "@/lib/useResource";
import { Button } from "@/components/ui/Button";
import { LoadErrorInline } from "@/components/ui/LoadError";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { staggerContainer, listItem } from "@/lib/motion";

export function ConversationSidebar() {
  const { orgId } = useParams<{ orgId: string }>();
  const pathname = usePathname();
  const router = useRouter();
  // pathname is deliberately a dep even though unused in the body — it
  // forces a new fetcher identity on navigation (e.g. right after creating
  // a conversation), which is what tells useResource to refetch.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const fetchConversations = useCallback(() => conversations.list(orgId), [orgId, pathname]);
  const { data: list, error: loadError, loading, reload } = useResource(
    fetchConversations,
    "Couldn't load conversations."
  );
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [pendingDelete, setPendingDelete] = useState<Conversation | null>(null);
  const [deleting, setDeleting] = useState(false);

  function requestDelete(e: React.MouseEvent, conversation: Conversation) {
    e.preventDefault();
    e.stopPropagation();
    setDeleteError(null);
    setPendingDelete(conversation);
  }

  async function confirmDelete() {
    const conversation = pendingDelete;
    if (!conversation) return;

    setDeleteError(null);
    setDeleting(true);
    try {
      await conversations.delete(orgId, conversation.id);
      setPendingDelete(null);
      reload();
      if (pathname === `/orgs/${orgId}/chat/${conversation.id}`) {
        router.push(`/orgs/${orgId}/chat`);
      }
    } catch (err) {
      setPendingDelete(null);
      setDeleteError(errorMessage(err, "Couldn't delete that conversation."));
    } finally {
      setDeleting(false);
    }
  }

  return (
    <aside className="flex w-full shrink-0 flex-col border-b border-line px-4 py-4 md:h-full md:w-64 md:overflow-hidden md:border-b-0 md:border-r md:py-6">
      <Link href={`/orgs/${orgId}/chat`}>
        <Button variant="secondary" className="w-full">
          New chat
        </Button>
      </Link>

      {deleteError && <p className="mt-2 text-xs text-wine">{deleteError}</p>}

      <motion.div
        className="mt-4 flex max-h-48 flex-col gap-0.5 overflow-y-auto md:min-h-0 md:max-h-none md:flex-1"
        initial="hidden"
        animate="visible"
        variants={staggerContainer}
      >
        {loading && <p className="px-2 py-2 text-xs text-text-muted">Loading…</p>}
        {loadError && <LoadErrorInline message={loadError} onRetry={reload} />}
        {list?.length === 0 && !loadError && (
          <p className="px-2 py-2 text-xs text-text-muted">No conversations yet.</p>
        )}
        <AnimatePresence initial={false}>
          {list?.map((c) => {
            const href = `/orgs/${orgId}/chat/${c.id}`;
            const active = pathname === href;
            return (
              <motion.div
                key={c.id}
                layout
                variants={listItem}
                initial="hidden"
                animate="visible"
                exit="exit"
                className={`group flex items-center gap-1 rounded-sm transition-colors ${
                  active ? "bg-paper-dim text-wine font-medium" : "text-text-muted hover:text-text hover:bg-paper-dim"
                }`}
              >
                <Link href={href} className="min-w-0 flex-1 truncate px-2 py-2 text-sm">
                  {c.title || "Untitled conversation"}
                </Link>
                <button
                  type="button"
                  onClick={(e) => requestDelete(e, c)}
                  aria-label="Delete conversation"
                  className="shrink-0 rounded-sm p-2 text-text-muted opacity-0 transition-opacity hover:text-wine group-hover:opacity-100 focus-visible:opacity-100"
                >
                  <svg
                    xmlns="http://www.w3.org/2000/svg"
                    width="14"
                    height="14"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    aria-hidden="true"
                  >
                    <path d="M3 6h18" />
                    <path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />
                    <path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6" />
                    <line x1="10" y1="11" x2="10" y2="17" />
                    <line x1="14" y1="11" x2="14" y2="17" />
                  </svg>
                </button>
              </motion.div>
            );
          })}
        </AnimatePresence>
      </motion.div>

      <ConfirmDialog
        open={pendingDelete !== null}
        title="Delete conversation?"
        description={`"${pendingDelete?.title || "Untitled conversation"}" will be permanently deleted.`}
        loading={deleting}
        onConfirm={confirmDelete}
        onCancel={() => setPendingDelete(null)}
      />
    </aside>
  );
}
