/** Status visuals shared by the `/automations` pages: never colour alone, always an icon too. */

import { CircleCheck, CircleHelp, CircleMinus, CircleX, LoaderCircle, type LucideIcon } from "lucide-react";
import {
  STATUSES,
  STATUS_BADGE,
  STATUS_HINTS,
  STATUS_ICON_COLOR,
  STATUS_LABELS,
  type AutomationStatus,
} from "@/lib/automations";
import { cn } from "@/lib/utils";

const ICONS: Record<AutomationStatus, LucideIcon> = {
  passed: CircleCheck,
  failed: CircleX,
  running: LoaderCircle,
  skipped: CircleMinus,
  lost: CircleHelp,
};

/** Decorative by default: pair it with the label, or pass `label` to announce it. */
export function StatusIcon({ status, className, label }: { status: AutomationStatus; className?: string; label?: boolean }) {
  const Icon = ICONS[status];
  return (
    <Icon
      className={cn("size-4 shrink-0", STATUS_ICON_COLOR[status], status === "running" && "motion-safe:animate-spin", className)}
      aria-hidden={!label}
      aria-label={label ? STATUS_LABELS[status] : undefined}
      role={label ? "img" : undefined}
    />
  );
}

export function StatusBadge({ status, className, title }: { status: AutomationStatus; className?: string; title?: string }) {
  return (
    <span
      className={cn("inline-flex h-5 shrink-0 items-center gap-1 rounded-full px-2 text-[11px] font-medium whitespace-nowrap", STATUS_BADGE[status], className)}
      title={title ?? STATUS_HINTS[status]}
    >
      <StatusIcon status={status} className="size-3 text-current" />
      {STATUS_LABELS[status]}
    </span>
  );
}

export function StatusLegend({ className }: { className?: string }) {
  return (
    <ul aria-label="Status legend" className={cn("flex flex-wrap items-center gap-x-4 gap-y-1.5 text-[12px] text-muted-foreground", className)}>
      {STATUSES.map((status) => (
        <li key={status} className="flex items-center gap-1.5" title={STATUS_HINTS[status]}>
          <StatusIcon status={status} className="size-3.5" />
          {STATUS_LABELS[status]}
        </li>
      ))}
    </ul>
  );
}
