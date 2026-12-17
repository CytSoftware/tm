"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import { useParams } from "next/navigation";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ArrowLeft, ExternalLink, RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Sheet, SheetBody, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { apiFetch } from "@/lib/api";
import { automationRunsKey, automationStepKey } from "@/lib/query-keys";
import {
  STATUS_BADGE,
  STATUS_BLOCK,
  STATUS_LABELS,
  errorText,
  formatDuration,
  formatTime,
  stageColumns,
  type AutomationRun,
  type AutomationStatus,
  type AutomationStep,
  type AutomationStepDetail,
  type RunPage,
} from "@/lib/automations";

const PAGE = 25;
const POLL_MS = 15_000;

export default function AutomationPage() {
  const { name } = useParams<{ name: string }>();
  const [limit, setLimit] = useState(PAGE);
  const [selected, setSelected] = useState<{ step: AutomationStep; run: AutomationRun } | null>(null);

  const runs = useQuery({
    queryKey: automationRunsKey(name, limit),
    queryFn: () => apiFetch<RunPage>(`/api/automations/${encodeURIComponent(name)}/runs/`, { query: { limit } }),
    placeholderData: keepPreviousData,
    refetchInterval: (q) => (q.state.data?.any_running ? POLL_MS : false),
  });
  const results = useMemo(() => runs.data?.results ?? [], [runs.data]);
  const columns = useMemo(() => stageColumns(results), [results]);

  return (
    <div className="flex h-full min-h-0 flex-col">
      <header className="shrink-0 min-h-12 flex flex-wrap items-center gap-x-3 gap-y-1 px-4 max-lg:px-3 py-1.5 border-b border-border/80 bg-background">
        <Button className="h-7 text-[12px] tap-target" size="sm" variant="ghost" render={<Link href="/automations" />}>
          <ArrowLeft className="size-3.5" />Automations
        </Button>
        <h1 className="min-w-0 truncate font-mono text-[13px] font-semibold tracking-tight">{name}</h1>
        <span className="text-[11px] tabular-nums text-muted-foreground">{runs.data?.count ?? "—"} runs</span>
        <Button className="ml-auto h-7 text-[12px] tap-target" size="sm" variant="ghost" disabled={runs.isFetching} onClick={() => void runs.refetch()}>
          <RefreshCw className="size-3.5" />Refresh
        </Button>
      </header>
      <main className="min-h-0 min-w-0 flex-1 overflow-auto">
        <div className="space-y-3 p-4 max-lg:p-3">
          {runs.isError && (
            <p role="alert" className="text-sm text-destructive">
              {(runs.error as { status?: number }).status === 404 ? "No automation by this name has sent an event yet." : `Couldn’t load runs: ${errorText(runs.error)}. Use Refresh to retry.`}
            </p>
          )}
          {runs.isPending ? (
            <p role="status" className="py-12 text-center text-muted-foreground">Loading runs…</p>
          ) : results.length === 0 && !runs.isError ? (
            <p className="py-12 text-center text-muted-foreground">No runs yet.</p>
          ) : results.length > 0 && (
            <StageGrid runs={results} columns={columns} onSelect={(step, run) => setSelected({ step, run })} />
          )}
          {runs.data && runs.data.count > results.length && (
            <Button size="sm" variant="outline" disabled={runs.isFetching} onClick={() => setLimit((n) => n + PAGE)}>
              Show older runs
            </Button>
          )}
        </div>
      </main>
      <StepSheet selection={selected} onClose={() => setSelected(null)} />
    </div>
  );
}

