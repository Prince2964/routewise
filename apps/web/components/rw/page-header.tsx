import { cn } from "@/lib/utils";

export function PageHeader({
  title,
  subtitle,
  actions,
  className,
}: {
  title: string;
  subtitle?: React.ReactNode;
  actions?: React.ReactNode;
  className?: string;
}) {
  return (
    <header
      className={cn(
        "flex min-h-11 flex-wrap items-start justify-between gap-4 pr-[var(--cluster-space,0px)]",
        className,
      )}
    >
      <div className="min-w-0">
        <h1 className="text-[26px] leading-8 font-extrabold tracking-[-0.02em]">{title}</h1>
        {subtitle ? <p className="mt-1 text-sm text-muted-foreground">{subtitle}</p> : null}
      </div>
      {actions ? <div className="flex items-center gap-2">{actions}</div> : null}
    </header>
  );
}
