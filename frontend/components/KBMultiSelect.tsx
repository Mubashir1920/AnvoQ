import { motion } from "framer-motion";
import type { KnowledgeBase } from "@/lib/api";
import { staggerContainer, listItem } from "@/lib/motion";

export function KBMultiSelect({
  options,
  selected,
  onChange,
}: {
  options: KnowledgeBase[];
  selected: Set<string>;
  onChange: (next: Set<string>) => void;
}) {
  function toggle(id: string) {
    const next = new Set(selected);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    onChange(next);
  }

  return (
    <motion.div className="grid grid-cols-2 gap-2" initial="hidden" animate="visible" variants={staggerContainer}>
      {options.map((kb) => {
        const checked = selected.has(kb.id);
        return (
          <motion.button
            key={kb.id}
            type="button"
            aria-pressed={checked}
            onClick={() => toggle(kb.id)}
            variants={listItem}
            whileTap={{ scale: 0.97 }}
            className={`w-full rounded-sm p-3 text-left transition-colors ${
              checked
                ? "border-2 border-wine bg-wine/10"
                : "border border-line/70 hover:bg-paper-dim"
            }`}
          >
            <span className="block text-sm font-medium">{kb.name}</span>
            {kb.description && (
              <span className="block text-xs text-text-muted">{kb.description}</span>
            )}
          </motion.button>
        );
      })}
    </motion.div>
  );
}
