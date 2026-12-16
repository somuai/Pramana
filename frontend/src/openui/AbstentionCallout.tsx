import { motion } from "motion/react";
import { AlertTriangle } from "lucide-react";
import type { ComponentRenderProps } from "@openuidev/react-lang";
import { formatDocTitle } from "../lib/formatDocTitle";

export interface AbstentionCalloutProps {
  title: string;
  reason: string;
  closestDocs: string[];
}

const BLOCK_TRANSITION = {
  duration: 0.22,
  ease: [0.22, 1, 0.36, 1] as const,
};

export function AbstentionCalloutComponent({
  props,
}: ComponentRenderProps<AbstentionCalloutProps>) {
  const closest = Array.isArray(props.closestDocs) ? props.closestDocs : [];

  return (
    <motion.div
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      transition={BLOCK_TRANSITION}
      className="rounded-xl border border-[#FDE68A] bg-[#FFFBEB] p-5 text-[#92400E]"
    >
      <div className="flex items-start gap-3">
        <div className="mt-0.5 shrink-0 text-[#92400E]">
          <AlertTriangle className="h-4 w-4" />
        </div>
        <div className="min-w-0 flex-1 space-y-2">
          <h4 className="text-[14.5px] font-medium text-[#92400E]">
            {props.title || "Insufficient verified evidence"}
          </h4>
          <p className="text-[14px] leading-[1.65] text-[#92400E]/90">
            {props.reason}
          </p>
          {closest.length > 0 && (
            <div className="pt-2">
              <div className="mb-1.5 text-[11.5px] font-medium text-[#92400E]/75">
                Closest inspected documents (below threshold)
              </div>
              <div className="flex flex-wrap gap-1.5">
                {closest.map((doc, idx) => (
                  <span
                    key={`close-${idx}-${doc}`}
                    title={doc}
                    className="rounded-md border border-[#FDE68A] bg-white/75 px-2 py-0.5 text-[12px] text-[#92400E]"
                  >
                    {formatDocTitle(doc)}
                  </span>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
    </motion.div>
  );
}
