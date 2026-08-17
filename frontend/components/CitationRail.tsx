"use client";

import { useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import type { Citation } from "@/lib/api";
import { staggerContainer, listItem, EASE } from "@/lib/motion";

export function CitationRail({ citations }: { citations: Citation[] }) {
  const [active, setActive] = useState<number | null>(null);

  if (citations.length === 0) return null;

  const activeCitation = citations.find((c) => c.n === active) ?? null;

  return (
    <div className="mt-3 border-t border-line pt-3">
      <h3 className="mb-2 font-mono text-xs uppercase tracking-wide text-text-muted">Sources</h3>
      <motion.div className="flex flex-wrap gap-1.5" initial="hidden" animate="visible" variants={staggerContainer}>
        {citations.map((c) => {
          const isActive = c.n === active;
          return (
            <motion.button
              key={c.n}
              type="button"
              id={`citation-${c.n}`}
              onClick={() => setActive(isActive ? null : c.n)}
              aria-pressed={isActive}
              variants={listItem}
              whileTap={{ scale: 0.96 }}
              className={`citation-entry inline-flex items-center gap-1.5 rounded-sm border px-2 py-1 text-xs transition-colors ${
                isActive ? "border-wine bg-wine/10" : "border-line text-text-muted hover:bg-paper-dim"
              }`}
            >
              <span className="font-mono text-wine">[{c.n}]</span>
              <span className="max-w-40 truncate font-medium text-text">{c.kb_name}</span>
            </motion.button>
          );
        })}
      </motion.div>

      <AnimatePresence mode="wait" initial={false}>
        {activeCitation && (
          <motion.div
            key={activeCitation.n}
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: "auto" }}
            exit={{ opacity: 0, height: 0 }}
            transition={{ duration: 0.32, ease: EASE }}
            className="overflow-hidden"
          >
            <div className="mt-2 rounded-sm border border-line bg-paper-raised p-3">
              <p className="text-xs font-medium text-text">{activeCitation.document_title}</p>
              <p className="mt-1 text-xs leading-relaxed text-text-muted">{activeCitation.excerpt}</p>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
