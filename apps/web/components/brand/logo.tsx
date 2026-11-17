// The RouteWise mark, drawn once (design/logo/routewise-mark.svg). Inline so it needs no request.
import { cn } from "@/lib/utils";

const PATH = "M9 23C7.8 17.1 10.1 14.8 16 16C21.9 17.2 24.2 14.9 23 9";

export function LogoMark({ size = 32, className }: { size?: number; className?: string }) {
  return (
    <svg
      viewBox="0 0 32 32"
      width={size}
      height={size}
      className={className}
      role="img"
      aria-label="RouteWise"
    >
      <rect width="32" height="32" rx="8" fill="var(--brand)" />
      <path
        d={PATH}
        fill="none"
        stroke="#fff"
        strokeWidth="2.25"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <circle cx="9" cy="23" r="2.5" fill="#fff" />
      <circle cx="16" cy="16" r="2.25" fill="#fff" />
      <circle cx="23" cy="9" r="3.5" fill="#fff" />
    </svg>
  );
}

/** Mark + wordmark. The wordmark is live text (Inter 700), per design/README.md. */
export function Logo({ size = 32, className }: { size?: number; className?: string }) {
  return (
    <span className={cn("inline-flex items-center gap-2.5", className)}>
      <LogoMark size={size} />
      <span className="text-[1.3em] font-bold tracking-[-0.03em] text-foreground">RouteWise</span>
    </span>
  );
}
