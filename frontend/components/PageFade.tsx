"use client";

import { motion } from "framer-motion";
import { EASE } from "@/lib/motion";

/** Entrance fade for page-level content. Pass `motionKey` (e.g. an id param)
 * to re-trigger the animation when navigating between sibling dynamic routes
 * that Next.js keeps the same component instance for. */
export function PageFade({
  children,
  className,
  motionKey,
  as = "div",
}: {
  children: React.ReactNode;
  className?: string;
  motionKey?: string;
  as?: "div" | "main";
}) {
  const MotionTag = as === "main" ? motion.main : motion.div;
  return (
    <MotionTag
      key={motionKey}
      className={className}
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.35, ease: EASE }}
    >
      {children}
    </MotionTag>
  );
}
