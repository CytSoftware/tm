"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { useParams, usePathname, useRouter, useSearchParams } from "next/navigation";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ArrowLeft, RefreshCw } from "lucide-react";
import { StageGrid } from "@/components/automations/StageGrid";
import { StepSheet } from "@/components/automations/StepSheet";
import { StatusLegend } from "@/components/automations/status";
import { Button } from "@/components/ui/button";
import { apiFetch } from "@/lib/api";
import { automationRunsKey } from "@/lib/query-keys";
import { errorText, stageColumns, type RunPage } from "@/lib/automations";
import { cn } from "@/lib/utils";

const PAGE = 25;
const POLL_MS = 15_000;

export default function AutomationPage() {
  const { name } = useParams<{ name: string }>();
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const [limit, setLimit] = useState(PAGE);
  // The open step lives in the URL (`?run=4&step=manual`), so a notification
  // can link straight to it and a reload keeps it open.
  const runParam = Number(searchParams.get("run")) || null;
  const stepParam = searchParams.get("step");

  const runs = useQuery({
    queryKey: automationRunsKey(name, limit),
    queryFn: () => apiFetch<RunPage>(`/api/automations/${encodeURIComponent(name)}/runs/`, { query: { limit } }),
    placeholderData: keepPreviousData,
    // A 404 is an answer (nothing reported under this name), not a hiccup.
    retry: (failures, error) => (error as { status?: number }).status !== 404 && failures < 3,
    refetchInterval: (q) => (q.state.data?.any_running ? POLL_MS : false),
  });
  const results = useMemo(() => runs.data?.results ?? [], [runs.data]);
  const columns = useMemo(() => stageColumns(results), [results]);
  const notFound = runs.isError && (runs.error as { status?: number }).status === 404;

  const selectedRun = runParam === null ? undefined : results.find((run) => run.number === runParam);
  // `?run=` without `step` (a run that had no step yet when it notified):
  // its latest step, if it has one by now.
  const selectedStep = selectedRun && (stepParam ? selectedRun.steps.find((step) => step.name === stepParam) : selectedRun.steps.at(-1));
  const selected = selectedRun && selectedStep ? { run: selectedRun, step: selectedStep } : null;
  // A linked run older than the loaded page: load down to it (runs are
  // numbered 1, 2, 3… and listed newest first).
  const newest = results[0]?.number;
  if (runParam !== null && !selectedRun && newest !== undefined && runs.data && runs.data.count > results.length && runParam < newest) {
    const needed = newest - runParam + 1;
    if (needed > limit) setLimit(Math.ceil(needed / PAGE) * PAGE);
  }

  function select(run: number | null, step?: string) {
    const query = run === null ? "" : `?${new URLSearchParams({ run: String(run), ...(step ? { step } : {}) })}`;
    router.replace(`${pathname}${query}`, { scroll: false });
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <header className="shrink-0 min-h-12 flex flex-wrap items-center gap-x-3 gap-y-1 px-4 max-lg:px-3 py-1.5 border-b border-border/80 bg-background">
        <Button className="h-7 text-[12px] tap-target" size="sm" variant="ghost" render={<Link href="/automations" />}>
          <ArrowLeft className="size-3.5" />
          <span className="max-sm:sr-only">Automations</span>
        </Button>
        <h1 className="min-w-0 truncate font-mono text-[13px] font-semibold tracking-tight">{name}</h1>
        <span className="text-[11px] tabular-nums text-muted-foreground">{runs.data ? `${runs.data.count} ${runs.data.count === 1 ? "run" : "runs"}` : "—"}</span>
        <Button className="ml-auto h-7 text-[12px] tap-target" size="sm" variant="ghost" disabled={runs.isFetching} onClick={() => void runs.refetch()}>
          <RefreshCw className={cn("size-3.5", runs.isFetching && "motion-safe:animate-spin")} />Refresh
        </Button>
      </header>
      <main className="flex min-h-0 min-w-0 flex-1 flex-col gap-3 p-4 max-lg:p-3">
        <div className="flex shrink-0 flex-wrap items-center gap-x-6 gap-y-2">
          <p className="text-[13px] text-muted-foreground">Each row is a run, newest first. Select a step to see its details and log.</p>
          <StatusLegend className="lg:ml-auto" />
        </div>
        {runs.isError && !notFound && (
          <p role="alert" className="shrink-0 text-sm text-destructive">
            Couldn’t load runs: {errorText(runs.error)}. Use Refresh to retry.
          </p>
        )}
        {runs.isPending ? (
          <div role="status" aria-label="Loading runs" className="grid place-items-center py-16">
            <div className="size-4 rounded-full border-2 border-muted-foreground/30 border-t-foreground animate-spin" />
          </div>
        ) : results.length === 0 ? (
          (notFound || !runs.isError) && (
            <div className="rounded-lg border border-dashed p-10 text-center">
              <h2 className="text-[14px] font-semibold">No runs yet</h2>
              <p className="mt-1 text-[12px] text-muted-foreground">
                {notFound ? `Nothing has been reported for “${name}”. ` : ""}Runs appear here as soon as they are reported.
              </p>
            </div>
          )
        ) : (
          <StageGrid
            runs={results}
            columns={columns}
            now={runs.dataUpdatedAt}
            selectedId={selected?.step.id ?? null}
            onSelect={(step, run) => select(run.number, step.name)}
            footer={
              runs.data && runs.data.count > results.length ? (
                <Button size="sm" variant="outline" disabled={runs.isFetching} onClick={() => setLimit((n) => n + PAGE)}>
                  Show older runs
                </Button>
              ) : null
            }
          />
        )}
      </main>
      <StepSheet selection={selected} onClose={() => select(null)} />
    </div>
  );
}
