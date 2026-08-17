"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { AnimatePresence, motion } from "framer-motion";
import { kbs, orgs } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useResource, errorMessage } from "@/lib/useResource";
import { Card } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { TextField } from "@/components/ui/TextField";
import { LoadError } from "@/components/ui/LoadError";
import { PageHeader } from "@/components/PageHeader";
import { PageFade } from "@/components/PageFade";
import { EASE, staggerContainer, listItem } from "@/lib/motion";

export default function KBDashboardPage() {
  const { orgId } = useParams<{ orgId: string }>();
  const { user } = useAuth();
  const fetchKbs = useCallback(() => kbs.list(orgId), [orgId]);
  const { data: list, error: listError, loading, reload } = useResource(
    fetchKbs,
    "Couldn't load knowledge bases."
  );
  const [isOrgAdmin, setIsOrgAdmin] = useState(false);
  const [showForm, setShowForm] = useState(false);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [nameError, setNameError] = useState<string | null>(null);
  const [descriptionError, setDescriptionError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);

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

  async function handleCreate(e: FormEvent) {
    e.preventDefault();
    setError(null);

    const trimmedName = name.trim();
    const trimmedDescription = description.trim();
    setNameError(trimmedName ? null : "Name is required");
    setDescriptionError(trimmedDescription ? null : "Description is required");
    if (!trimmedName || !trimmedDescription) return;

    setCreating(true);
    try {
      await kbs.create(orgId, trimmedName, trimmedDescription);
      reload();
      setName("");
      setDescription("");
      setShowForm(false);
    } catch (err) {
      setError(errorMessage(err, "Couldn't create the knowledge base."));
    } finally {
      setCreating(false);
    }
  }

  return (
    <PageFade className="px-6 py-8">
      <PageHeader
        title="Knowledge bases"
        subtitle="Each one is a separate collection you can query alone or together."
        action={
          isOrgAdmin && (
            <Button onClick={() => setShowForm((v) => !v)} variant={showForm ? "secondary" : "primary"}>
              {showForm ? "Cancel" : "New knowledge base"}
            </Button>
          )
        }
      />

      <AnimatePresence initial={false}>
        {isOrgAdmin && showForm && (
          <motion.div
            initial={{ opacity: 0, height: 0, marginTop: 0 }}
            animate={{ opacity: 1, height: "auto", marginTop: 24 }}
            exit={{ opacity: 0, height: 0, marginTop: 0 }}
            transition={{ duration: 0.35, ease: EASE }}
            className="overflow-hidden"
          >
            <Card className="p-6">
              <form onSubmit={handleCreate} className="flex flex-col gap-4">
                <TextField
                  label="Name"
                  required
                  value={name}
                  onChange={(e) => {
                    setName(e.target.value);
                    if (nameError) setNameError(null);
                  }}
                  error={nameError ?? undefined}
                  placeholder="Legal Docs"
                />
                <TextField
                  label="Description"
                  required
                  value={description}
                  onChange={(e) => {
                    setDescription(e.target.value);
                    if (descriptionError) setDescriptionError(null);
                  }}
                  error={descriptionError ?? undefined}
                  placeholder="Vendor contracts and policies"
                />
                {error && <p className="text-sm text-wine">{error}</p>}
                <Button type="submit" disabled={creating} className="self-start">
                  {creating ? "Creating…" : "Create knowledge base"}
                </Button>
              </form>
            </Card>
          </motion.div>
        )}
      </AnimatePresence>

      <motion.div
        className="mt-6 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3"
        initial="hidden"
        animate="visible"
        variants={staggerContainer}
      >
        {loading && <p className="text-sm text-text-muted">Loading…</p>}
        {listError && (
          <div className="col-span-full">
            <LoadError message={listError} onRetry={reload} />
          </div>
        )}
        {list?.length === 0 && !showForm && !listError && (
          <Card className="col-span-full p-6 text-sm text-text-muted">
            No knowledge bases yet. Create one to start uploading documents.
          </Card>
        )}
        {list?.map((kb) => (
          <motion.div key={kb.id} variants={listItem} layout>
            <Link href={`/orgs/${orgId}/kbs/${kb.id}`}>
              <Card className="flex h-full flex-col p-5 transition-colors hover:border-wine">
                <div className="flex items-start justify-between gap-2">
                  <span className="font-display text-lg">{kb.name}</span>
                  {kb.status === "archived" && (
                    <span className="font-mono text-xs uppercase tracking-wide text-text-muted">archived</span>
                  )}
                </div>
                {kb.description && <p className="mt-1.5 text-sm text-text-muted">{kb.description}</p>}
              </Card>
            </Link>
          </motion.div>
        ))}
      </motion.div>
    </PageFade>
  );
}
