import * as React from "react";
import { motion, useReducedMotion } from "motion/react";
import { cn } from "@/lib/utils";

export interface EditorialTextRevealProps {
  text: string;
  as?: "h1" | "h2" | "p" | "span";
  className?: string;
  delay?: number;
}

/**
 * Motion Primitives `TextEffect`-style `blur-in` word reveal tuned for
 * Newsreader editorial headings on `#FFFFFF` paper.
 */
export function EditorialTextReveal({
  text,
  as = "h2",
  className,
  delay = 0,
}: EditorialTextRevealProps) {
  const prefersReducedMotion = useReducedMotion();
  const words = React.useMemo(() => text.split(/(\s+)/), [text]);
  const Component = motion[as] as typeof motion.h2;

  if (prefersReducedMotion) {
    const PlainTag = as;
    return <PlainTag className={className}>{text}</PlainTag>;
  }

  return (
    <Component
      initial="hidden"
      animate="visible"
      variants={{
        hidden: { opacity: 0 },
        visible: {
          opacity: 1,
          transition: {
            delayChildren: delay,
            staggerChildren: 0.028,
          },
        },
      }}
      className={cn("whitespace-pre-wrap", className)}
    >
      {words.map((segment, index) => {
        if (/^\s+$/.test(segment)) {
          return <React.Fragment key={`sp-${index}`}>{segment}</React.Fragment>;
        }
        return (
          <motion.span
            key={`wd-${index}-${segment}`}
            className="inline-block"
            variants={{
              hidden: { opacity: 0, y: 5, filter: "blur(4px)" },
              visible: {
                opacity: 1,
                y: 0,
                filter: "blur(0px)",
                transition: {
                  duration: 0.28,
                  ease: [0.22, 1, 0.36, 1],
                },
              },
            }}
          >
            {segment}
          </motion.span>
        );
      })}
    </Component>
  );
}
