import { Tabs as TabsPrimitive } from "@base-ui/react/tabs";
import { motion } from "motion/react";
import { createContext, useContext, useId, useMemo } from "react";
import { SPRING_LAYOUT, useReducedMotionSafe } from "@/lib/core-motion";
import { cn } from "@/lib/utils";

/**
 * VantaUI Free Component: Core Tabs (adapted for Pramana Warm Paper & Deep Cobalt palette).
 * Uses `@base-ui/react/tabs` + `motion/react` `layoutId` gliding indicators (`bounce <= 0.06`).
 */
export type VantaTabsVariant = "underline" | "segmented";

interface VantaTabsContextValue {
  variant: VantaTabsVariant;
  indicatorId: string;
  activeValue: string | number | null | undefined;
}

const VantaTabsContext = createContext<VantaTabsContextValue>({
  variant: "segmented",
  indicatorId: "vanta-tab-indicator",
  activeValue: undefined,
});

export type VantaTabsProps = Omit<TabsPrimitive.Root.Props, "className"> & {
  variant?: VantaTabsVariant;
  className?: string;
};

export function VantaTabs({
  variant = "segmented",
  value,
  defaultValue,
  className,
  ...props
}: VantaTabsProps) {
  const indicatorId = useId();
  const activeValue = value ?? defaultValue;
  const ctx = useMemo(
    () => ({ variant, indicatorId, activeValue }),
    [variant, indicatorId, activeValue],
  );

  return (
    <VantaTabsContext.Provider value={ctx}>
      <TabsPrimitive.Root
        data-slot="tabs"
        data-variant={variant}
        value={value}
        defaultValue={defaultValue}
        className={cn("flex flex-col", className)}
        {...props}
      />
    </VantaTabsContext.Provider>
  );
}

export type VantaTabsListProps = Omit<TabsPrimitive.List.Props, "className"> & {
  className?: string;
};

export function VantaTabsList({
  className,
  children,
  ...props
}: VantaTabsListProps) {
  const { variant } = useContext(VantaTabsContext);

  return (
    <TabsPrimitive.List
      data-slot="tabs-list"
      className={cn(
        "relative inline-flex items-center",
        variant === "underline"
          ? "w-full border-b border-[rgba(24,24,27,0.08)]"
          : "rounded-lg bg-[#F7F6F3] p-0.5 border border-[#E6E4DF]",
        className,
      )}
      {...props}
    >
      {children}
    </TabsPrimitive.List>
  );
}

export type VantaTabsTabProps = Omit<TabsPrimitive.Tab.Props, "className"> & {
  /** Optional tone override for segmented active thumb (e.g. Deep Cobalt tint). */
  activeTone?: "paper" | "cobalt";
  className?: string;
};

export function VantaTabsTab({
  value,
  activeTone = "paper",
  className,
  children,
  ...props
}: VantaTabsTabProps) {
  const { variant, indicatorId, activeValue } = useContext(VantaTabsContext);
  const reduce = useReducedMotionSafe();
  const isSelected = activeValue === value;

  return (
    <TabsPrimitive.Tab
      data-slot="tabs-tab"
      value={value}
      className={cn(
        "relative z-10 inline-flex items-center justify-center gap-1.5 cursor-pointer select-none outline-none transition-colors",
        variant === "underline"
          ? cn(
              "py-2.5 text-[12.5px]",
              isSelected
                ? "font-ui-510 text-[#18181B]"
                : "text-[#78716C] hover:text-[#52525B]",
            )
          : cn(
              "rounded-md px-2.5 py-1 text-[12px] font-medium",
              isSelected
                ? activeTone === "cobalt"
                  ? "text-[#1D4ED8]"
                  : "text-[#18181B]"
                : "text-[#78716C] hover:text-[#18181B]",
            ),
        className,
      )}
      {...props}
    >
      <span className="relative z-10 inline-flex items-center gap-1.5">
        {children}
      </span>

      {isSelected && (
        <motion.span
          layoutId={indicatorId}
          aria-hidden="true"
          transition={reduce ? { duration: 0 } : SPRING_LAYOUT}
          className={cn(
            "pointer-events-none",
            variant === "underline"
              ? "absolute right-2 -bottom-px left-2 h-[2px] rounded-full bg-[#1D4ED8]"
              : activeTone === "cobalt"
                ? "absolute inset-0 -z-0 rounded-md bg-[#EFF6FF] border border-[#1D4ED8]/25"
                : "absolute inset-0 -z-0 rounded-md bg-white border border-[#E6E4DF]",
          )}
        />
      )}
    </TabsPrimitive.Tab>
  );
}

export type VantaTabsPanelProps = Omit<TabsPrimitive.Panel.Props, "className"> & {
  className?: string;
};

export function VantaTabsPanel({
  className,
  ...props
}: VantaTabsPanelProps) {
  return (
    <TabsPrimitive.Panel
      data-slot="tabs-panel"
      className={cn("focus:outline-none", className)}
      {...props}
    />
  );
}
