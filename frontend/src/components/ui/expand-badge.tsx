import * as React from "react";
import { cn } from "@/lib/utils";

/**
 * VantaUI Free Component: ExpandBadge (adapted for Pramana Warm Paper & Deep Cobalt palette).
 * Source pattern: https://www.vantaui.com/explore/components/expand-badge
 */
const expandTransition =
  "transition-all duration-[420ms] ease-[cubic-bezier(0.65,0,0.076,1)] motion-reduce:transition-none";

export interface ExpandBadgeProps
  extends React.ComponentPropsWithoutRef<"button"> {
  /** Accent background of the expanding circular arrow pill (defaults to Pramana Deep Cobalt). */
  accentClassName?: string;
}

const ExpandBadge = React.forwardRef<HTMLButtonElement, ExpandBadgeProps>(
  (
    {
      children = "Ask sample question",
      accentClassName = "bg-[#1D4ED8]",
      className,
      type = "button",
      ...props
    },
    ref,
  ) => (
    <button
      ref={ref}
      type={type}
      data-slot="expand-badge"
      className={cn(
        "font-ui group relative inline-flex h-8 cursor-pointer items-center border-0 bg-transparent p-0 align-middle text-[13px] font-medium outline-none select-none",
        "origin-center rounded-full [--shaft:1] hover:[--shaft:0] focus-visible:[--shaft:0]",
        "transition-transform duration-200 ease-[cubic-bezier(0.22,1,0.36,1)]",
        "active:scale-[0.97] active:duration-100 active:ease-out",
        "motion-reduce:transition-none motion-reduce:active:scale-100",
        "[-webkit-tap-highlight-color:transparent] touch-manipulation",
        "focus-visible:ring-2 focus-visible:ring-[#1D4ED8] focus-visible:ring-offset-2 focus-visible:ring-offset-white",
        "disabled:pointer-events-none disabled:opacity-50",
        className,
      )}
      {...props}
    >
      <span
        data-slot="expand-badge-text"
        className={cn(
          "relative z-10 pl-3.5 pr-10 tracking-[-0.01em] leading-none whitespace-nowrap text-[#18181B]",
          expandTransition,
          "group-hover:text-white group-focus-visible:text-white",
        )}
      >
        {children}
      </span>
      <span
        aria-hidden="true"
        data-slot="expand-badge-circle"
        className={cn(
          "absolute inset-y-0 right-0 w-8 rounded-full",
          accentClassName,
          expandTransition,
          "group-hover:w-full group-focus-visible:w-full",
        )}
      >
        <span
          data-slot="expand-badge-icon"
          className={cn(
            "absolute inset-y-0 right-0 flex w-8 items-center justify-center overflow-visible text-white",
            expandTransition,
            "group-hover:-translate-x-1.5 group-focus-visible:-translate-x-1.5",
          )}
        >
          <svg
            viewBox="0 0 8 8"
            className="relative size-2.5 overflow-visible"
            fill="none"
            aria-hidden="true"
          >
            <path
              d="M5.5 4H-2.5"
              pathLength={1}
              stroke="currentColor"
              strokeWidth="1.15"
              strokeLinecap="round"
              className={expandTransition}
              style={
                {
                  strokeDasharray: 1,
                  strokeDashoffset: "var(--shaft)",
                } as React.CSSProperties
              }
            />
            <path
              d="M3 1.5 5.5 4 3 6.5"
              stroke="currentColor"
              strokeWidth="1.15"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
        </span>
      </span>
    </button>
  ),
);

ExpandBadge.displayName = "ExpandBadge";

export { ExpandBadge };
