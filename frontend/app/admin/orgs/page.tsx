"use client";

import { FormEvent, useCallback, useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { admin } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useResource, errorMessage } from "@/lib/useResource";
import { Card } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { TextField } from "@/components/ui/TextField";
import { LoadError } from "@/components/ui/LoadError";
import { ThemeToggle } from "@/components/ui/ThemeToggle";
import { PageHeader } from "@/components/PageHeader";
import { PageFade } from "@/components/PageFade";
import { staggerContainer, listItem } from "@/lib/motion";

export default function AdminOrgsPage() {
  const { user, loading: authLoading, logout } = useAuth();
  const fetchOrgs = useCallback(() => admin.listOrgs(), []);
  const { data: orgs, error: listError, loading, reload } = useResource(
    fetchOrgs,
    "Couldn't load organizations."
  );

  const [orgName, setOrgName] = useState("");
  const [adminEmail, setAdminEmail] = useState("");
  const [adminName, setAdminName] = useState("");
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<{ orgName: string; adminEmail: string; otp: string } | null>(null);

  async function handleCreate(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setCreating(true);
    try {
      const result = await admin.createOrg(orgName, adminEmail, adminName || undefined);
      setCreated({ orgName: result.organization.name, adminEmail: result.admin_email, otp: result.one_time_password });
      setOrgName("");
      setAdminEmail("");
      setAdminName("");
      reload();
    } catch (err) {
      setError(errorMessage(err, "Couldn't create the organization."));
    } finally {
      setCreating(false);
    }
  }

  if (authLoading || !user?.is_platform_admin) {
    // AuthProvider's global effect redirects non-admins away from here — this
    // just keeps the page/data from ever painting in the gap before that
    // redirect lands (or while the session is still being resolved).
    return null;
  }

  return (
    <div className="flex min-h-screen flex-col bg-paper">
      <header className="flex items-center justify-between px-6 py-5">
        <span className="font-display text-lg tracking-tight">AnvoQ · Admin</span>
        <div className="flex items-center gap-3">
          <span className="hidden text-sm text-text-muted sm:inline">{user?.email}</span>
          <ThemeToggle />
          <Button variant="ghost" onClick={logout}>
            Sign out
          </Button>
        </div>
      </header>

      <PageFade as="main" className="mx-auto w-full max-w-2xl flex-1 px-4 pb-20 pt-8">
        <PageHeader
          title="Organizations"
          subtitle="Platform-wide — create and review every organization on AnvoQ."
        />

        <AnimatePresence>
          {created && (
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
                      One-time password for {created.adminEmail}
                    </p>
                    <p className="mt-1 text-xs text-text-muted">
                      {created.orgName} is ready — share this with its Org Admin out-of-band. It
                      won&apos;t be shown again.
                    </p>
                    <p className="mt-3 select-all rounded-sm bg-paper-raised px-3 py-2 font-mono text-sm">
                      {created.otp}
                    </p>
                  </div>
                  <Button variant="ghost" onClick={() => setCreated(null)}>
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
          {listError && (
            <div className="py-4">
              <LoadError message={listError} onRetry={reload} />
            </div>
          )}
          {orgs?.length === 0 && !listError && (
            <p className="py-4 text-sm text-text-muted">No organizations yet — create the first one below.</p>
          )}
          {orgs?.map((org) => (
            <motion.div key={org.id} variants={listItem} className="flex items-center justify-between py-3">
              <div>
                <p className="font-display text-lg">{org.name}</p>
                <p className="text-xs text-text-muted">
                  {org.member_count} member{org.member_count === 1 ? "" : "s"}
                </p>
              </div>
              <span className="font-mono text-xs text-text-muted">
                since {new Date(org.created_at).toLocaleDateString()}
              </span>
            </motion.div>
          ))}
        </motion.div>

        <Card className="mt-8 p-6">
          <h2 className="font-display text-lg">New organization</h2>
          <p className="mt-1 text-sm text-text-muted">
            Creates the org and its initial Org Admin, provisioned with a one-time password.
          </p>
          <form onSubmit={handleCreate} className="mt-4 flex flex-col gap-3">
            <TextField
              label="Organization name"
              required
              value={orgName}
              onChange={(e) => setOrgName(e.target.value)}
              placeholder="Acme Corp"
            />
            <TextField
              label="Org Admin email"
              type="email"
              required
              value={adminEmail}
              onChange={(e) => setAdminEmail(e.target.value)}
            />
            <TextField
              label="Org Admin name"
              value={adminName}
              onChange={(e) => setAdminName(e.target.value)}
            />
            <Button type="submit" disabled={creating} className="mt-2 self-start">
              {creating ? "Creating…" : "Create organization"}
            </Button>
          </form>
          {error && <p className="mt-2 text-sm text-wine">{error}</p>}
        </Card>
      </PageFade>
    </div>
  );
}
