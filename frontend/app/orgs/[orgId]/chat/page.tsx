"use client";

import { useCallback, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { kbs, conversations } from "@/lib/api";
import { useResource, errorMessage } from "@/lib/useResource";
import { KBMultiSelect } from "@/components/KBMultiSelect";
import { Button } from "@/components/ui/Button";
import { LoadError } from "@/components/ui/LoadError";
import { PageHeader } from "@/components/PageHeader";
import { PageFade } from "@/components/PageFade";

export default function NewChatPage() {
  const { orgId } = useParams<{ orgId: string }>();
  const router = useRouter();
  const fetchActiveKbs = useCallback(
    () =>
      kbs
        .list(orgId)
        .then((all) => all.filter((k) => k.status === "active" && k.document_count > 0)),
    [orgId]
  );
  const { data: options, error: loadError, loading, reload } = useResource(
    fetchActiveKbs,
    "Couldn't load knowledge bases."
  );
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function start() {
    setError(null);
    setStarting(true);
    try {
      const conversation = await conversations.create(orgId, Array.from(selected));
      router.push(`/orgs/${orgId}/chat/${conversation.id}`);
    } catch (err) {
      setError(errorMessage(err, "Couldn't start the conversation."));
    } finally {
      setStarting(false);
    }
  }

  return (
    <PageFade className="max-w-2xl px-6 py-8">
      <PageHeader
        title="New conversation"
        subtitle="Pick one or more knowledge bases. Answers are ranked fairly across all of them, with sources attributed per KB."
      />

      <div className="mt-6">
        {loading && <p className="text-sm text-text-muted">Loading…</p>}
        {loadError && <LoadError message={loadError} onRetry={reload} />}
        {options?.length === 0 && !loadError && (
          <p className="text-sm text-text-muted">
            No knowledge bases with uploaded documents yet — upload a PDF to one first.
          </p>
        )}
        {options && options.length > 0 && <KBMultiSelect options={options} selected={selected} onChange={setSelected} />}
      </div>

      {error && <p className="mt-3 text-sm text-wine">{error}</p>}

      <Button onClick={start} disabled={selected.size === 0 || starting} className="mt-6">
        {starting ? "Starting…" : `Start chat${selected.size ? ` (${selected.size} selected)` : ""}`}
      </Button>
    </PageFade>
  );
}
