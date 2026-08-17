// Shared Framer Motion variants — ~300-350ms with a few px of movement, to
// match the archive/ledger feel rather than a snappy "app" feel. Respecting
// prefers-reduced-motion is handled globally by <MotionConfig
// reducedMotion="user"> in components/MotionProvider.tsx, so these variants
// don't need to check it themselves.

export const EASE = [0.4, 0, 0.2, 1] as const;

export const fadeUp = {
  hidden: { opacity: 0, y: 8 },
  visible: { opacity: 1, y: 0, transition: { duration: 0.35, ease: EASE } },
};

export const fadeIn = {
  hidden: { opacity: 0 },
  visible: { opacity: 1, transition: { duration: 0.3, ease: EASE } },
};

export const staggerContainer = {
  hidden: {},
  visible: { transition: { staggerChildren: 0.07, delayChildren: 0.03 } },
};

export const listItem = {
  hidden: { opacity: 0, y: 6 },
  visible: { opacity: 1, y: 0, transition: { duration: 0.35, ease: EASE } },
  exit: { opacity: 0, transition: { duration: 0.22, ease: EASE } },
};
