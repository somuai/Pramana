import { Collapsible as CollapsiblePrimitive } from "@base-ui/react/collapsible";
import { ChevronDown } from "lucide-react";
import {
  motion,
  stagger,
  type HTMLMotionProps,
  type Variants,
} from "motion/react";
import {
  createContext,
  useContext,
  useState,
  type ReactNode,
} from "react";
import {
  DURATION,
  EASE_OUT,
  ROLL_BLUR,
  SPRING_LAYOUT,
  SPRING_POP,
  SPRING_PRESS,
  SPRING_SWAP,
  useOpenState,
  useReducedMotionSafe,
} from "@/lib/core-motion";
import { cn } from "@/lib/utils";

/**
 * VantaUI Free Component: Core Collapsible (adapted for Pramana Light Editorial UI).
 * Uses `@base-ui/react/collapsible` + `motion/react` spring height and staggered row reveal.
 */
const ITEM_STAGGER = 0.035;

const CollapsibleOpenContext = createContext(false);

export function useCollapsible() {
  return { open: useContext(CollapsibleOpenContext) };
}

export type CollapsibleProps = Omit<
  CollapsiblePrimitive.Root.Props,
  "className" | "render"
> & {
  className?: string;
};

export function Collapsible({
  open: openProp,
  defaultOpen,
  onOpenChange,
  className,
  ...props
}: CollapsibleProps) {
  const [open, setOpen] = useOpenState(openProp, defaultOpen, onOpenChange);

  return (
    <CollapsibleOpenContext.Provider value={open}>
      <CollapsiblePrimitive.Root
        data-slot="collapsible"
        open={open}
        onOpenChange={setOpen}
        className={cn("w-full", className)}
        {...props}
      />
    </CollapsibleOpenContext.Provider>
  );
}

export type CollapsibleTriggerProps = Omit<
  CollapsiblePrimitive.Trigger.Props,
  "className" | "render"
> & {
  pressScale?: number;
  className?: string;
};

export function CollapsibleTrigger({
  pressScale = 0.99,
  className,
  children,
  ...props
}: CollapsibleTriggerProps) {
  const reduce = useReducedMotionSafe();

  return (
    <CollapsiblePrimitive.Trigger
      data-slot="collapsible-trigger"
      render={
        <motion.button
          type="button"
          initial={false}
          whileTap={reduce ? undefined : { scale: pressScale }}
          transition={SPRING_PRESS}
        />
      }
      className={cn(
        "group/collapsible inline-flex cursor-pointer items-center gap-2 rounded-lg py-1 pr-2 text-left text-[12.5px] font-medium text-[#52525B] outline-none select-none transition-colors duration-200 hover:text-[#18181B] focus-visible:ring-2 focus-visible:ring-[#1D4ED8]/40 data-disabled:cursor-not-allowed data-disabled:opacity-50 data-panel-open:text-[#18181B]",
        className,
      )}
      {...props}
    >
      {children}
    </CollapsiblePrimitive.Trigger>
  );
}

export type CollapsibleIndicatorProps = Omit<
  HTMLMotionProps<"span">,
  "children" | "animate" | "initial"
> & {
  children?: ReactNode;
  className?: string;
};

export function CollapsibleIndicator({
  children,
  className,
  ...props
}: CollapsibleIndicatorProps) {
  const { open } = useCollapsible();
  const reduce = useReducedMotionSafe();

  return (
    <motion.span
      aria-hidden="true"
      data-slot="collapsible-indicator"
      initial={false}
      animate={{ rotate: open ? 180 : 0 }}
      transition={reduce ? { duration: 0 } : SPRING_POP}
      className={cn(
        "inline-flex shrink-0 items-center justify-center text-[#78716C]",
        className,
      )}
      {...props}
    >
      {children ?? <ChevronDown className="h-3.5 w-3.5" />}
    </motion.span>
  );
}

export type CollapsiblePanelProps = Omit<
  CollapsiblePrimitive.Panel.Props,
  "className" | "render" | "keepMounted" | "hiddenUntilFound"
> & {
  className?: string;
  contentClassName?: string;
};

export function CollapsiblePanel({
  className,
  contentClassName,
  children,
  ...props
}: CollapsiblePanelProps) {
  const { open } = useCollapsible();
  const reduce = useReducedMotionSafe();
  const [collapsed, setCollapsed] = useState(!open);
  if (open && collapsed) setCollapsed(false);

  const contentVariants: Variants = {
    open: {
      opacity: 1,
      y: 0,
      filter: "blur(0px)",
      transition: reduce
        ? { duration: DURATION.base, ease: EASE_OUT }
        : {
            ...SPRING_SWAP,
            delayChildren: stagger(ITEM_STAGGER, { startDelay: 0.025 }),
          },
    },
    closed: {
      opacity: 0,
      y: reduce ? 0 : -4,
      filter: reduce ? "blur(0px)" : ROLL_BLUR,
      transition: { duration: DURATION.fast, ease: EASE_OUT },
    },
  };

  return (
    <CollapsiblePrimitive.Panel
      keepMounted
      data-slot="collapsible-panel"
      render={(panelProps: object) => (
        <motion.div
          {...panelProps}
          hidden={!open && collapsed}
          inert={!open}
          initial={false}
          animate={{ height: open ? "auto" : 0 }}
          transition={
            reduce
              ? { duration: 0 }
              : open
                ? SPRING_LAYOUT
                : { duration: DURATION.base, ease: EASE_OUT }
          }
          onAnimationComplete={() => {
            if (!open) setCollapsed(true);
          }}
          className={cn("overflow-hidden", className)}
        />
      )}
      {...props}
    >
      <motion.div
        data-slot="collapsible-content"
        initial={false}
        animate={open ? "open" : "closed"}
        variants={contentVariants}
        className={cn("flow-root", contentClassName)}
      >
        {children}
      </motion.div>
    </CollapsiblePrimitive.Panel>
  );
}

export type CollapsibleItemProps = Omit<
  HTMLMotionProps<"div">,
  "variants" | "initial" | "animate" | "exit"
> & {
  className?: string;
};

export function CollapsibleItem({
  className,
  ...props
}: CollapsibleItemProps) {
  const reduce = useReducedMotionSafe();

  return (
    <motion.div
      data-slot="collapsible-item"
      variants={{
        open: {
          opacity: 1,
          y: 0,
          transition: reduce
            ? { duration: DURATION.base, ease: EASE_OUT }
            : SPRING_LAYOUT,
        },
        closed: {
          opacity: 0,
          y: reduce ? 0 : -6,
          transition: { duration: DURATION.fast, ease: EASE_OUT },
        },
      }}
      className={className}
      {...props}
    />
  );
}
