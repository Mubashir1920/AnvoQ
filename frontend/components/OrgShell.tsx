"use client";

import Link from "next/link";
import { usePathname, useParams } from "next/navigation";
import { useCallback } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { orgs } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useResource } from "@/lib/useResource";
import { Button } from "@/components/ui/Button";
import { ThemeToggle } from "@/components/ui/ThemeToggle";

const NAV = [
  { href: "", label: "Knowledge bases" },
  { href: "/members", label: "Members" },
  { href: "/chat", label: "Chat" },
];

export function OrgShell({ children }: { children: React.ReactNode }) {
  const { orgId } = useParams<{ orgId: string }>();
  const pathname = usePathname();
  const { user, logout } = useAuth();

  const fetchOrgs = useCallback(() => orgs.list(), []);
  const { data: list, error, reload } = useResource(fetchOrgs, "Couldn't load organization.");
  const org = list?.find((o) => o.id === orgId) ?? null;

  const base = `/orgs/${orgId}`;

  return (
    <div className="flex min-h-screen flex-col bg-paper md:flex-row">
      <aside className="flex shrink-0 flex-col border-b border-line px-4 py-5 md:w-60 md:border-b-0 md:border-r md:px-5 md:py-6">
        <div className="flex items-center justify-between">
          <Link href={base} className="font-display text-lg tracking-tight">
            AnvoQ
          </Link>
          <ThemeToggle />
        </div>

        {error ? (
          <button
            onClick={reload}
            className="mt-6 text-left text-sm text-wine underline underline-offset-2"
          >
            Couldn&apos;t load — retry
          </button>
        ) : (
          <AnimatePresence mode="wait" initial={false}>
            <motion.p
              key={org?.name ?? "loading"}
              initial={{ opacity: 0, y: 3 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0 }}
              transition={{ duration: 0.3 }}
              className="mt-6 truncate font-display text-lg"
              title={org?.name}
            >
              {org?.name ?? "…"}
            </motion.p>
          </AnimatePresence>
        )}
        <nav className="mt-6 flex flex-row gap-1 overflow-x-auto md:flex-col md:overflow-visible">
          {NAV.map((item) => {
            const href = `${base}${item.href}`;
            const active =
              item.href === "" ? pathname === base : pathname.startsWith(href);
            return (
              <Link
                key={item.href}
                href={href}
                className={`relative whitespace-nowrap rounded-sm px-3 py-2 text-sm transition-colors ${
                  active ? "text-wine font-medium" : "text-text-muted hover:text-text hover:bg-paper-dim"
                }`}
              >
                {active && (
                  <motion.span
                    layoutId="org-nav-active"
                    className="absolute inset-0 -z-10 rounded-sm bg-paper-dim"
                    transition={{ type: "spring", stiffness: 300, damping: 32 }}
                  />
                )}
                {item.label}
              </Link>
            );
          })}
        </nav>

        <div className="mt-auto hidden flex-col gap-2 pt-6 md:flex">
          <span className="truncate text-xs text-text-muted">{user?.email}</span>
          <Button variant="ghost" onClick={logout} className="justify-start px-0">
            Sign out
          </Button>
        </div>
      </aside>

      <main className="min-w-0 flex-1">{children}</main>
    </div>
  );
}
