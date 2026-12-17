"use client";

import { ChevronRight, Clock, ExternalLink, Timer } from "lucide-react";
import { StatusBadge, StatusIcon } from "@/components/automations/status";
import {
  STATUS_LABELS,
  STATUS_TILE,
  formatDuration,
  formatTime,
  runDuration,
  timeAgo,
  type AutomationRun,
  type AutomationStep,
} from "@/lib/automations";
import { cn } from "@/lib/utils";

/** Same width for a step's header, its blocks and the gaps where a run has no such step. */
const BLOCK_W = "w-32 lg:w-36";

/**
 * One row per run (newest first), one column per step. The run column stays
 * put while the steps scroll sideways, and the step names stay on top while
 * the runs scroll down: this element is the scroller for both axes.
 */
export function StageGrid({
  runs,
  columns,
  now,
  selectedId,
  onSelect,
  footer,
  className,
}: {
  runs: AutomationRun[];
  columns: string[];
  /** When the data was fetched (ms), to count running runs' time. */
  now: number;
  selectedId: number | null;
  onSelect: (step: AutomationStep, run: AutomationRun) => void;
  footer?: React.ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("min-h-0 overflow-auto overscroll-contain rounded-lg border border-border/60 bg-card shadow-[0_1px_2px_rgba(0,0,0,0.04)]", className)}>
      <table className="min-w-full border-separate border-spacing-0 text-left">
        <thead>
          <tr>
            <th scope="col" className="sticky top-0 left-0 z-30 border-r border-b bg-card px-3 py-2.5 text-[11px] font-medium uppercase tracking-wide text-muted-foreground max-lg:px-2">
              Run
            </th>
            {columns.map((column, index) => (
              <th key={column} scope="col" className={cn("sticky top-0 z-20 border-b bg-card px-1.5 py-2.5", index === 0 && "pl-3")}>
                <div className={cn(BLOCK_W, "truncate font-mono text-[12px] font-medium text-foreground")} title={column}>
                  {column}
                </div>
              </th>
            ))}
            <th aria-hidden className="sticky top-0 z-20 w-full border-b bg-card" />
          </tr>
        </thead>
        <tbody>
          {runs.map((run) => {
            const byName = new Map(run.steps.map((step) => [step.name, step]));
            return (
              <tr key={run.id}>
                <th scope="row" className="sticky left-0 z-10 border-r border-b border-b-border/50 bg-card px-3 py-2 text-left align-middle font-normal max-lg:px-2">
                  <RunCell run={run} now={now} />
                </th>
                {columns.map((column, index) => {
                  const step = byName.get(column);
                  return (
                    <td key={column} className={cn("border-b border-b-border/50 px-1.5 py-2 align-middle", index === 0 && "pl-3")}>
                      {step ? (
                        <StepBlock step={step} run={run} selected={step.id === selectedId} onSelect={() => onSelect(step, run)} />
                      ) : (
                        <div className={cn(BLOCK_W, "h-14 rounded-md border border-dashed border-border/70")} aria-hidden />
                      )}
                    </td>
                  );
                })}
                <td aria-hidden className="border-b border-b-border/50" />
              </tr>
            );
          })}
        </tbody>
      </table>
      {footer && <div className="sticky left-0 w-fit p-3">{footer}</div>}
    </div>
  );
}

function RunCell({ run, now }: { run: AutomationRun; now: number }) {
  const title = run.title || (run.url ? "Open run" : "");
  return (
    <div className="flex w-[7.75rem] items-center gap-3 lg:w-72">
      <div className="min-w-0 flex-1">
        <div className="flex min-w-0 items-center gap-1.5 text-[13px]">
          <StatusIcon status={run.status} label className="lg:hidden" />
          <span className="shrink-0 font-semibold tabular-nums">#{run.number}</span>
          {run.url ? (
            <a
              href={run.url}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex min-w-0 items-center gap-1 hover:underline underline-offset-4"
              title={`${title} (opens the run)`}
            >
              <span className="truncate">{title}</span>
              <ExternalLink className="size-3 shrink-0 text-muted-foreground" aria-hidden />
            </a>
          ) : (
            title && <span className="min-w-0 truncate" title={title}>{title}</span>
          )}
        </div>
        <div className="mt-1 flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[11px] text-muted-foreground">
          <span className="inline-flex items-center gap-1">
            <Clock className="size-3" aria-hidden />
            <time dateTime={run.started_at} title={`Started ${formatTime(run.started_at)}`}>
              {timeAgo(run.started_at)}
            </time>
          </span>
          <span className="inline-flex items-center gap-1 tabular-nums" title="Total duration">
            <Timer className="size-3" aria-hidden />
            <span className="sr-only">Took</span>
            {formatDuration(runDuration(run, now))}
          </span>
        </div>
      </div>
      <StatusBadge status={run.status} title={run.message || undefined} className="max-lg:hidden" />
    </div>
  );
}

function StepBlock({ step, run, selected, onSelect }: { step: AutomationStep; run: AutomationRun; selected: boolean; onSelect: () => void }) {
  const duration = step.duration_seconds === null ? null : formatDuration(step.duration_seconds);
  const expected = step.status === "running" && step.expected_minutes !== null ? ` / ~${step.expected_minutes}m` : "";
  return (
    <button
      type="button"
      onClick={onSelect}
      aria-label={`Run #${run.number}, ${step.name}: ${STATUS_LABELS[step.status]}${duration ? `, ${duration}` : ""}. Show details`}
      aria-haspopup="dialog"
      title={step.message ? `${step.name}: ${step.message}` : step.name}
      className={cn(
        BLOCK_W,
        "group relative flex h-14 cursor-pointer flex-col justify-center gap-0.5 overflow-hidden rounded-md border px-2.5 text-left transition-[translate,box-shadow,border-color] hover:-translate-y-px hover:shadow-md hover:border-current/60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring motion-reduce:hover:translate-y-0",
        STATUS_TILE[step.status],
        selected && "ring-2 ring-ring ring-offset-2 ring-offset-card",
      )}
    >
      <span className="flex items-center gap-1.5 text-[12px] font-semibold">
        <StatusIcon status={step.status} />
        {STATUS_LABELS[step.status]}
      </span>
      <span className="pl-[22px] text-[12px] tabular-nums opacity-80">{duration ? `${duration}${expected}` : "—"}</span>
      <ChevronRight className="absolute top-1/2 right-1.5 size-3.5 -translate-y-1/2 opacity-0 transition-opacity group-hover:opacity-70 group-focus-visible:opacity-70" aria-hidden />
      {step.status === "running" && <span aria-hidden className="absolute inset-x-0 bottom-0 h-0.5 bg-sky-500 motion-safe:animate-pulse" />}
    </button>
  );
}