function StageGrid({ runs, columns, onSelect }: { runs: AutomationRun[]; columns: string[]; onSelect: (step: AutomationStep, run: AutomationRun) => void }) {
  return (
    <div className="w-fit min-w-full rounded-lg border bg-card">
      <table className="border-separate border-spacing-1 text-xs">
        <thead>
          <tr>
            <th className="sticky left-0 z-10 bg-card px-2 py-1.5 text-left font-medium text-muted-foreground">Run</th>
            {columns.map((column) => (
              <th key={column} className="min-w-28 px-2 py-1.5 text-left font-mono font-medium text-muted-foreground">{column}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {runs.map((run) => {
            const byName = new Map(run.steps.map((step) => [step.name, step]));
            return (
              <tr key={run.id}>
                <th scope="row" className="sticky left-0 z-10 w-56 max-w-56 bg-card px-2 py-1 text-left align-middle font-normal">
                  <div className="flex items-center gap-1.5">
                    <span className={`size-2 shrink-0 rounded-full ${dot(run.status)}`} title={STATUS_LABELS[run.status]} />
                    <span className="font-semibold tabular-nums">#{run.number}</span>
                    {run.title && <span className="min-w-0 truncate">{run.title}</span>}
                    {run.url && (
                      <a href={run.url} target="_blank" rel="noopener noreferrer" className="shrink-0 text-muted-foreground hover:text-foreground" title="Open the run" aria-label={`Open run #${run.number}`}>
                        <ExternalLink className="size-3" />
                      </a>
                    )}
                  </div>
                  <div className="mt-0.5 text-[11px] text-muted-foreground" title={run.message || undefined}>{formatTime(run.started_at)}</div>
                </th>
                {columns.map((column) => {
                  const step = byName.get(column);
                  return (
                    <td key={column} className="p-0">
                      {step ? (
                        <button
                          type="button"
                          onClick={() => onSelect(step, run)}
                          aria-label={`Run #${run.number}, ${step.name}: ${STATUS_LABELS[step.status]}${step.duration_seconds === null ? "" : `, ${formatDuration(step.duration_seconds)}`}`}
                          title={`${step.name}: ${STATUS_LABELS[step.status]}${step.message ? ` — ${step.message}` : ""}`}
                          className={`flex h-10 w-full min-w-28 items-center justify-center rounded-md px-2 font-medium tabular-nums transition-opacity hover:opacity-85 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-ring ${STATUS_BLOCK[step.status]}`}
                        >
                          {step.duration_seconds === null ? STATUS_LABELS[step.status] : formatDuration(step.duration_seconds)}
                        </button>
                      ) : (
                        <div className="h-10 min-w-28 rounded-md border border-dashed" aria-hidden />
                      )}
                    </td>
                  );
                })}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function dot(status: AutomationStatus) {
  return { running: "bg-sky-500 animate-pulse", passed: "bg-emerald-600", failed: "bg-red-600", skipped: "bg-muted-foreground", lost: "bg-amber-500" }[status];
}

function StepSheet({ selection, onClose }: { selection: { step: AutomationStep; run: AutomationRun } | null; onClose: () => void }) {
  const stepId = selection?.step.id ?? null;
  const detail = useQuery({
    queryKey: automationStepKey(stepId ?? 0),
    queryFn: () => apiFetch<AutomationStepDetail>(`/api/automations/steps/${stepId}/`),
    enabled: stepId !== null,
    refetchInterval: (q) => (q.state.data?.status === "running" ? POLL_MS : false),
  });
  // The grid's copy is the fallback while the detail (with the log) loads.
  const step = detail.data ?? selection?.step;
  const run = selection?.run;

  return (
    <Sheet open={selection !== null} onOpenChange={(open) => !open && onClose()}>
      <SheetContent side="right" showCloseButton className="w-[min(44rem,95vw)]">
        {step && run && (
          <>
            <SheetHeader className="border-b pr-10">
              <SheetTitle className="font-mono">{step.name}</SheetTitle>
              <SheetDescription>
                Run #{run.number}
                {run.title && <> · {run.title}</>}
              </SheetDescription>
            </SheetHeader>
            <SheetBody className="flex flex-col gap-4 p-4">
              <dl className="grid grid-cols-2 gap-3 text-xs sm:grid-cols-4">
                <div>
                  <dt className="text-muted-foreground">Status</dt>
                  <dd className="mt-1"><span className={`rounded-full px-2 py-0.5 ${STATUS_BADGE[step.status]}`}>{STATUS_LABELS[step.status]}</span></dd>
                </div>
                <div><dt className="text-muted-foreground">Started</dt><dd className="mt-1">{formatTime(step.started_at)}</dd></div>
                <div><dt className="text-muted-foreground">Ended</dt><dd className="mt-1">{formatTime(step.ended_at)}</dd></div>
                <div>
                  <dt className="text-muted-foreground">Duration</dt>
                  <dd className="mt-1 tabular-nums">
                    {formatDuration(step.duration_seconds)}
                    {step.expected_minutes !== null && <span className="text-muted-foreground"> / ~{step.expected_minutes}m expected</span>}
                  </dd>
                </div>
              </dl>
              {step.message && <p className="whitespace-pre-wrap break-words text-sm">{step.message}</p>}
              {step.link && (
                <p className="text-xs">
                  <span className="text-muted-foreground">Link: </span>
                  {/^https?:\/\//.test(step.link) ? (
                    <a href={step.link} target="_blank" rel="noopener noreferrer" className="break-all text-primary underline-offset-4 hover:underline">{step.link}</a>
                  ) : (
                    <code className="break-all rounded bg-muted px-1 py-0.5 font-mono">{step.link}</code>
                  )}
                </p>
              )}
              <section className="flex min-h-0 flex-1 flex-col gap-1.5">
                <h3 className="text-xs font-medium text-muted-foreground">Log</h3>
                {detail.isError ? (
                  <p role="alert" className="text-sm text-destructive">Couldn’t load the log: {errorText(detail.error)}</p>
                ) : !detail.data ? (
                  <p role="status" className="text-sm text-muted-foreground">Loading log…</p>
                ) : (
                  <LogView log={detail.data.log} />
                )}
              </section>
            </SheetBody>
          </>
        )}
      </SheetContent>
    </Sheet>
  );
}

function LogView({ log }: { log: string }) {
  const ref = useRef<HTMLPreElement>(null);
  // Newest lines are what matter: land on the bottom, and stay there as it grows.
  useEffect(() => {
    if (ref.current) ref.current.scrollTop = ref.current.scrollHeight;
  }, [log]);
  if (!log) return <p className="text-sm text-muted-foreground">No log.</p>;
  return (
    <pre ref={ref} className="min-h-48 flex-1 overflow-auto rounded-md border bg-muted/40 p-3 font-mono text-[11px] leading-relaxed whitespace-pre-wrap break-words">
      {log}
    </pre>
  );
}
