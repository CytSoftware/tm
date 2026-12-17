"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { RefreshCw, Workflow } from "lucide-react";
import { StatusBadge, StatusIcon } from "@/components/automations/status";
import { Button } from "@/components/ui/button";
import { apiFetch } from "@/lib/api";
import { automationRunsKey, automationsKey } from "@/lib/query-keys";
import {
  STATUS_LABELS,
  STATUS_TILE,
  errorText,
  formatTime,
  timeAgo,
  type Automation,
  type RunPage,
} from "@/lib/automations";
import { cn } from "@/lib/utils";

const POLL_MS = 15_000;
/** Runs in each card's history strip. */
const STRIP = 10;

export default function AutomationsPage() {
  const query = useQuery({
    queryKey: automationsKey(),
    queryFn: () => apiFetch<{ results: Automation[] }>("/api/automations/"),
    refetchInterval: (q) => (q.state.data?.results.some((a) => a.last_run?.status === "running") ? POLL_MS : false),
  });
  const automations = query.data?.results;

  return (
    <div className="flex h-full min-h-0 flex-col">
      <header className="shrink-0 min-h-12 flex flex-wrap items-center gap-x-3 gap-y-1 px-4 max-lg:px-3 py-1.5 border-b border-border/80 bg-background">
        <Workflow className="size-4 text-muted-foreground" />
        <h1 className="text-[13px] font-semibold tracking-tight">Automations</h1>
        <span className="text-[11px] tabular-nums text-muted-foreground">{automations?.length ?? "—"} automations</span>
        <Button className="ml-auto h-7 text-[12px] tap-target" size="sm" variant="ghost" disabled={query.isFetching} onClick={() => void query.refetch()}>
          <RefreshCw className={cn("size-3.5", query.isFetching && "motion-safe:animate-spin")} />Refresh
        </Button>
      </header>
      <main className="min-h-0 flex-1 overflow-y-auto">
        <div className="w-full space-y-4 p-4 max-lg:p-3">
          <p className="text-[13px] text-muted-foreground">Runs reported by Cyt’s automations, as they happen.</p>
          {query.isError && (
            <p role="alert" className="text-sm text-destructive">
              Couldn’t load automations: {errorText(query.error)}. Use Refresh to retry.
            </p>
          )}
          {query.isPending ? (
            <div role="status" aria-label="Loading automations" className="grid place-items-center py-16">
              <div className="size-4 rounded-full border-2 border-muted-foreground/30 border-t-foreground animate-spin" />
            </div>
          ) : automations?.length === 0 ? (
            <div className="rounded-lg border border-dashed p-10 text-center">
              <div className="mx-auto grid size-10 place-items-center rounded-xl bg-muted">
                <Workflow className="size-4 text-muted-foreground" />
              </div>
              <h2 className="mt-3 text-[14px] font-semibold">No automations yet</h2>
              <p className="mt-1 text-[12px] text-muted-foreground">An automation appears here as soon as it reports its first run.</p>
            </div>
          ) : (
            <ul className="grid gap-3 md:grid-cols-2 2xl:grid-cols-3">
              {automations?.map((automation) => (
                <li key={automation.name} className="min-w-0">
                  <AutomationCard automation={automation} />
                </li>
              ))}
            </ul>
          )}
        </div>
      </main>
    </div>
  );
}

function AutomationCard({ automation }: { automation: Automation }) {
  const run = automation.last_run;
  return (
    <Link
      href={`/automations/${automation.name}`}
      className="group flex h-full flex-col gap-3 rounded-lg border border-border/60 bg-card p-4 shadow-[0_1px_2px_rgba(0,0,0,0.04)] transition-colors hover:border-foreground/20 hover:bg-accent/30 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
    >
      <div className="flex min-w-0 items-center gap-2">
        <h2 className="min-w-0 flex-1 truncate font-mono text-[14px] font-semibold">{automation.name}</h2>
        {run && <StatusBadge status={run.status} />}
      </div>
      {run ? (
        <p className="flex min-w-0 items-center gap-1.5 text-[12px] text-muted-foreground">
          <span className="shrink-0 font-medium tabular-nums text-foreground">#{run.number}</span>
          {run.title && <span className="min-w-0 truncate text-foreground">{run.title}</span>}
          <span aria-hidden>·</span>
          <time dateTime={run.started_at} title={formatTime(run.started_at)} className="shrink-0">
            {timeAgo(run.started_at)}
          </time>
        </p>
      ) : (
        <p className="text-[12px] text-muted-foreground">No runs reported yet.</p>
      )}
      <div className="mt-auto flex items-center gap-3">
        <RunStrip name={automation.name} />
        <span className="ml-auto shrink-0 text-[11px] tabular-nums text-muted-foreground">
          {automation.run_count} {automation.run_count === 1 ? "run" : "runs"}
        </span>
      </div>
    </Link>
  );
}

/** The last runs' statuses, oldest to newest. */
function RunStrip({ name }: { name: string }) {
  const runs = useQuery({
    queryKey: automationRunsKey(name, STRIP),
    queryFn: () => apiFetch<RunPage>(`/api/automations/${encodeURIComponent(name)}/runs/`, { query: { limit: STRIP } }),
    refetchInterval: (q) => (q.state.data?.any_running ? POLL_MS : false),
  });
  const recent = [...(runs.data?.results ?? [])].reverse();
  if (runs.isError) return null;
  return (
    <ol aria-label="Recent runs, oldest first" className="flex min-h-5 items-center gap-1">
      {recent.map((run) => (
        <li
          key={run.id}
          title={`#${run.number}${run.title ? ` · ${run.title}` : ""} · ${STATUS_LABELS[run.status]}`}
          className={cn("grid size-5 place-items-center rounded-[5px] border", STATUS_TILE[run.status])}
        >
          <StatusIcon status={run.status} className="size-3" />
          <span className="sr-only">
            Run #{run.number}: {STATUS_LABELS[run.status]}
          </span>
        </li>
      ))}
    </ol>
  );
}
