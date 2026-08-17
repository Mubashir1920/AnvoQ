"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { AnimatePresence, motion } from "framer-motion";
import {
  documents as documentsApi,
  kbs,
  orgs,
  type KBDocument,
  type KnowledgeBase,
} from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { errorMessage } from "@/lib/useResource";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { Button } from "@/components/ui/Button";
import { LoadError } from "@/components/ui/LoadError";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { PageHeader } from "@/components/PageHeader";
import { PageFade } from "@/components/PageFade";
import { listItem } from "@/lib/motion";
import { UploadDropzone } from "@/components/UploadDropzone";

const IN_PROGRESS = new Set(["pending", "indexing"]);

export default function KBDetailPage() {
  const { orgId, kbId } = useParams<{ orgId: string; kbId: string }>();
  const router = useRouter();
  const { user } = useAuth();
  const [kb, setKb] = useState<KnowledgeBase | null>(null);
  const [kbError, setKbError] = useState<string | null>(null);
  const [docs, setDocs] = useState<KBDocument[] | null>(null);
  // Set only when we have no usable data at all (first load failed) — a
  // poll failure with existing docs on screen doesn't blow those away, it
  // just means the next refresh will retry on its own.
  const [docsError, setDocsError] = useState<string | null>(null);
  const [isOrgAdmin, setIsOrgAdmin] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [busyDocId, setBusyDocId] = useState<string | null>(null);
  const [pendingDelete, setPendingDelete] = useState<KBDocument | null>(null);
  const [pendingDeleteKb, setPendingDeleteKb] = useState(false);
  const [deletingKb, setDeletingKb] = useState(false);
  const [kbDeleteError, setKbDeleteError] = useState<string | null>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const loadKb = useCallback(() => {
    setKbError(null);
    kbs
      .get(orgId, kbId)
      .then(setKb)
      .catch((err) => setKbError(errorMessage(err, "Couldn't load this knowledge base.")));
  }, [orgId, kbId]);

  const loadDocs = useCallback(() => {
    documentsApi
      .list(orgId, kbId)
      .then((list) => {
        setDocs(list);
        setDocsError(null);
      })
      .catch((err) => setDocsError(errorMessage(err, "Couldn't load documents.")));
  }, [orgId, kbId]);

  useEffect(() => {
    // Mount-time bootstrap from the API, not a cascading setState.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    loadKb();
    loadDocs();
  }, [loadKb, loadDocs]);

  useEffect(() => {
    if (!user) return;
    orgs
      .members(orgId)
      .then((members) => {
        const mine = members.find((m) => m.user_id === user.id);
        setIsOrgAdmin(mine?.role === "org_admin");
      })
      .catch(() => setIsOrgAdmin(false));
  }, [orgId, user]);

  useEffect(() => {
    const hasInProgress = docs?.some((d) => IN_PROGRESS.has(d.status));
    if (hasInProgress && !pollRef.current) {
      pollRef.current = setInterval(loadDocs, 3000);
    }
    if (!hasInProgress && pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
    return () => {
      if (pollRef.current) clearInterval(pollRef.current);
      pollRef.current = null;
    };
  }, [docs, loadDocs]);

  async function handleUpload(file: File) {
    setUploadError(null);
    setUploading(true);
    try {
      const doc = await documentsApi.upload(orgId, kbId, file);
      // A poll fired between the upload starting and this resolving can
      // already have fetched this same row (its status was already
      // committed server-side) — dedupe by id rather than blindly
      // prepending, or it renders twice with a duplicate React key.
      setDocs((prev) => [doc, ...(prev ?? []).filter((d) => d.id !== doc.id)]);
    } catch (err) {
      setUploadError(errorMessage(err, "Upload failed."));
    } finally {
      setUploading(false);
    }
  }

  async function handleDownload(doc: KBDocument) {
    setBusyDocId(doc.id);
    try {
      const blob = await documentsApi.download(orgId, kbId, doc.id);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = doc.title;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setUploadError(errorMessage(err, "Couldn't download that document."));
    } finally {
      setBusyDocId(null);
    }
  }

  async function confirmDelete() {
    const doc = pendingDelete;
    if (!doc) return;

    setBusyDocId(doc.id);
    try {
      await documentsApi.delete(orgId, kbId, doc.id);
      setDocs((prev) => (prev ?? []).filter((d) => d.id !== doc.id));
      setPendingDelete(null);
    } catch (err) {
      setPendingDelete(null);
      setUploadError(errorMessage(err, "Couldn't delete that document."));
    } finally {
      setBusyDocId(null);
    }
  }

  async function confirmDeleteKb() {
    setKbDeleteError(null);
    setDeletingKb(true);
    try {
      await kbs.delete(orgId, kbId);
      router.push(`/orgs/${orgId}`);
    } catch (err) {
      setPendingDeleteKb(false);
      setKbDeleteError(errorMessage(err, "Couldn't delete this knowledge base."));
    } finally {
      setDeletingKb(false);
    }
  }

  return (
    <PageFade motionKey={kbId} className="px-6 py-8">
      {kbError ? (
        <LoadError message={kbError} onRetry={loadKb} />
      ) : (
        <PageHeader
          title={kb?.name ?? "…"}
          subtitle={kb?.description ?? undefined}
          leading={
            <Link
              href={`/orgs/${orgId}`}
              aria-label="Back to knowledge bases"
              className="mt-1 flex shrink-0 items-center justify-center rounded-sm p-1.5 text-text-muted transition-colors hover:bg-paper-dim hover:text-text"
            >
              <svg
                xmlns="http://www.w3.org/2000/svg"
                width="18"
                height="18"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <path d="M19 12H5" />
                <path d="M12 19l-7-7 7-7" />
              </svg>
            </Link>
          }
          action={
            isOrgAdmin && (
              <Button variant="danger" onClick={() => setPendingDeleteKb(true)}>
                Delete knowledge base
              </Button>
            )
          }
        />
      )}
      {kbDeleteError && <p className="mt-2 text-sm text-wine">{kbDeleteError}</p>}

      <div className="mt-6">
        {isOrgAdmin && (
          <>
            <UploadDropzone onFile={handleUpload} disabled={uploading} />
            {uploading && <p className="mt-2 text-sm text-text-muted">Uploading…</p>}
          </>
        )}
        {uploadError && <p className="mt-2 text-sm text-wine">{uploadError}</p>}
      </div>

      <h2 className="mt-8 font-display text-lg">Documents</h2>
      <div className="mt-3 flex flex-col divide-y divide-line border-t border-line">
        {docs === null && !docsError && <p className="py-4 text-sm text-text-muted">Loading…</p>}
        {docs === null && docsError && (
          <div className="py-4">
            <LoadError message={docsError} onRetry={loadDocs} />
          </div>
        )}
        {docs?.length === 0 && !docsError && (
          <p className="py-4 text-sm text-text-muted">No documents yet — upload a PDF above.</p>
        )}
        <AnimatePresence initial={false}>
          {docs?.map((doc) => (
            <motion.div
              key={doc.id}
              layout
              variants={listItem}
              initial="hidden"
              animate="visible"
              exit="exit"
              className="flex items-center justify-between gap-4 py-3"
            >
              <div className="min-w-0">
                <p className="truncate text-sm">{doc.title}</p>
                {doc.status === "error" && doc.progress_message && (
                  <p className="mt-0.5 text-xs text-wine">{doc.progress_message}</p>
                )}
              </div>
              <div className="flex shrink-0 items-center gap-4">
                {doc.chunk_count !== null && (
                  <span className="font-mono text-xs text-text-muted">{doc.chunk_count} chunks</span>
                )}
                <StatusBadge status={doc.status} />
                <Button
                  variant="ghost"
                  className="px-2 py-1 text-xs"
                  disabled={busyDocId === doc.id}
                  onClick={() => handleDownload(doc)}
                >
                  Download
                </Button>
                {isOrgAdmin && (
                  <Button
                    variant="danger"
                    className="px-2 py-1 text-xs"
                    disabled={busyDocId === doc.id}
                    onClick={() => setPendingDelete(doc)}
                  >
                    Delete
                  </Button>
                )}
              </div>
            </motion.div>
          ))}
        </AnimatePresence>
        {docs !== null && docsError && (
          <p className="py-2 text-xs text-wine">
            {docsError} — showing the last loaded list.{" "}
            <button onClick={loadDocs} className="underline underline-offset-2">
              Retry
            </button>
          </p>
        )}
      </div>

      <ConfirmDialog
        open={pendingDelete !== null}
        title="Delete document?"
        description={`"${pendingDelete?.title}" will be permanently removed from this knowledge base.`}
        loading={pendingDelete !== null && busyDocId === pendingDelete.id}
        onConfirm={confirmDelete}
        onCancel={() => setPendingDelete(null)}
      />

      <ConfirmDialog
        open={pendingDeleteKb}
        title="Delete knowledge base?"
        description={`"${kb?.name}" and all of its documents will be permanently deleted. This can't be undone.`}
        loading={deletingKb}
        onConfirm={confirmDeleteKb}
        onCancel={() => setPendingDeleteKb(false)}
      />
    </PageFade>
  );
}
