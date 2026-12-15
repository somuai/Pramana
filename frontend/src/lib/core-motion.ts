import { useReducedMotion } from "motion/react";
import { useCallback, useState, useSyncExternalStore } from "react";

/**
 * Vanta Core motion tokens tuned to Pramana's Light Editorial discipline
 * (`DESIGN.md`: GPU-composited transform/opacity, spring bounce <= 0.1, reduced-motion safe).
 */

export const EASE_OUT = [0.16, 1, 0.3, 1] as const;

export const DURATION = {
  fast: 0.14,
  base: 0.22,
  slow: 0.34,
} as const;

/** Subtle blur reveal used by Vanta Core Collapsible panels. */
export const ROLL_BLUR = "blur(4px)";

/** Press and hover feedback on interactive surfaces. */
export const SPRING_PRESS = {
  type: "spring",
  stiffness: 500,
  damping: 36,
  mass: 0.6,
  bounce: 0.04,
} as const;

/** Text/content swaps inside controls. */
export const SPRING_SWAP = {
  type: "spring",
  stiffness: 420,
  damping: 34,
  mass: 0.6,
  bounce: 0.05,
} as const;

/** Indicators and underlines gliding between tabs/segments. */
export const SPRING_LAYOUT = {
  type: "spring",
  stiffness: 420,
  damping: 36,
  mass: 0.6,
  bounce: 0.06,
} as const;

/** Restrained rotation/reveal overshoot (strictly <= 0.1 bounce). */
export const SPRING_POP = {
  type: "spring",
  stiffness: 460,
  damping: 34,
  mass: 0.55,
  bounce: 0.08,
} as const;

const subscribeNoop = () => () => {};

/** Hydration-safe `useReducedMotion` hook. */
export function useReducedMotionSafe(): boolean {
  const hydrated = useSyncExternalStore(
    subscribeNoop,
    () => true,
    () => false,
  );
  const reduce = useReducedMotion();
  return hydrated && reduce === true;
}

/** Controlled/uncontrolled boolean open state hook matching Vanta Core Popup. */
export function useOpenState<Details>(
  open: boolean | undefined,
  defaultOpen: boolean | undefined,
  onOpenChange: ((open: boolean, details: Details) => void) | undefined,
) {
  const [uncontrolled, setUncontrolled] = useState(defaultOpen ?? false);
  const value = open ?? uncontrolled;
  const setValue = useCallback(
    (next: boolean, details: Details) => {
      if (open === undefined) setUncontrolled(next);
      onOpenChange?.(next, details);
    },
    [open, onOpenChange],
  );
  return [value, setValue] as const;
}
