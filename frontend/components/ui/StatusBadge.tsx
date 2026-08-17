import type { DocumentStatus } from "@/lib/api";

const LABEL: Record<DocumentStatus, string> = {
  pending: "pending",
  indexing: "indexing",
  ready: "ready",
  error: "error",
};

const DOT: Record<DocumentStatus, string> = {
  pending: "bg-text-muted",
  indexing: "bg-wine animate-pulse",
  ready: "bg-text",
  error: "bg-wine",
};

export function StatusBadge({ status }: { status: DocumentStatus }) {
  return (
    <span className="inline-flex items-center gap-1.5 font-mono text-xs uppercase tracking-wide text-text-muted">
      <span className={`h-1.5 w-1.5 rounded-full ${DOT[status]}`} aria-hidden />
      {LABEL[status]}
    </span>
  );
}
