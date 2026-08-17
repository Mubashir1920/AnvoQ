"use client";

import { MotionConfig } from "framer-motion";

// Global animation defaults. reducedMotion="user" makes every animation in
// the app (including layoutId transitions) collapse to instant when the OS
// "reduce motion" preference is on, without each component checking for it.
export function MotionProvider({ children }: { children: React.ReactNode }) {
  return (
    <MotionConfig reducedMotion="user" transition={{ duration: 0.35, ease: [0.4, 0, 0.2, 1] }}>
      {children}
    </MotionConfig>
  );
}
