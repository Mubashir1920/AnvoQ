"use client";

import { FormEvent, useCallback, useState } from "react";
import { useParams } from "next/navigation";
import { motion, AnimatePresence } from "framer-motion";
import { orgs } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useResource, errorMessage } from "@/lib/useResource";
import { Card } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { TextField } from "@/components/ui/TextField";
import { LoadError } from "@/components/ui/LoadError";
import { PageHeader } from "@/components/PageHeader";
import { PageFade } from "@/components/PageFade";
import { staggerContainer, listItem } from "@/lib/motion";

export default function MembersPage() {
  const { orgId } = useParams<{ orgId: string }>();
  const { user } = useAuth();
  const fetchMembers = useCallback(() => orgs.members(orgId), [orgId]);
  const { data: members, error: membersError, loading, reload } = useResource(
    fetchMembers,
    "Couldn't load members."
  );
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [inviting, setInviting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lastInvite, setLastInvite] = useState<{ email: string; otp: string } | null>(null);

  const myRole = members?.find((m) => m.user_id === user?.id)?.role;
  const canInvite = myRole === "org_admin";

  async function handleInvite(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setInviting(true);
    try {
      const result = await orgs.invite(orgId, email, name || undefined);
      setLastInvite({ email: result.email, otp: result.one_time_password });
      setEmail("");
      setName("");
      reload();
    } catch (err) {
      setError(errorMessage(err, "Couldn't add that member."));
    } finally {
      setInviting(false);
    }
  }

  return (
    <PageFade className="mx-auto max-w-2xl px-6 py-8">
      <PageHeader
        title="Members"
        subtitle="Everyone can view and query knowledge bases and download documents. Only Org Admins can add, upload to, or delete them."
      />

      <AnimatePresence>
        {lastInvite && (
          <motion.div
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: "auto" }}
            exit={{ opacity: 0, height: 0 }}
            transition={{ duration: 0.32 }}
            className="overflow-hidden"
          >
            <Card className="mt-6 border-wine p-5">
              <div className="flex items-start justify-between gap-4">
                <div>
                  <p className="text-sm font-medium">
                    One-time password for {lastInvite.email}
                  </p>
                  <p className="mt-1 text-xs text-text-muted">
                    Share this out-of-band — it won&apos;t be shown again.
                  </p>
                  <p className="mt-3 select-all rounded-sm bg-paper-raised px-3 py-2 font-mono text-sm">
                    {lastInvite.otp}
                  </p>
                </div>
                <Button variant="ghost" onClick={() => setLastInvite(null)}>
                  Dismiss
                </Button>
              </div>
            </Card>
          </motion.div>
        )}
      </AnimatePresence>

      <motion.div
        className="mt-8 flex flex-col divide-y divide-line border-t border-line"
        initial="hidden"
        animate="visible"
        variants={staggerContainer}
      >
        {loading && <p className="py-4 text-sm text-text-muted">Loading…</p>}
        {membersError && (
          <div className="py-4">
            <LoadError message={membersError} onRetry={reload} />
          </div>
        )}
        {members?.map((m) => (
          <motion.div key={m.id} variants={listItem} className="flex items-center justify-between py-3">
            <div>
              <p className="text-sm">{m.name || m.email}</p>
              <p className="text-xs text-text-muted">{m.email}</p>
            </div>
            <span className="font-mono text-xs uppercase tracking-wide text-text-muted">{m.role}</span>
          </motion.div>
        ))}
      </motion.div>

      {canInvite && (
        <Card className="mt-8 p-6">
          <h2 className="font-display text-lg">Add a member</h2>
          <p className="mt-1 text-sm text-text-muted">
            A one-time password is generated for them — you&apos;ll relay it out-of-band.
          </p>
          <form onSubmit={handleInvite} className="mt-4 flex flex-wrap items-end gap-3">
            <div className="min-w-48 flex-1">
              <TextField
                label="Email"
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </div>
            <div className="min-w-48 flex-1">
              <TextField
                label="Name"
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </div>
            <Button type="submit" disabled={inviting}>
              {inviting ? "Adding…" : "Add member"}
            </Button>
          </form>
          {error && <p className="mt-2 text-sm text-wine">{error}</p>}
        </Card>
      )}
    </PageFade>
  );
}
