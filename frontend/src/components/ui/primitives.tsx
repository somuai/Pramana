import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

export const buttonVariants = cva(
  "inline-flex items-center justify-center gap-1.5 rounded-lg text-[13px] font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1D4ED8]/30 disabled:pointer-events-none disabled:opacity-40 cursor-pointer",
  {
    variants: {
      variant: {
        default: "bg-[#1D4ED8] text-white hover:bg-[#1E40AF]",
        ink: "bg-[#18181B] text-white hover:bg-[#27272A]",
        secondary:
          "border border-[#E6E4DF] bg-white text-[#18181B] hover:border-[#D6D3CC] hover:bg-[#FAF9F7]",
        ghost: "text-[#52525B] hover:bg-[#ECEAE4]/70 hover:text-[#18181B]",
        danger:
          "text-[#78716C] hover:bg-[#FEF2F2] hover:text-[#991B1B]",
      },
      size: {
        sm: "h-7 px-2.5 text-[12px]",
        md: "h-8 px-3 text-[13px]",
        icon: "h-8 w-8 p-0",
      },
    },
    defaultVariants: {
      variant: "secondary",
      size: "md",
    },
  },
);

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {}

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, ...props }, ref) => (
    <button
      ref={ref}
      className={cn(buttonVariants({ variant, size }), className)}
      {...props}
    />
  ),
);
Button.displayName = "Button";

export function PanelCard({
  className,
  children,
  ...props
}: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn(
        "rounded-xl border border-[#E6E4DF] bg-white",
        className,
      )}
      {...props}
    >
      {children}
    </div>
  );
}
