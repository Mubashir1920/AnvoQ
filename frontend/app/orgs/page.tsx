"use client";

import { useCallback, useEffect } from "react";
import { useRouter } from "next/navigation";
import { orgs } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useResource } from "@/lib/useResource";
import { Button } from "@/components/ui/Button";
import { LoadError } from "@/components/ui/LoadError";

/** Pure pass-through: every non-platform-admin account belongs to exactly one
 * organization (invite/provisioning both reject a second membership for the
 * same email — see backend/app/routers/orgs.py::invite_member), so there's
 * nothing to choose between. This route exists only so `/`, `/login`, and
 * `/reset-password` have somewhere role-agnostic to send people; it forwards
 * straight to that org and is never meant to render. */
export default function OrgsPage() {
  const router = useRouter();
  const { logout } = useAuth();
  const fetchOrgs = useCallback(() => orgs.list(), []);
  const { data: list, error, loading, reload } = useResource(
    fetchOrgs,
    "Couldn't load your organization."
  );

  useEffect(() => {
    if (list && list.length > 0) {
      router.replace(`/orgs/${list[0].id}`);
    }
  }, [list, router]);

  if (loading || (list && list.length > 0)) return null;

  if (error) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-paper px-4">
        <LoadError message={error} onRetry={reload} />
      </div>
    );
  }

  return (
    <div className="flex min-h-screen flex-col items-center justify-center gap-4 bg-paper px-4 text-center">
      <p className="text-text-muted">
        You&apos;re not part of any organization yet — ask your organization admin to add you.
      </p>
      <Button variant="ghost" onClick={logout}>
        Sign out
      </Button>
    </div>
  );
}
